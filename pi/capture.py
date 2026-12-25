"""Generation-owned bounded capture. Only the writer performs file IO."""
from collections import deque
from functools import partial
from json.encoder import encode_basestring_ascii as _json_string
from ._interrupt import Monitor, Thread, start_thread
from ._sample_snapshot import _SampleSnapshot, _CapturePayload, _RAW_FIELDS, _CAPTURE_KEYS
import math
from operator import itemgetter
import os
from pathlib import Path
import threading
import time
import uuid

from .capture_models import (STAGE_BUCKETS, STAGE_FLUSH_CAPACITY, STAGE_NAMES, WAKE_POLICIES, CaptureConfig,
                             CaptureStatus, CaptureFormatError, summarize_progress, summarize_stages)
from .capture_format import ZERO_HASH, chain_line, encode_line, make_header, _payload

_COUNTER_MAX = (1 << 64) - 1
_WAKE_COUNTERS = ('notifies', 'wakes_notified', 'wakes_timed', 'batches', 'batched_records', 'max_batch_taken',
                  'target_changes', 'max_queue_wait_ns', 'held_waits')


class _AdaptiveTarget:
    """Adaptive batch size from admission times; mirrors AdaptiveTarget in
    native/capture_engine.cpp exactly (integer arithmetic, truncating like C++)."""
    __slots__ = ('budget', 'max_batch', 'ewma', 'last', 'since', 'resume', 'idle')
    SECOND, DWELL = 1_000_000_000, 32

    def __init__(self, budget_ns, max_batch):
        self.budget, self.max_batch, self.ewma = budget_ns, max_batch, budget_ns
        self.last = self.since = 0
        self.resume, self.idle = 1, False

    def observe(self, logical, target):
        """The new target for an admission at logical (ns); counts nothing."""
        gap = min(logical - min(logical, self.last), self.SECOND)
        self.last = logical
        self.since += 1
        if gap >= self.budget and gap >= 16 * self.ewma:
            if not self.idle:
                self.idle, self.resume = True, target
                return self._change(target, 1)
            self.resume = 1
        else:
            self.idle = False
        delta = gap - self.ewma
        self.ewma += delta // 64 if delta >= 0 else -(-delta // 64)
        if self.since < self.DWELL:
            return target
        q4 = self.budget * 2 // max(self.ewma, 1)
        if self.resume > 1:
            remembered, self.resume = self.resume, 1
            if target == 1 and 3 * q4 + 6 > 8 * remembered:
                return self._change(target, remembered)
        if q4 >= 6 * target + 2 and target < self.max_batch:
            return self._change(target, min(q4 // 4, 2 * target, self.max_batch))
        if target > 1 and 3 * q4 + 6 <= 8 * target:
            return self._change(target, max(q4 // 4, (target + 1) // 2, 1))
        return target

    def _change(self, before, after):
        if after != before:
            self.since = 0
        return after


def _string_size(text):
    # Exact ensure_ascii=True JSON length without serializing or hashing. Fixed
    # schemas bound every string before this scan. Supplementary codepoints are
    # encoded as two six-byte surrogate escapes by the writer's JSON codec.
    # Ordinary keys, UUIDs and symbols need no escaping. C-level scans
    # avoid a Python iteration for every byte while retaining the exact
    # fallback for controls, quotes, backslashes and Unicode.
    if text.isascii() and text.isprintable() and '"' not in text and '\\' not in text:
        return len(text) + 2
    size = 2
    for char in text:
        code = ord(char)
        if char in '"\\\b\f\n\r\t':
            size += 2
        elif 32 <= code <= 126:
            size += 1
        else:
            size += 6 if code <= 65535 else 12
    return size


# Fixed ASCII schema keys have a constant encoded size. This finite table is
# independent of producer data; unknown keys retain the general escaping path.
_KEY_SIZES = {key: len(key) + 2 for key in (
    'kind seq logical_ns capture_id session_id generation payload state index '
    'request_id sequence boot_id symbol movement_micro_pct source source_kind '
    'latency_ns request_started_ns received_ns classified_ns nonce').split()}


def _object_size(values):
    return 2 + max(0, len(values) - 1) + sum(
        (_KEY_SIZES.get(key) or _string_size(key)) + 1 + (
            _object_size(value) if type(value) in (dict, _CapturePayload) else
            len(str(value)) if type(value) is int else _string_size(value))
        for key, value in values.items())


def _record_size(body):
    if _sample_shape(body):
        return _sample_size(body)
    return len(b'{"data":') + _object_size(body) + len(b',"sha256":"') + 64 + len(b'"}\n')


# Sample records with an immutable payload have a fixed schema: these keys, and in the
# payload the capture keys, every value an exact int or str (the payload's by
# _capture_values_valid). Their canonical JSON (sorted keys, compact separators,
# ensure_ascii) is therefore one template: ints are written as repr, which json.dumps
# also uses, and strings through json's own ensure_ascii string codec. Size and
# encoding below are exact by construction; any other record takes the general path.
_SAMPLE_BODY_KEYS = frozenset(('kind', 'seq', 'logical_ns', 'capture_id', 'session_id', 'generation', 'payload'))
_SAMPLE_PAYLOAD_SORTED = ('boot_id', 'classified_ns', 'index', 'latency_ns', 'movement_micro_pct', 'nonce',
                          'received_ns', 'request_id', 'request_started_ns', 'sequence', 'source',
                          'source_kind', 'symbol')
if tuple(sorted(_CAPTURE_KEYS)) != _SAMPLE_PAYLOAD_SORTED:
    raise RuntimeError('sample payload keys changed: update the sample template')


def _template(keys, placeholder):
    return '{' + ','.join(f'"{key}":{placeholder(key)}' for key in sorted(keys)) + '}'


_SAMPLE_TEMPLATE = _template(_SAMPLE_BODY_KEYS, lambda key: (
    _template(_CAPTURE_KEYS, lambda _: '%s') if key == 'payload' else '%s'))
# Every byte of a sample line except its values, quotes of strings included.
_SAMPLE_LINE_FIXED = (len(b'{"data":') + len(_SAMPLE_TEMPLATE % (('',) * 19)) + len(b',"sha256":"') + 64 +
                      len(b'"}\n'))


def _sample_shape(body):
    payload = body.get('payload')
    return (type(payload) is _CapturePayload and payload.snapshot.capture_valid and
            body.keys() == _SAMPLE_BODY_KEYS and type(body['kind']) is type(body['capture_id']) is
            type(body['session_id']) is str and type(body['seq']) is type(body['logical_ns']) is
            type(body['generation']) is int)


def _sample_fixed(kind, capture_id, session_id, generation):
    """The size of a sample line except its seq, logical_ns and payload values."""
    return (_SAMPLE_LINE_FIXED + _string_size(kind) + _string_size(capture_id) + _string_size(session_id) +
            len(str(generation)))


# source_kind is one of these for every valid payload (_capture_values_valid).
_SOURCE_KIND_SIZES = {kind: len(kind) + 2 for kind in ('physical_usb', 'software_fixture', 'custom')}


def _sample_values_size(fixed, values, seq, logical):
    (index, request, sequence, boot_id, symbol, source, started, received, classified, nonce, source_kind,
     movement, latency) = values
    return (fixed + len(f'{index}{request}{sequence}{started}{received}{classified}{nonce}{movement}{latency}'
                        f'{seq}{logical}') +
            _string_size(boot_id) + _string_size(symbol) + _string_size(source) + _SOURCE_KIND_SIZES[source_kind])


def _sample_size(body):
    fixed = _sample_fixed(body['kind'], body['capture_id'], body['session_id'], body['generation'])
    return _sample_values_size(fixed, body['payload'].snapshot.capture_values, body['seq'], body['logical_ns'])


def _sample_canonical(body):
    """The bytes _canonical_body gives for a body of _sample_shape."""
    (index, request, sequence, boot_id, symbol, source, started, received, classified, nonce, source_kind,
     movement, latency) = body['payload'].snapshot.capture_values
    # Arguments in sorted key order: the body's, with the payload's at "payload".
    return (_SAMPLE_TEMPLATE % (
        _json_string(body['capture_id']), body['generation'], _json_string(body['kind']), body['logical_ns'],
        _json_string(boot_id), classified, index, latency, movement, nonce, received, request, started,
        sequence, _json_string(source), _json_string(source_kind), _json_string(symbol),
        body['seq'], _json_string(body['session_id']))).encode('ascii')


def _bounded_payload(payload):
    if type(payload) is not dict or len(payload) > 16:
        return False
    for key, value in payload.items():
        if type(key) is not str or len(key) > 64 or type(value) not in (int, str, bool):
            return False
        if type(value) is str:
            if len(value) > 4096:
                return False
            try:
                if len(value.encode('utf-8')) > 4096:
                    return False
            except UnicodeError:
                return False
        if type(value) is int and not -(1 << 63) <= value < 1 << 64:
            return False
    return True


_SAMPLE_KEYS = frozenset(
    'index request_id sequence boot_id symbol movement_micro_pct source source_kind '
    'latency_ns request_started_ns received_ns classified_ns nonce'.split())


def _sample_payload_valid(payload):
    """The exact bounded sample schema, validated once before ownership transfer."""
    if (type(payload) is not dict or len(payload) != 13 or
            any(type(key) is not str for key in payload) or payload.keys() != _SAMPLE_KEYS):
        return False
    return _capture_values_valid(tuple(payload[key] for key in _CAPTURE_KEYS))


_UINT32_MAX, _UINT64_MAX = (1 << 32) - 1, (1 << 64) - 1


def _capture_values_valid(values):
    """Written out, without loops: this runs for every captured sample."""
    (index, request, sequence, boot_id, symbol, source, started, received,
     classified, nonce, source_kind, movement, latency) = values
    return (type(boot_id) is type(symbol) is type(source) is type(source_kind) is str and
            type(index) is type(request) is type(sequence) is type(started) is type(received) is
            type(classified) is type(nonce) is type(movement) is type(latency) is int and
            source_kind in ('physical_usb', 'software_fixture', 'custom') and
            0 <= started <= received <= classified <= _UINT64_MAX and
            0 <= index <= _UINT64_MAX and 0 <= latency <= _UINT64_MAX and
            0 <= request <= _UINT32_MAX and 0 <= sequence <= _UINT32_MAX and 0 <= nonce <= _UINT32_MAX and
            -(1 << 63) <= movement < 1 << 63 and
            _text_fits(boot_id) and _text_fits(symbol) and _text_fits(source))


def _text_fits(text):
    try:
        return len(text) <= 4096 and (text.isascii() or len(text.encode('utf-8')) <= 4096)
    except UnicodeError:
        return False


_ROW_VALUES = itemgetter(*_RAW_FIELDS)  # row[key] for each field, as one tuple


def _snapshot_from_row(row, source_kind, generation):
    """Detach exact immutable primitives; unsupported rows retain the mapping path.

    Public Sample validation still occurs on consumption, not in this factory.
    Capture validity is a separate schema and must never reject application data.
    """
    try:
        values = _ROW_VALUES(row)
        (index, request, sequence, boot_id, symbol, movement, source, latency,
         started, received, classified, nonce) = values
        # Written out because this runs for every captured sample.
        if not (type(boot_id) is type(symbol) is type(source) is type(source_kind) is str and
                type(index) is type(request) is type(sequence) is type(started) is
                type(received) is type(classified) is type(nonce) is type(generation) is int and
                type(movement) in (int, float) and type(latency) in (int, float) and
                math.isfinite(movement) and math.isfinite(latency)):
            return None
        capture_values = (index, request, sequence, boot_id, symbol, source,
                          started, received, classified, nonce, source_kind,
                          round(movement * 1_000_000), round(latency * 1000))
        return _SampleSnapshot(values + (source_kind, generation), capture_values,
                               _capture_values_valid(capture_values))
    except (KeyError, TypeError, ValueError, OverflowError, MemoryError):
        return None


# Python 3.14 raised its default to 128 KiB, which would change when data reaches the
# file and which step reports an error. The native engine uses the same size.
_BUFFER_BYTES = 8192


def _open_output(path):
    """Create the file exclusively, for its owner only; exclusive creation follows no symlink.

    One C call from the descriptor to the file object, so Ctrl-C cannot lose the descriptor.
    """
    return open(path, 'xb', _BUFFER_BYTES, opener=partial(os.open, mode=0o600))


def _remove_unused_output(path, file):
    """Remove only the exact file this constructor created and never published."""
    try:
        created = os.fstat(file.fileno())
        present = os.lstat(path)
        if (created.st_dev, created.st_ino) == (present.st_dev, present.st_ino):
            os.unlink(path)
    except (OSError, ValueError):
        pass  # The startup failure stays primary; a leftover file is harmless.


def _timeout(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError('timeout must be nonnegative and finite')
    return value


class CaptureHandle:
    """One capture identity never retargets a replacement generation.

    IO extensions are trusted cooperative local code. A deadline cannot kill a
    blocked filesystem call; it preserves writer ownership and returns stopping.
    Pending includes the in-flight encoded line. Rejected/closed offers never
    enter the admitted population. Queue pressure fails capture, not acquisition.
    """
    # Which engine runs this capture, and why "auto" did not choose the native one.
    engine = 'python'
    engine_fallback: str | None = None

    def __init__(self, path, *, session_id, generation, config=None, _created=None):
        self.config = config if config is not None else CaptureConfig()
        if not isinstance(self.config, CaptureConfig):
            raise TypeError('config must be CaptureConfig')
        self.config = self.config.for_engine('python')
        if self.config.max_file_bytes < 32768 + self.config.max_record_bytes:
            raise ValueError('file budget must include one record and control reserve')
        if type(generation) is not int or not 1 <= generation < 1 << 64:
            raise ValueError('generation must be positive uint64')
        if str(uuid.UUID(session_id)) != session_id:
            raise ValueError('session_id must be canonical UUID')
        self.capture_id = str(uuid.uuid4())
        self.session_id, self.generation = session_id, generation
        self._sample_fixed = (_sample_fixed('sample', self.capture_id, session_id, generation)
                              if type(self.capture_id) is type(session_id) is str and type(generation) is int
                              else None)
        self.path = Path(path)
        self._condition = Monitor()
        self._queue = deque()
        self._offered = self._admitted = self._rejected = 0
        self._written = self._failed = self._discarded = 0
        self._pending = self._pending_bytes = 0
        self._high_records = self._high_bytes = 0
        self._closed = self._cancelled = self._terminated = False
        # Set once the footer's content is fixed; a cancel after that can discard nothing.
        self._decided = False
        self._complete = self._synced = False
        self._primary = self._shutdown = self._cleanup = None
        self._origin = time.monotonic_ns()
        self._last_logical = 0
        self._previous = ZERO_HASH
        self._init_wake()
        self._init_stages()
        self._init_progress()
        self._reserved = 0
        self._file = _open_output(self.path)
        self._thread = Thread(target=self._consume, name='pulsebridge-capture', daemon=True)
        try:
            self._offer(generation, 'lifecycle', {'state': 'active'})
            if _created is not None:
                _created.append(self)
            start_thread(self._thread)
        except BaseException:
            if self._thread.ident is not None:  # Ctrl-C after the start: the writer owns the file.
                self._request_stop(True)
                raise
            # No writer exists, so nothing was written. Leaving the exclusively
            # created file would make every retry fail with FileExistsError.
            _remove_unused_output(self.path, self._file)
            self._file.close()
            raise

    def _fail_locked(self, code):
        if self._primary is None:
            self._primary = code
        self._closed = True
        self._condition.notify_all()

    def _offer(self, generation, kind, payload):
        # Inputs come from fixed internal schemas. Serialization is bounded by
        # shape checks below; arbitrary application mappings are not accepted.
        with self._condition:
            if generation != self.generation:
                self._refused_generation += 1
                return False
            if self._closed:
                self._refused_closed += 1
                return False
            if self._offered == _COUNTER_MAX:
                # Close the population before an unrepresentable offer enters it.
                self._fail_locked('counter_limit')
                return False
            self._offered += 1
            logical = max(self._last_logical, time.monotonic_ns() - self._origin)
            if logical >= 1 << 64 or self._offered >= 1 << 64:
                self._rejected += 1
                self._fail_locked('counter_limit')
                return False
            if logical > self.config.max_duration_s * 1e9:
                self._rejected += 1
                self._fail_locked('duration_limit')
                return False
            sample = kind == 'sample'
            snapshot = payload.snapshot if sample and type(payload) is _CapturePayload else None
            valid = (snapshot.capture_valid if snapshot is not None else
                     _sample_payload_valid(payload) if sample else _bounded_payload(payload))
            if not valid:
                self._rejected += 1
                self._fail_locked('invalid_record')
                return False
            body = dict(kind=kind, seq=self._admitted + 1, logical_ns=logical,
                        capture_id=self.capture_id, session_id=self.session_id,
                        generation=self.generation,
                        payload=payload if isinstance(payload, _CapturePayload) else payload.copy())
            if not sample:
                try:
                    _payload(body)
                except CaptureFormatError:
                    self._rejected += 1
                    self._fail_locked('invalid_record')
                    return False
            # Reserve encoded size before ownership transfer. Hash is fixed-size,
            # so the writer can later chain the immutable body without growth.
            # A valid snapshot payload makes body a sample of _sample_shape, since
            # the identity fields are checked once in __init__.
            size = (_sample_values_size(self._sample_fixed, snapshot.capture_values, body['seq'], logical)
                    if snapshot is not None and self._sample_fixed is not None else _record_size(body))
            reserve = 32768  # finite header/footer reserve, separate from data
            if size > self.config.max_record_bytes:
                code = 'record_limit'
            elif self._pending >= self.config.max_pending_records:
                code = 'queue_limit'
            elif self._pending_bytes + size > self.config.max_pending_bytes:
                code = 'byte_limit'
            elif self._reserved + size + reserve > self.config.max_file_bytes:
                code = 'file_limit'
            else:
                self._admitted += 1
                self._pending += 1
                self._pending_bytes += size
                self._reserved += size
                self._high_records = max(self._high_records, self._pending)
                self._high_bytes = max(self._high_bytes, self._pending_bytes)
                if not self._pressured and self._pressure():
                    self._pressured, self._pressured_since = True, logical
                    self._pressure_episodes += 1
                if self._wake_mode == 2:
                    self._observe_gap(logical)
                self._last_logical = logical
                self._queue.append((body, size))
                if self._waiting and (self._wake_mode == 0 or self._must_wake()):
                    # One notify per wait: the writer re-reads the queue when it runs.
                    self._waiting = False
                    self._wake_counts['notifies'] += 1
                    self._condition.notify_all()
                return True
            self._rejected += 1
            self._fail_locked(code)
            return False

    # --- writer wake policy (V8.5 M08); mirrors native/pb_capture.h ---

    def _init_wake(self):
        policy, self._wake_max, budget = self.config.resolved_wake()
        self._wake_mode = WAKE_POLICIES.index(policy)
        self._wake_budget_ns = max(1, int(budget * 1e9))
        self._target = self._wake_max if self._wake_mode == 1 else 1
        self._adaptive = _AdaptiveTarget(self._wake_budget_ns, self._wake_max)
        self._waiting = self._armed = False
        self._linger_until = 0
        self._wake_counts = dict.fromkeys(_WAKE_COUNTERS, 0)

    def _pressure(self):
        return (self._pending * 2 >= self.config.max_pending_records or
                self._pending_bytes * 2 >= self.config.max_pending_bytes)

    def _must_wake(self):
        return not self._armed or len(self._queue) >= self._target or self._pressure()

    def _observe_gap(self, logical):
        target = self._adaptive.observe(logical, self._target)
        if target != self._target:
            self._target = target
            self._wake_counts['target_changes'] += 1

    def _hold_locked(self, now):
        # Whether the writer may keep queued records waiting for a fuller batch.
        if self._wake_mode == 0 or self._closed or len(self._queue) >= self._target or self._pressure():
            return False
        return now < self._origin + self._queue[0][0]['logical_ns'] + self._wake_budget_ns

    def _wait_locked(self, timeout, armed, held):
        self._waiting, self._armed = True, armed
        counts = self._wake_counts
        if held:
            counts['held_waits'] += 1
        counts['wakes_notified' if self._condition.wait(max(0, timeout)) else 'wakes_timed'] += 1
        self._waiting = self._armed = False

    def _take_locked(self, now):
        # The Python writer drains record by record until the queue is empty, so
        # a batch is one such run; batched_records and max_batch_taken are
        # counted per record taken in _consume.
        counts, queued = self._wake_counts, len(self._queue)
        first = self._origin + self._queue[0][0]['logical_ns']
        counts['batches'] += 1
        counts['max_queue_wait_ns'] = max(counts['max_queue_wait_ns'], now - first)
        # Two or more records within a budget suggest more are coming: stay
        # armed for one budget before sleeping without a deadline.
        self._linger_until = now + self._wake_budget_ns if self._wake_mode != 0 and queued >= 2 else 0

    def _init_stages(self):
        # Per stage: count, sum, max, bit-length buckets as pb_stage_histogram, and min.
        self._stages = {name: [0, 0, 0, [0] * STAGE_BUCKETS, 0] for name in STAGE_NAMES}
        self._stage_dropped = 0
        self._sync_ns = None
        self._unflushed = []  # Admission times written since the last flush (writer only).
        resolution = time.get_clock_info('monotonic').resolution
        self._resolution_ns = max(1, round(resolution * 1e9)) if resolution > 0 else 0

    # --- progress, loss and pressure (V8.5 A5); mirrors pb_progress in native/pb_capture.h ---

    def _init_progress(self):
        self._refused_closed = self._refused_generation = 0
        self._flushed_records = 0  # Of the written records, those a returned flush covers.
        self._durable_ns = None
        self._held_ns = None  # Admission time of the record the writer took and has not finished.
        self._pressured, self._pressured_since = False, 0
        self._pressure_episodes = self._pressure_total_ns = 0
        self._clock_anomalies = 0

    def _released_locked(self):
        # Pressure begins at half a limit and ends at a quarter of both, so a queue that
        # hovers at half does not count an episode per record.
        if (self._pressured and self._pending * 4 <= self.config.max_pending_records and
                self._pending_bytes * 4 <= self.config.max_pending_bytes):
            self._pressured = False
            self._pressure_total_ns += max(0, time.monotonic_ns() - self._origin - self._pressured_since)

    def progress(self):
        """Admission, writing, durability, loss and queue pressure in one coherent snapshot."""
        with self._condition:
            now = time.monotonic_ns() - self._origin
            pressure = self._pressure_total_ns + (max(0, now - self._pressured_since) if self._pressured else 0)
            oldest = self._held_ns if self._held_ns is not None else self._queue[0][0]['logical_ns'] if self._queue else None
            raw = dict(snapshot_ns=now, origin_ns=self._origin, offered=self._offered, admitted=self._admitted,
                       rejected=self._rejected, written=self._written, failed=self._failed,
                       discarded=self._discarded, pending=self._pending, pending_bytes=self._pending_bytes,
                       high_water_records=self._high_records, high_water_bytes=self._high_bytes,
                       refused_closed=self._refused_closed, refused_generation=self._refused_generation,
                       flushed=self._flushed_records, pressure_episodes=self._pressure_episodes,
                       pressure_ns=pressure, clock_anomalies=self._clock_anomalies)
            return summarize_progress(
                raw, durable=None if self._durable_ns is None else self._flushed_records,
                durable_ns=self._durable_ns, oldest_pending_ns=None if oldest is None else max(0, now - oldest),
                under_pressure=self._pressured, writer_alive=self._thread.is_alive())

    def _refuse_generation(self):
        with self._condition:
            self._refused_generation += 1
        return False

    def _observe_locked(self, name, ns):
        if ns < 0:  # A clock error is counted; it never becomes a duration.
            self._clock_anomalies += 1
            return
        stage = self._stages[name]
        if not stage[0] or ns < stage[4]:
            stage[4] = ns
        stage[0] += 1
        stage[1] += ns
        if ns > stage[2]:
            stage[2] = ns
        stage[3][ns.bit_length()] += 1

    def _flushed(self):
        """Times every record written since the last flush; the flush has returned."""
        flushed = time.monotonic_ns() - self._origin
        with self._condition:
            self._flushed_records = self._written
            for admitted in self._unflushed:
                self._observe_locked('flush', flushed - admitted)
        self._unflushed.clear()

    def stage_timing(self):
        """Capture stage timing since start; see summarize_stages and pb_stage_stats."""
        with self._condition:
            raw: dict[str, object] = {name: dict(count=c, sum_ns=s, max_ns=m, buckets=list(b), min_ns=least)
                                      for name, (c, s, m, b, least) in self._stages.items()}
            raw.update(enabled=self.config.stage_timing, clock_resolution_ns=self._resolution_ns,
                       dropped=self._stage_dropped, synced=self._sync_ns is not None, sync_ns=self._sync_ns or 0)
        return summarize_stages(raw)

    def wake_counters(self):
        """Writer wake policy counters; names and meanings as pb_wake_stats."""
        with self._condition:
            counters: dict[str, int | str] = {**self._wake_counts, 'target_batch': self._target,
                                              'ewma_gap_ns': self._adaptive.ewma}
            counters['policy'] = WAKE_POLICIES[self._wake_mode]
            return counters

    @staticmethod
    def _snapshot(row, source_kind, generation):
        return _snapshot_from_row(row, source_kind, generation)

    def _offer_sample(self, row, source_kind, generation):
        if type(row) is _SampleSnapshot:
            if row.generation != generation:
                return self._refuse_generation()
            try:
                payload = _CapturePayload(row)
            except MemoryError:
                payload = dict(zip(_CAPTURE_KEYS, row.capture_values))
            return self._offer(row.generation, 'sample', payload)
        fields = ('index', 'request_id', 'sequence', 'boot_id', 'symbol', 'source',
                  'request_started_ns', 'received_ns', 'classified_ns', 'nonce')
        try:
            payload = {k: row[k] for k in fields}
            payload.update(source_kind=source_kind,
                           movement_micro_pct=round(row['movement_pct'] * 1_000_000),
                           latency_ns=round(row['latency_us'] * 1000))
        except (KeyError, TypeError, ValueError, OverflowError):
            payload = {'invalid': None}
        return self._offer(generation, 'sample', payload)

    def _line(self, body):
        if _sample_shape(body):
            line, digest = chain_line(_sample_canonical(body), self._previous)
        else:
            if type(body.get('payload')) is _CapturePayload:
                body = dict(body, payload=body['payload'].to_dict())
            line, digest = encode_line(body, self._previous)
        if len(line) > self.config.max_record_bytes:
            raise ValueError('encoded line exceeds configured bound')
        offset = 0
        while offset < len(line):
            count = self._file.write(line[offset:])
            if type(count) is not int or not 0 < count <= len(line) - offset:
                raise OSError('invalid write progress')
            offset += count
        self._previous = digest

    def _discard_locked(self):
        while self._queue:
            _, size = self._queue.popleft()
            self._pending -= 1
            self._pending_bytes -= size
            self._discarded += 1
        self._released_locked()

    def _consume(self):
        stage = 'write_failed'
        footer_ok = False
        try:
            self._line(make_header(self.capture_id, self.session_id, self.generation, self.config))
            since_flush = 0
            last_flush = time.monotonic()
            draining, run = False, 0  # Taking queued records one by one until the queue is empty.
            left = 0  # Records still to write of those queued at the last look: one batch.
            timing, taken = self.config.stage_timing, 0
            while True:
                with self._condition:
                    if self._cancelled or self._primary is not None:
                        self._discard_locked()
                    now = time.monotonic_ns()
                    if not self._queue:
                        draining = False
                        if self._closed:
                            break
                        remaining = self.config.max_duration_s - (now - self._origin) / 1e9
                        if remaining <= 0:
                            self._fail_locked('duration_limit')
                            continue
                        timeout = min(self.config.flush_interval_s, remaining)
                        # While lingering, a record admitted now is due after the linger.
                        linger = self._linger_until > now
                        if linger:
                            timeout = min(timeout, (self._linger_until - now) / 1e9)
                        else:
                            self._linger_until = 0
                        self._wait_locked(timeout, linger, False)
                        item = None
                    elif not draining and self._hold_locked(now):
                        due = self._origin + self._queue[0][0]['logical_ns'] + self._wake_budget_ns
                        timeout = (due - now) / 1e9
                        if since_flush:
                            timeout = min(timeout, last_flush + self.config.flush_interval_s - time.monotonic())
                        self._wait_locked(timeout, True, True)
                        item = None
                    else:
                        if not draining:
                            self._take_locked(now)
                            draining, run = True, 0
                        left = (left or len(self._queue)) - 1
                        item = self._queue.popleft()
                        taken = now - self._origin
                        self._held_ns = item[0]['logical_ns']
                        run += 1
                        counts = self._wake_counts
                        counts['batched_records'] += 1
                        counts['max_batch_taken'] = max(counts['max_batch_taken'], run)
                if item is not None:
                    body, size = item
                    try:
                        stage = 'write_failed'
                        self._line(body)
                    except Exception:
                        with self._condition:
                            self._pending -= 1
                            self._pending_bytes -= size
                            self._failed += 1
                            self._held_ns = None
                        raise
                    done = time.monotonic_ns() - self._origin if timing else 0
                    with self._condition:
                        self._pending -= 1
                        self._pending_bytes -= size
                        self._written += 1
                        self._held_ns = None
                        if self._pressured:
                            self._released_locked()
                        if timing:
                            admitted = body['logical_ns']
                            self._observe_locked('queue_wait', taken - admitted)
                            self._observe_locked('write', done - admitted)
                            if len(self._unflushed) < STAGE_FLUSH_CAPACITY:
                                self._unflushed.append(admitted)
                            else:
                                self._stage_dropped += 1
                    since_flush += 1
                # A deadline that passes inside a batch is served after its last record: a flush in
                # between would restart the interval and leave the rest waiting (V8.5 A4-F8).
                if since_flush and (since_flush >= self.config.flush_records or not left and
                                    time.monotonic() - last_flush >= self.config.flush_interval_s):
                    stage = 'flush_failed'
                    self._file.flush()
                    last_flush, since_flush = time.monotonic(), 0
                    self._flushed()
            with self._condition:
                self._decided = True
                body = dict(kind='footer', capture_id=self.capture_id, session_id=self.session_id,
                            generation=self.generation, offered=self._offered, admitted=self._admitted,
                            rejected=self._rejected, written=self._written, failed=self._failed,
                            discarded=self._discarded, pending=self._pending,
                            complete=not (self._primary or self._cancelled or self._rejected or self._discarded or self._failed),
                            cancelled=self._cancelled)
            stage = 'write_failed'
            self._line(body)
            stage = 'flush_failed'
            self._file.flush()
            self._flushed()
            if self.config.fsync:
                stage = 'sync_failed'
                started = time.monotonic_ns()
                os.fsync(self._file.fileno())
                synced = time.monotonic_ns()
                self._synced = True
                with self._condition:
                    self._durable_ns = synced - self._origin  # The sync covers every flushed record.
                    if timing:
                        self._sync_ns = synced - started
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
                with self._condition:
                    self._flushed_records = self._written  # Closing flushed what was left.
            except Exception:
                with self._condition:
                    self._cleanup = 'close_failed'
            with self._condition:
                self._terminated = True
                self._complete = bool(footer_ok and not self._primary and not self._cleanup and not self._shutdown)
                self._condition.notify_all()

    def status(self):
        with self._condition:
            alive = self._thread.is_alive()
            state = ('recording' if not self._closed else 'stopping' if alive else
                     'failed' if self._primary or self._cleanup else
                     # Complete first: a cancel after the footer discarded nothing.
                     'complete' if self._complete else 'cancelled' if self._cancelled else 'incomplete')
            return CaptureStatus(self.capture_id, self.session_id, self.generation, state,
                                 self._offered, self._admitted, self._rejected, self._written,
                                 self._failed, self._discarded, self._pending, self._pending_bytes,
                                 self._high_records, self._high_bytes, alive,
                                 bool(self._complete and not alive), self._synced,
                                 self._primary, self._shutdown, self._cleanup)

    def stop(self, *, timeout: float = 5, cancel=False):
        _timeout(timeout)
        if type(cancel) is not bool:
            raise ValueError('cancel must be boolean')
        self._request_stop(cancel)
        return self.wait(timeout=timeout)

    def _request_stop(self, cancel=False):
        """Close admission without starting a caller deadline."""
        with self._condition:
            if not self._terminated:
                self._closed = True
                # A cancel counts only while it can still discard records. Later
                # errors still fail the capture; only the label is protected.
                self._cancelled = self._cancelled or (cancel and not self._decided)
                self._condition.notify_all()

    def _join(self, timeout=None):
        try:
            self._thread.join(timeout)
        except RuntimeError:
            if self._thread.ident is not None:
                raise
            # Ctrl-C prevented the start, so there is nothing to wait for.

    def _poll(self, timeout):
        """Wait without declaring a shutdown failure; for owners that keep waiting."""
        self._join(timeout)
        return self.status()

    def wait(self, *, timeout=None):
        if timeout is not None:
            _timeout(timeout)
        if threading.current_thread() is self._thread:
            raise RuntimeError('writer cannot join itself')
        self._join(timeout)
        with self._condition:
            # A writer that marked itself terminated has finished and is only
            # returning, so the deadline did not cut it short. The native engine
            # decides on the same flag.
            ended = self._terminated
            if not ended and self._shutdown is None:
                self._shutdown = 'drain_timeout' if self._pending else 'cleanup_timeout'
        if ended:
            self._join()
        return self.status()
