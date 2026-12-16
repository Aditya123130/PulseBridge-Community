"""Optimized pure-Python capture candidate.

Same file format, limits and accounting as pi.capture.CaptureHandle. Differences:
records are encoded once at admission, and the writer can drain in batches.

With wake_records above 1 the writer is not woken for every record. `written` can
then lag admission by up to one flush interval, and a cancel or failure can
discard more queued records. That needs owner approval before production use.
"""
import hashlib
import json
import os
import time

import pi.capture as capture
from pi.capture import CaptureHandle, _bounded_payload, _snapshot_from_row
from pi.capture_format import CaptureFormatError, _canonical_body, _payload, make_header
from pi._sample_snapshot import _SampleSnapshot

_ENVELOPE = len(b'{"data":') + len(b',"sha256":"') + 64 + len(b'"}\n')
_RESERVE = 32768


def _text(value):
    if value.isascii() and value.isprintable() and '"' not in value and '\\' not in value:
        return '"' + value + '"'
    return json.dumps(value)


class OptimizedCaptureHandle(CaptureHandle):
    engine_name = 'python-optimized'
    _first_queued = _batch_first = None

    def __init__(self, path, *, wake_records=1, **options):
        self.wake_records = wake_records  # Set first: the base class starts the writer.
        super().__init__(path, **options)

    def _offer(self, generation, kind, payload):
        # Only the constructor's lifecycle record uses this general path.
        with self._condition:
            logical = self._open_offer(generation)
            if logical is None:
                return False
            body = dict(kind=kind, seq=self._admitted + 1, logical_ns=logical, capture_id=self.capture_id,
                        session_id=self.session_id, generation=self.generation, payload=payload)
            try:
                if not _bounded_payload(payload):
                    raise CaptureFormatError('invalid record')
                _payload(body)
            except CaptureFormatError:
                return self._reject('invalid_record')
            return self._admit(_canonical_body(body), logical)

    def _offer_sample(self, row, source_kind, generation):
        if type(row) is not _SampleSnapshot:
            row = _snapshot_from_row(row, source_kind, generation)
        elif row.generation != generation:
            return False
        with self._condition:
            logical = self._open_offer(generation)
            if logical is None:
                return False
            if row is None or not row.capture_valid:
                return self._reject('invalid_record')
            try:
                body = self._encode(row.capture_values, generation, logical)
            except MemoryError:
                return self._reject('byte_limit')
            return self._admit(body, logical)

    def _encode(self, values, generation, logical):
        (index, request, sequence, boot_id, symbol, source, started, received,
         classified, nonce, source_kind, movement, latency) = values
        return (f'{{"capture_id":"{self.capture_id}","generation":{generation},"kind":"sample",'
                f'"logical_ns":{logical},"payload":{{"boot_id":{_text(boot_id)},'
                f'"classified_ns":{classified},"index":{index},"latency_ns":{latency},'
                f'"movement_micro_pct":{movement},"nonce":{nonce},"received_ns":{received},'
                f'"request_id":{request},"request_started_ns":{started},"sequence":{sequence},'
                f'"source":{_text(source)},"source_kind":"{source_kind}","symbol":{_text(symbol)}}},'
                f'"seq":{self._admitted + 1},"session_id":"{self.session_id}"}}').encode('ascii')

    def _open_offer(self, generation):
        if generation != self.generation or self._closed:
            return None
        if self._offered == capture._COUNTER_MAX:
            self._fail_locked('counter_limit')
            return None
        self._offered += 1
        logical = max(self._last_logical, time.monotonic_ns() - self._origin)
        if logical >= 1 << 64:
            self._reject('counter_limit')
            return None
        if logical > self.config.max_duration_s * 1e9:
            self._reject('duration_limit')
            return None
        return logical

    def _reject(self, code):
        self._rejected += 1
        self._fail_locked(code)
        return False

    def _admit(self, body, logical):
        config = self.config
        size = len(body) + _ENVELOPE
        if size > config.max_record_bytes:
            return self._reject('record_limit')
        if self._pending >= config.max_pending_records:
            return self._reject('queue_limit')
        if self._pending_bytes + size > config.max_pending_bytes:
            return self._reject('byte_limit')
        if self._reserved + size + _RESERVE > config.max_file_bytes:
            return self._reject('file_limit')
        self._admitted += 1
        self._pending += 1
        self._pending_bytes += size
        self._reserved += size
        self._high_records = max(self._high_records, self._pending)
        self._high_bytes = max(self._high_bytes, self._pending_bytes)
        self._last_logical = logical
        self._queue.append((body, size))
        if len(self._queue) == 1:
            self._first_queued = self._origin + logical
        if self._batch_ready():
            self._condition.notify()
        return True

    def _batch_ready(self):
        # Half-full limits also count, so a small queue cannot fill while waiting.
        queued, config = len(self._queue), self.config
        return (queued >= self.wake_records or queued * 2 >= config.max_pending_records or
                self._pending_bytes * 2 >= config.max_pending_bytes)

    def _write_lines(self, bodies):
        """Write one batch. Returns how many complete lines were accepted."""
        previous, lines = self._previous, []
        for body in bodies:
            previous = hashlib.sha256(previous.encode('ascii') + b'\n' + body).hexdigest()
            lines.append(b'{"data":' + body + b',"sha256":"' + previous.encode('ascii') + b'"}\n')
        if max(map(len, lines)) > self.config.max_record_bytes:
            return 0, ValueError('encoded line exceeds configured bound')
        data, offset = b''.join(lines), 0
        try:
            while offset < len(data):
                count = self._file.write(data[offset:] if offset else data)
                if type(count) is not int or not 0 < count <= len(data) - offset:
                    raise OSError('invalid write progress')
                offset += count
        except Exception as error:
            done = 0
            for line in lines:
                offset -= len(line)
                if offset < 0:
                    break
                done += 1
            return done, error
        self._previous = previous
        return len(lines), None

    def _control(self, body):
        _, error = self._write_lines([_canonical_body(body)])
        if error is not None:
            raise error

    def _take(self, oldest):
        """Return a batch, an empty list when a flush is due, or None at the end."""
        config = self.config
        interval = int(config.flush_interval_s * 1e9)
        hold = 0 if self.wake_records == 1 else interval // 2
        with self._condition:
            while True:
                if self._cancelled or self._primary is not None:
                    self._discard_locked()
                now = time.monotonic_ns()
                queued = self._queue
                if queued and (self._closed or self._batch_ready() or now >= self._first_queued + hold):
                    # Bounded, so cancellation is noticed between small writes.
                    batch = [queued.popleft() for _ in range(min(len(queued), self.wake_records))]
                    self._batch_first, self._first_queued = self._first_queued, now
                    return batch
                if not queued and self._closed:
                    return None
                limit = self._origin + int(config.max_duration_s * 1e9)
                if now >= limit:
                    self._fail_locked('duration_limit')
                    continue
                if oldest is not None and now - oldest >= interval:
                    return []
                until = limit if oldest is None else min(limit, oldest + interval)
                if hold:  # Below the threshold nobody wakes the writer, so it looks by itself.
                    until = min(until, (self._first_queued if queued else now) + hold)
                self._condition.wait(max(until - now, 0) / 1e9)

    def _consume(self):
        stage, footer_ok = 'write_failed', False
        config = self.config
        try:
            self._control(make_header(self.capture_id, self.session_id, self.generation, config))
            since_flush, oldest = 0, None
            while (batch := self._take(oldest)) is not None:
                if batch:
                    stage = 'write_failed'
                    done, error = self._write_lines([body for body, _ in batch])
                    with self._condition:
                        failed = error is not None
                        self._pending -= len(batch)
                        self._pending_bytes -= sum(size for _, size in batch)
                        self._written += done
                        self._failed += failed
                        self._discarded += len(batch) - done - failed
                    if error is not None:
                        raise error
                    since_flush += len(batch)
                    oldest = self._batch_first if oldest is None else oldest
                if since_flush and (since_flush >= config.flush_records or
                                    time.monotonic_ns() - oldest >= config.flush_interval_s * 1e9):
                    stage = 'flush_failed'
                    self._file.flush()
                    since_flush, oldest = 0, None
            with self._condition:
                body = dict(kind='footer', capture_id=self.capture_id, session_id=self.session_id,
                            generation=self.generation, offered=self._offered, admitted=self._admitted,
                            rejected=self._rejected, written=self._written, failed=self._failed,
                            discarded=self._discarded, pending=self._pending,
                            complete=not (self._primary or self._cancelled or self._rejected or
                                          self._discarded or self._failed),
                            cancelled=self._cancelled)
            stage = 'write_failed'
            self._control(body)
            stage = 'flush_failed'
            self._file.flush()
            if config.fsync:
                stage = 'sync_failed'
                os.fsync(self._file.fileno())
                self._synced = True
            footer_ok = body['complete']
        except Exception:
            with self._condition:
                self._fail_locked(stage)
                self._discard_locked()
        finally:
            with self._condition:
                self._closed = True
            try:
                self._file.close()
            except Exception:
                with self._condition:
                    self._cleanup = 'close_failed'
            with self._condition:
                self._terminated = True
                self._complete = bool(footer_ok and not self._primary and not self._cleanup and not self._shutdown)
                self._condition.notify_all()
