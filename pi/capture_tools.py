"""Strict bounded capture inspection and explicit selected-record JSON export."""
from contextlib import contextmanager
from dataclasses import asdict
import hashlib
import os
from pathlib import Path
import stat
from typing import Any
import tempfile

from .capture_format import CaptureReader, _identity
from .capture_models import CaptureCancelledError, CaptureIncompleteError
from .exports import _cancel, _directory, _CleanupGroup, write_export
from .research_models import ResearchError, canonical_json


class _SnapshotOwner:
    def __init__(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='pulsebridge-evidence-')
        self.path = Path(self.temporary.name) / 'source.jsonl'
        self.sha256: str | None = None
        self.source: Any = None
        self.target: Any = None
        self.directory: int | None = None
        self.raw_fd: int | None = None

    def close_inputs(self):
        failed = False
        for name in ('target', 'source'):
            resource = getattr(self, name)
            if resource is not None:
                try:
                    resource.close()
                    setattr(self, name, None)
                except OSError:
                    failed = True
        for name in ('raw_fd', 'directory'):
            fd = getattr(self, name)
            if fd is not None:
                # A close error must never retry a possibly reused fd number.
                setattr(self, name, None)
                try:
                    os.close(fd)
                except OSError:
                    failed = True
        return not failed

    def close(self, timeout=0.5):
        if not self.close_inputs():
            return False
        try:
            self.temporary.cleanup()
            return True
        except OSError:
            return False


@contextmanager
def _snapshot(path, cancel_event=None):
    owner = _SnapshotOwner()
    pending_error = None
    try:
        source = Path(path)
        owner.directory = _directory(source.parent)
        owner.raw_fd = os.open(source.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=owner.directory)
        owner.source = os.fdopen(owner.raw_fd, 'rb')
        owner.raw_fd = None
        owner.target = owner.path.open('xb')
        initial = os.fstat(owner.source.fileno())
        if not stat.S_ISREG(initial.st_mode) or initial.st_size > 32 * 1024 * 1024:
            raise ResearchError('capture_input_limit')
        digest = hashlib.sha256()
        count = 0
        while True:
            _cancel(cancel_event)
            block = owner.source.read(min(65536, 32 * 1024 * 1024 - count + 1))
            if not block:
                break
            count += len(block)
            if count > 32 * 1024 * 1024:
                raise ResearchError('capture_input_limit')
            digest.update(block)
            if owner.target.write(block) != len(block):
                raise ResearchError('snapshot_short_write')
        if (_identity(os.fstat(owner.source.fileno())) != _identity(initial) or
                _identity(os.stat(source.name, dir_fd=owner.directory, follow_symlinks=False)) != _identity(initial)):
            raise ResearchError('capture_changed')
        owner.sha256 = digest.hexdigest()
        if not owner.close_inputs():
            raise ResearchError('snapshot_cleanup_pending', owner=owner)
        yield owner
    except BaseException as error:
        pending_error = error
        if not isinstance(error, Exception) or isinstance(error, ResearchError):
            raise
        if isinstance(error, CaptureCancelledError):
            raise ResearchError('cancelled') from None
        raise ResearchError('capture_io_failed' if isinstance(error, OSError) else 'capture_invalid') from None
    finally:
        if not owner.close():
            inner = getattr(pending_error, 'owner', None)
            retained = _CleanupGroup(inner, owner) if inner is not None and inner is not owner else owner
            raise ResearchError('snapshot_cleanup_pending', owner=retained)

def inspect_capture(path, *, cancel_event=None):
    with _snapshot(path, cancel_event) as snapshot:
        types = {}
        lifecycle = {}
        first = last = None
        sequences = []
        count = 0
        header = footer = None
        complete_scan = True
        reader = CaptureReader(snapshot.path)
        try:
            for record, _, state in reader._scan(recovery=True, cancel_event=cancel_event):
                if state is not None:
                    header, footer = state
                if record is None:
                    continue
                count += 1
                types[record.kind] = types.get(record.kind, 0) + 1
                if first is None:
                    first = record.logical_ns
                last = record.logical_ns
                if record.kind == 'lifecycle':
                    key = record.payload['state']
                    lifecycle[key] = lifecycle.get(key, 0) + 1
                if record.kind == 'sample':
                    value = record.payload['sequence']
                    if not sequences:
                        sequences = [value, value]
                    else:
                        sequences[0] = min(sequences[0], value)
                        sequences[1] = max(sequences[1], value)
        except CaptureIncompleteError:
            complete_scan = False
        return dict(format='pulsebridge.capture.inspection', schema_version=1,
                    state='complete_verified' if complete_scan and footer and footer['complete'] else 'incomplete',
                    sha256=snapshot.sha256, capture_id=header['capture_id'] if header else None,
                    session_id=header['session_id'] if header else None,
                    generation=header['generation'] if header else None,
                    header=header, records=count, types=types, lifecycle=lifecycle, first_sequence=1 if count else None,
                    last_sequence=count, first_logical_ns=first, last_logical_ns=last,
                    duration_ns=last-first if first is not None else None,
                    sample_sequence_range=sequences or None,
                    complete=bool(complete_scan and footer and footer['complete']),
                    integrity_verified=complete_scan, footer=footer,
                    declared_loss=(footer['rejected']+footer['failed']+footer['discarded']) if footer else None,
                    clock_domain='host_monotonic_admission', mode='decoded')


def export_records(source, destination, *, first=1, last=None, kinds=None,
                   max_records=10000, cancel_event=None, durable=False):
    if (type(first) is not int or not 1 <= first < 1 << 64 or
            (last is not None and (type(last) is not int or not first <= last < 1 << 64)) or
            type(max_records) is not int or not 1 <= max_records <= 10000):
        raise ResearchError('invalid_selection')
    if kinds is not None and (type(kinds) not in (list, tuple) or not kinds or
                              any(type(kind) is not str or kind not in ('sample', 'lifecycle') for kind in kinds) or
                              len(set(kinds)) != len(kinds)):
        raise ResearchError('invalid_selection')
    with _snapshot(source, cancel_event) as snapshot:
        reader = CaptureReader(snapshot.path)
        summary = reader.verify(cancel_event=cancel_event)
        # Entire immutable snapshot passed strict footer/trailing validation.
        records = []
        encoded_bytes = 0
        for record in reader.records(cancel_event=cancel_event):
            if record.seq < first or (last is not None and record.seq > last) or (kinds is not None and record.kind not in kinds):
                continue
            if len(records) >= max_records:
                raise ResearchError('export_record_limit')
            value = dict(seq=record.seq, logical_ns=record.logical_ns, kind=record.kind,
                         capture_id=record.capture_id, session_id=record.session_id,
                         generation=record.generation, payload=dict(record.payload))
            encoded_bytes += len(canonical_json(value))
            if encoded_bytes > 7 * 1024 * 1024:
                raise ResearchError('export_byte_limit')
            records.append(value)
        value = dict(format='pulsebridge.capture.export', schema_version=1,
                     source={**asdict(summary), 'sha256': snapshot.sha256},
                     selection=dict(first=first, last=last, kinds=list(kinds) if kinds is not None else None,
                                    max_records=max_records, selected=len(records)),
                     complete=True, records=records,
                     limitations=['Derived selected data; original capture envelopes, hash chain and footer are omitted.'])
        content = canonical_json(value)
        return write_export(destination, content, sources=(source,), cancel_event=cancel_event, durable=durable)
