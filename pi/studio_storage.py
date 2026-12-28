"""Directory-FD anchored finite copies with bounded, retryable cleanup owners."""

from pathlib import Path
import hashlib
import os
import stat
import tempfile
import threading
from typing import Any
from .studio_models import StudioError

MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_OWNERS = 4
MAX_ENTRIES = 64
MAX_SCANNED = 256


def identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


class CaptureSnapshot:
    def __init__(self):
        self._temporary = tempfile.TemporaryDirectory(
            prefix="pulsebridge-studio-source-"
        )
        self.path = Path(self._temporary.name) / "input.jsonl"
        self.sha256: str | None = None
        self._catalog: Any = None
        self._owner: Any = None

    def close(self):
        if self._catalog is not None:
            self._catalog._close_snapshot(self._owner)
        else:
            try:
                self._temporary.cleanup()
            except Exception:
                raise StudioError("capture_cleanup_pending", 503) from None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class _CopyOwner:
    def __init__(self):
        self.source: Any = None
        self.target: Any = None
        self.raw_fd: int | None = None
        self.directory_fd: int | None = None
        self.snapshot: Any = None
        self.busy = True
        self.failed = False


class CaptureCatalog:
    def __init__(self, root):
        self._lock = threading.Lock()
        self._fd = None
        self._entries = {}
        self._closed = False
        self._owners = set()
        self._root_pending = None
        self._root_busy = False
        if not hasattr(os, "O_NOFOLLOW") or os.open not in os.supports_dir_fd:
            raise StudioError("secure_root_unavailable", 503)
        try:
            self._fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            self._entries = self._scan(self._fd)
        except BaseException as error:
            self.close()
            if not isinstance(error, Exception):
                raise
            if isinstance(error, StudioError):
                raise
            raise StudioError("capture_root_unavailable", 503) from None

    @staticmethod
    def _scan(fd):
        entries = {}
        with os.scandir(fd) as scan:
            for index, entry in enumerate(scan):
                if index >= MAX_SCANNED:
                    raise StudioError("catalog_scan_limit")
                name = entry.name
                if (
                    name.startswith(".")
                    or len(name) > 128
                    or any(ord(c) < 32 for c in name)
                ):
                    continue
                info = entry.stat(follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode):
                    continue
                if len(entries) >= MAX_ENTRIES:
                    raise StudioError("catalog_limit")
                key = hashlib.sha256(os.fsencode(name)).hexdigest()[:24]
                entries[key] = (name, identity(info))
        return entries

    def refresh(self):
        """List the directory again, for a new recording. On failure the old list stays."""
        with self._lock:
            if self._closed or self._fd is None:
                raise StudioError("catalog_closed", 409)
            # A copy, so that close cannot give the number to another file during the scan.
            fd = os.dup(self._fd)
        try:
            entries = self._scan(fd)
        except OSError:
            raise StudioError("capture_root_unavailable", 503) from None
        finally:
            os.close(fd)
        self._entries = entries

    def items(self):
        return [
            dict(id=key, name=value[0])
            for key, value in sorted(self._entries.items(), key=lambda item: item[1][0])
        ]

    @property
    def pending_cleanup(self):
        with self._lock:
            return sum(owner.failed for owner in self._owners) + int(
                self._root_pending is not None or self._root_busy
            )

    def _cleanup(self, owner, *, snapshot):
        # The caller claims this owner under _lock. Filesystem work and any
        # exception paths execute outside that lock; failed resources stay owned.
        failed = False
        for name in ("target", "source"):
            resource = getattr(owner, name)
            if resource is not None:
                try:
                    resource.close()
                    setattr(owner, name, None)
                except Exception:
                    failed = True
        for name in ("raw_fd", "directory_fd"):
            fd = getattr(owner, name)
            if fd is not None:
                # Linux can release a number before reporting a late close error.
                setattr(owner, name, None)
                try:
                    os.close(fd)
                except OSError:
                    failed = True
        if snapshot and owner.snapshot is not None:
            try:
                owner.snapshot._temporary.cleanup()
                owner.snapshot = None
            except Exception:
                failed = True
        with self._lock:
            owner.busy = not snapshot
            owner.failed = failed
            if not failed and owner.snapshot is None:
                self._owners.discard(owner)
        if failed:
            raise StudioError("capture_cleanup_pending", 503)

    def _close_snapshot(self, owner):
        with self._lock:
            if owner not in self._owners:
                return
            if owner.busy:
                raise StudioError("capture_cleanup_pending", 503)
            owner.busy = True
        self._cleanup(owner, snapshot=True)

    def snapshot(self, key):
        owner = _CopyOwner()
        try:
            # Only fixed-name descriptor acquisition is serialized with close.
            # A private duplicate keeps the final name check anchored during IO.
            with self._lock:
                if self._closed:
                    raise StudioError("catalog_closed", 410)
                if type(key) is not str or key not in self._entries:
                    raise StudioError("capture_not_found", 404)
                if len(self._owners) >= MAX_OWNERS:
                    raise StudioError("capture_owner_limit", 409)
                name, expected = self._entries[key]
                self._owners.add(owner)
                assert self._fd is not None
                owner.directory_fd = os.dup(self._fd)
                owner.raw_fd = os.open(
                    name,
                    os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                    dir_fd=owner.directory_fd,
                )
            owner.source = os.fdopen(owner.raw_fd, "rb")
            owner.raw_fd = None
            initial = os.fstat(owner.source.fileno())
            if not stat.S_ISREG(initial.st_mode) or identity(initial) != expected:
                raise StudioError("capture_changed", 409)
            if initial.st_size > MAX_FILE_BYTES:
                raise StudioError("capture_limit", 413)
            owned = CaptureSnapshot()
            owner.snapshot = owned
            owned._catalog = self
            owned._owner = owner
            digest = hashlib.sha256()
            count = 0
            owner.target = owned.path.open("xb")
            while True:
                block = owner.source.read(min(65536, MAX_FILE_BYTES - count + 1))
                if not block:
                    break
                count += len(block)
                if count > MAX_FILE_BYTES:
                    raise StudioError("capture_limit", 413)
                digest.update(block)
                if owner.target.write(block) != len(block):
                    raise StudioError("capture_copy_failed", 503)
            if (
                identity(os.fstat(owner.source.fileno())) != expected
                or identity(
                    os.stat(name, dir_fd=owner.directory_fd, follow_symlinks=False)
                )
                != expected
            ):
                raise StudioError("capture_changed", 409)
            # Close both original-evidence descriptors before transferring copy.
            self._cleanup(owner, snapshot=False)
            owned.sha256 = digest.hexdigest()
            with self._lock:
                owner.busy = False
            return owned
        except BaseException as error:
            with self._lock:
                retained = owner in self._owners
                if retained:
                    owner.busy = True
            if retained:
                self._cleanup(owner, snapshot=True)
            if not isinstance(error, Exception):
                raise
            if isinstance(error, StudioError):
                raise
            raise StudioError("capture_unavailable", 503) from None

    def _sweep(self, *, closing):
        with self._lock:
            if closing:
                self._closed = True
                if self._fd is not None:
                    self._root_pending = self._fd
                    self._fd = None
            # A close claims completed copies at the admission boundary.
            # Copies still in flight retain ownership even if they finish
            # before the filesystem cleanup below has completed.
            inflight_at_close = closing and any(owner.busy for owner in self._owners)
            owners = [
                owner
                for owner in self._owners
                if not owner.busy and (closing or owner.failed)
            ]
            for owner in owners:
                owner.busy = True
            root = None
            if self._root_pending is not None and not self._root_busy:
                root = self._root_pending
                self._root_pending = None
                self._root_busy = True
        failed = False
        for owner in owners:
            try:
                self._cleanup(owner, snapshot=True)
            except StudioError:
                failed = True
        if root is not None:
            try:
                os.close(root)
            except OSError:
                failed = True
            finally:
                with self._lock:
                    self._root_busy = False
        with self._lock:
            incomplete = (
                failed
                or self._root_pending is not None
                or self._root_busy
                or inflight_at_close
                or any(owner.failed for owner in self._owners)
            )
        if incomplete:
            raise StudioError("capture_cleanup_pending", 503)

    def sweep(self):
        """Retry failed cleanup; healthy returned copies remain caller-owned."""
        self._sweep(closing=False)

    def close(self):
        """Stop admission and reclaim copies completed at the close boundary."""
        self._sweep(closing=True)
