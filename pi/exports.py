"""Bounded exclusive local exports with retryable ownership on cleanup failure."""
import hashlib
import os
from pathlib import Path
import stat
from typing import Any

from .research_models import ResearchError

MAX_EXPORT_BYTES = 8 * 1024 * 1024


def _cancel(event):
    if event is not None and event.is_set():
        raise ResearchError('cancelled')


class _CleanupGroup:
    """Keep every nested failed cleanup reachable through the public error owner."""
    def __init__(self, *owners):
        self.owners = list(owners)

    def close(self, timeout=0.5):
        pending = []
        for owner in self.owners:
            try:
                complete = owner.close(timeout=timeout)
            except Exception:
                complete = False
            if not complete:
                pending.append(owner)
        self.owners = pending
        return not pending


class _DirectoryOwner:
    def __init__(self):
        self.fds: list[int] = []

    def close(self, timeout=0.5):
        failed = False
        for fd in self.fds[:]:
            # Linux may release the number before reporting a close error.
            self.fds.remove(fd)
            try:
                os.close(fd)
            except OSError:
                failed = True
        return not failed


def _directory(path):
    """Anchor every component without following directory symlinks."""
    if not hasattr(os, 'O_NOFOLLOW') or os.open not in os.supports_dir_fd:
        raise ResearchError('secure_destination_unavailable')
    absolute = Path(os.path.abspath(path))
    owner = _DirectoryOwner()
    try:
        fd = os.open(absolute.anchor, os.O_RDONLY | os.O_DIRECTORY)
        owner.fds.append(fd)
        for component in absolute.parts[1:]:
            next_fd = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            owner.fds.append(next_fd)
            owner.fds.remove(fd)
            os.close(fd)
            fd = next_fd
        owner.fds.remove(fd)
        return fd
    except BaseException:
        if not owner.close():
            raise ResearchError('directory_cleanup_pending', owner=owner) from None
        raise


class _ExportOwner:
    def __init__(self, directory: int, name: str):
        self.directory = directory
        self.name = name
        self.fd: int | None = None
        self.anchor: int | None = None
        self.identity: tuple[int, int] | None = None
        self.remove = True

    def close(self, timeout=0.5):
        """Retry closing/removing only this operation's uncommitted output."""
        failed = False
        if self.fd is not None and self.identity is None:
            try:
                info = os.fstat(self.fd)
                self.identity = (info.st_dev, info.st_ino)
            except OSError:
                return False
        # Validate/remove the path while a descriptor still pins its inode.
        # Closing the last reference first permits device/inode ABA reuse.
        if self.remove and self.identity is not None and self.directory is not None:
            try:
                info = os.stat(self.name, dir_fd=self.directory, follow_symlinks=False)
                if (info.st_dev, info.st_ino) == self.identity:
                    os.unlink(self.name, dir_fd=self.directory)
                self.identity = None
            except FileNotFoundError:
                self.identity = None
            except OSError:
                # Keep the identity reference and directory for a safe retry.
                return False
        if self.fd is not None:
            fd, self.fd = self.fd, None
            try:
                os.close(fd)
            except OSError:
                failed = True
        if self.anchor is not None:
            anchor, self.anchor = self.anchor, None
            try:
                os.close(anchor)
            except OSError:
                failed = True
        if not failed and self.directory is not None:
            directory, self.directory = self.directory, None
            try:
                os.close(directory)
            except OSError:
                failed = True
        return not failed


def write_export(destination, content, *, sources=(), cancel_event=None, durable=False):
    """Success follows all writes/optional fsync/close; never replaces a file."""
    if type(content) is not bytes or len(content) > MAX_EXPORT_BYTES or type(durable) is not bool:
        raise ResearchError('invalid_export')
    if type(sources) not in (tuple, list) or len(sources) > 16:
        raise ResearchError('invalid_sources')
    _cancel(cancel_event)
    owner = None
    try:
        path = Path(destination)
        if path.name in ('', '.', '..'):
            raise ResearchError('invalid_destination')
        # Existing aliases and source paths are never writable destinations.
        for source in sources:
            if os.path.abspath(path) == os.path.abspath(source):
                raise ResearchError('source_destination_alias')
        owner = _ExportOwner(_directory(path.parent), path.name)
        owner.fd = os.open(owner.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                           0o600, dir_fd=owner.directory)
        info = os.fstat(owner.fd)
        if not stat.S_ISREG(info.st_mode):
            raise ResearchError('invalid_destination')
        owner.identity = (info.st_dev, info.st_ino)
        view = memoryview(content)
        for start in range(0, len(content), 65536):
            _cancel(cancel_event)
            block = view[start:start + 65536]
            if os.write(owner.fd, block) != len(block):
                raise ResearchError('export_short_write')
        _cancel(cancel_event)
        if durable:
            os.fsync(owner.fd)
        final = os.stat(owner.name, dir_fd=owner.directory, follow_symlinks=False)
        if (final.st_dev, final.st_ino) != owner.identity or final.st_size != len(content):
            raise ResearchError('destination_changed')
        # Pin identity across close validation; a pathname's inode may otherwise
        # be recycled immediately after the last descriptor is closed.
        owner.anchor = os.dup(owner.fd)
        # Raw descriptor writes have no Python userspace flush buffer.
        fd, owner.fd = owner.fd, None
        os.close(fd)
        _cancel(cancel_event)
        if durable:
            assert owner.directory is not None
            os.fsync(owner.directory)
        final = os.stat(owner.name, dir_fd=owner.directory, follow_symlinks=False)
        if (final.st_dev, final.st_ino) != owner.identity or final.st_size != len(content):
            raise ResearchError('destination_changed')
        owner.remove = False
        if not owner.close():
            raise ResearchError('export_cleanup_pending', owner=owner)
        return dict(bytes=len(content), sha256=hashlib.sha256(content).hexdigest(),
                    complete=True, synced=durable, durable_requested=durable)
    except BaseException as error:
        if owner is not None:
            if not owner.close():
                raise ResearchError('export_cleanup_pending', owner=owner) from None
        if not isinstance(error, Exception):
            raise
        if isinstance(error, ResearchError):
            raise
        raise ResearchError('export_io_failed') from None
