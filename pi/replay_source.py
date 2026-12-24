"""Private bounded snapshots. Only strict complete decoded input is replayable."""
import hashlib
import os
from pathlib import Path
import tempfile
from dataclasses import dataclass
from typing import cast
from .capture_format import CaptureReader, _open_input, _identity, _path_stat, _canonical_body
from .capture_models import CaptureCancelledError
from .replay_models import ReplayConfig, ReplayError, ReplayProvenance


def record_bytes(record):
    body = dict(kind=record.kind, seq=record.seq, logical_ns=record.logical_ns,
                capture_id=record.capture_id, session_id=record.session_id,
                generation=record.generation, payload=dict(record.payload))
    # Queue accounting needs the exact envelope size, not an unused digest.
    # The hash and envelope punctuation have fixed ASCII lengths.
    return len(_canonical_body(body)) + len(b'{"data":,"sha256":""}\n') + 64


@dataclass(frozen=True, slots=True)
class ReplaySource:
    path: Path

    def __post_init__(self):
        object.__setattr__(self, 'path', Path(self.path))

    def _prepare(self, config, cancelled, own, progress):
        if not isinstance(config, ReplayConfig):
            raise ValueError('config must be ReplayConfig')
        temporary = tempfile.TemporaryDirectory(prefix='pulsebridge-replay-')
        snapshot = Path(temporary.name) / 'source.jsonl'
        prepared = _PreparedSource(temporary, snapshot, None, config.reader_limits)
        own(prepared)
        try:
            digest = hashlib.sha256()
            copied = 0
            with _open_input(self.path) as source, snapshot.open('xb') as output:
                initial = _identity(os.fstat(source.fileno()))
                if initial != _identity(_path_stat(self.path)):
                    raise ReplayError('source_changed')
                if initial[2] > config.reader_limits.max_file_bytes:
                    raise ReplayError('file_limit')
                while True:
                    if cancelled.is_set():
                        raise CaptureCancelledError('validation cancelled')
                    chunk = source.read(min(65536, config.reader_limits.max_file_bytes - copied + 1))
                    if not chunk:
                        break
                    copied += len(chunk)
                    if copied > config.reader_limits.max_file_bytes:
                        raise ReplayError('file_limit')
                    digest.update(chunk)
                    if output.write(chunk) != len(chunk):
                        raise ReplayError('snapshot_short_write')
                    progress(copied, 0)
                if (_identity(os.fstat(source.fileno())) != initial or
                        _identity(_path_stat(self.path)) != initial):
                    raise ReplayError('source_changed')
            reader = CaptureReader(snapshot, limits=config.reader_limits)
            count = 0
            origin = None
            for record in reader.records(cancel_event=cancelled):
                count += 1
                progress(copied, count)
                if count > config.max_records:
                    raise ReplayError('record_limit')
                if origin is None:
                    origin = record.logical_ns
                if record.logical_ns - origin > config.max_logical_ns:
                    raise ReplayError('logical_duration_limit')
                if record_bytes(record) > config.max_pending_bytes:
                    raise ReplayError('output_record_exceeds_byte_budget')
            # Entire stream (including footer/trailing bytes) was consumed before
            # any output can be exposed. A second pass obtains header provenance
            # for empty input as well, from the exclusively owned stable snapshot.
            summary = reader.verify(cancel_event=cancelled)
            # Strict nonlegacy scan guarantees these header fields; the shared
            # summary also supports legacy callers, hence its optional types.
            provenance = ReplayProvenance(digest.hexdigest(), cast(str, summary.capture_id),
                                          cast(str, summary.session_id), cast(int, summary.generation),
                                          summary.complete, copied, count)
            prepared.provenance = provenance
            prepared.origin_ns = origin
            return prepared
        except BaseException:
            # Session already owns this snapshot, including failed cleanup and
            # cancellation. Never release the last reference on an error path.
            raise


class _PreparedSource:
    def __init__(self, temporary, path, provenance: ReplayProvenance | None, limits):
        self.temporary = temporary
        self.path = path
        self.provenance = provenance
        self.limits = limits
        self.origin_ns = None

    def records(self, cancelled):
        return CaptureReader(self.path, limits=self.limits).records(cancel_event=cancelled)

    def close(self):
        self.temporary.cleanup()
