"""Host side of the optional C++20 capture engine (native/pb_capture.h).

ctypes keeps one library usable on every supported Python version, without a
compiled extension module. Nothing here is needed by the Python engine.
"""
import ctypes
from ctypes import c_char_p, c_int, c_int32, c_int64, c_size_t, c_uint32, c_uint64, c_void_p
from functools import lru_cache
import os
from pathlib import Path
import struct
import sys
import threading
import time
import uuid

from ._interrupt import Guard
from ._sample_snapshot import _CAPTURE_KEYS, _SampleSnapshot
from .capture import CaptureHandle, _capture_values_valid, _open_output, _remove_unused_output, _timeout
from .capture_format import _canonical_body, make_header
from .capture_models import (PROGRESS_COUNTERS, PROGRESS_VERSION, STAGE_BUCKETS, STAGE_NAMES, WAKE_POLICIES,
                             CaptureConfig, CaptureStatus, summarize_progress, summarize_stages)

ABI_VERSION = 2
LIBRARY = Path(__file__).with_name('libpulsebridge_capture.so')
_ERRORS = (None, 'counter_limit', 'duration_limit', 'invalid_record', 'record_limit', 'queue_limit',
           'byte_limit', 'file_limit', 'write_failed', 'flush_failed', 'sync_failed', 'close_failed',
           'drain_timeout', 'cleanup_timeout')
_SOURCES = {'physical_usb': 0, 'software_fixture': 1, 'custom': 2}


class _Config(ctypes.Structure):
    _fields_ = [(name, c_uint64) for name in (
        'max_pending_records', 'max_pending_bytes', 'max_record_bytes', 'max_file_bytes',
        'max_duration_ns', 'flush_records', 'flush_interval_ns', 'generation')] + [
        ('capture_id', c_char_p), ('session_id', c_char_p), ('header_body', c_char_p),
        ('header_length', c_size_t), ('fd', c_int32), ('fsync', c_uint32)]


class _Sample(ctypes.Structure):
    _fields_ = [(name, c_uint64) for name in (
        'index', 'request_started_ns', 'received_ns', 'classified_ns', 'latency_ns')] + [
        ('movement_micro_pct', c_int64)] + [(name, c_uint32) for name in (
            'request_id', 'sequence', 'nonce', 'source_kind')] + [
        ('boot_id', c_char_p), ('symbol', c_char_p), ('source', c_char_p)] + [(name, c_uint32) for name in (
            'boot_id_length', 'symbol_length', 'source_length', 'reserved')]


class _Status(ctypes.Structure):
    _fields_ = [(name, c_uint64) for name in (
        'offered', 'admitted', 'rejected', 'written', 'failed', 'discarded', 'pending', 'pending_bytes',
        'high_water_records', 'high_water_bytes', 'writer_waits', 'flushes', 'os_writes', 'bytes_written',
        'max_flush_delay_ns')] + [(name, c_uint32) for name in (
            'closed', 'cancelled', 'writer_alive', 'complete', 'synced',
            'primary_error', 'shutdown_error', 'cleanup_error', 'os_error')]


class _WakeConfig(ctypes.Structure):
    _fields_ = [('policy', c_uint32), ('max_batch', c_uint32), ('budget_ns', c_uint64)]


_WAKE_STATS = ('notifies', 'wakes_notified', 'wakes_timed', 'batches', 'batched_records', 'max_batch_taken',
               'target_batch', 'target_changes', 'ewma_gap_ns', 'max_queue_wait_ns', 'held_waits')


class _WakeStats(ctypes.Structure):
    _fields_ = [(name, c_uint64) for name in _WAKE_STATS]


class _StageHistogram(ctypes.Structure):
    _fields_ = [('count', c_uint64), ('sum_ns', c_uint64), ('max_ns', c_uint64),
                ('buckets', c_uint64 * STAGE_BUCKETS)]


class _StageStats(ctypes.Structure):
    _fields_ = [(name, c_uint64) for name in ('enabled', 'clock_resolution_ns', 'dropped', 'synced', 'sync_ns')] + [
        (name, _StageHistogram) for name in STAGE_NAMES]


class _Progress(ctypes.Structure):
    _fields_ = [('version', c_uint32), ('flags', c_uint32)] + [(name, c_uint64) for name in (
        'snapshot_ns', 'origin_ns', 'offered', 'admitted', 'rejected', 'written', 'failed', 'discarded', 'pending',
        'pending_bytes', 'high_water_records', 'high_water_bytes', 'refused_closed', 'refused_generation', 'flushed',
        'durable', 'durable_ns', 'oldest_pending_ns', 'pressure_episodes', 'pressure_ns', 'clock_anomalies',
        'queue_wait_min_ns', 'write_min_ns', 'flush_min_ns')]


_OLDEST, _DURABLE, _PRESSURE, _WRITER_ALIVE = 2, 4, 8, 16  # PB_PROGRESS_* flags


class EngineUnavailable(Exception):
    """The native engine cannot be used here; the argument is a finite code."""


class Library:
    def __init__(self, path):
        # Short bounded calls keep the GIL: the writer never needs it, so they
        # cannot deadlock, and acquisition avoids waiting to take it back.
        try:
            held, released = ctypes.PyDLL(str(path)), ctypes.CDLL(str(path))
        except OSError:  # Wrong architecture, damaged file or missing system library.
            raise EngineUnavailable('load_failed') from None

        def bind(library, name, result, *arguments):
            function = getattr(library, name)
            function.restype, function.argtypes = result, arguments
            return function
        try:
            sizes = [ctypes.sizeof(structure) for structure in (_Config, _Sample, _Status)]
            if (bind(held, 'pb_abi_version', c_uint32)() != ABI_VERSION or
                    bind(held, 'pb_abi_matches', c_int, c_size_t, c_size_t, c_size_t)(*sizes) != 1):
                raise EngineUnavailable('incompatible')
            self.offer = bind(held, 'pb_engine_offer', c_int, c_void_p, c_uint64, c_void_p)
            self.status = bind(held, 'pb_engine_status', None, c_void_p, c_void_p)
            self.request_stop = bind(held, 'pb_engine_request_stop', None, c_void_p, c_int)
            self.start = bind(released, 'pb_engine_start', c_int, c_void_p, c_void_p)
            self.join = bind(released, 'pb_engine_join', c_int, c_void_p, c_int64, c_int)
            self.destroy = bind(released, 'pb_engine_destroy', c_int, c_void_p)
            self.set_wake = bind(held, 'pb_engine_set_wake', c_int, c_void_p, c_void_p, c_size_t)
            self.wake_stats = bind(held, 'pb_engine_wake_stats', c_int, c_void_p, c_void_p, c_size_t)
            self.set_timing = bind(held, 'pb_engine_set_timing', c_int, c_void_p, c_int)
            self.stage_stats = bind(held, 'pb_engine_stage_stats', c_int, c_void_p, c_void_p, c_size_t)
            self.progress = bind(held, 'pb_engine_progress', c_int, c_void_p, c_void_p, c_size_t)
        except AttributeError:  # Some other shared library.
            raise EngineUnavailable('incompatible') from None


def load(path):
    """Load one library file, or raise EngineUnavailable before anything is captured."""
    if not sys.platform.startswith('linux'):
        raise EngineUnavailable('unsupported_platform')
    if not Path(path).is_file():
        raise EngineUnavailable('not_installed')
    if not _whole(Path(path)):
        raise EngineUnavailable('load_failed')
    return Library(path)


def _whole(path):
    """Detect a truncated library: mapping one kills the process instead of failing."""
    try:
        with path.open('rb') as file:
            head = file.read(64)
            size = os.fstat(file.fileno()).st_size
        table, = struct.unpack_from('<Q', head, 40)
        entry, count = struct.unpack_from('<HH', head, 58)
    except (OSError, struct.error):
        return False
    # The linker puts the section table last, so its end is the end of the file.
    return head[:6] == b'\x7fELF\x02\x01' and table + entry * count <= size


@lru_cache(maxsize=1)
def installed():
    """Return (library, None) or (None, reason). Only the packaged file is considered."""
    try:
        return load(LIBRARY), None
    except EngineUnavailable as error:
        return None, str(error)


class NativeCaptureHandle(CaptureHandle):
    """CaptureHandle semantics with the queue, encoder and writer in C++.

    The engine is freed with the last reference to this object, and only after
    its writer has ended.
    """
    engine = 'native'

    def __init__(self, library, path, *, session_id, generation, config=None, _fd=None, _created=None):
        self._library, self._engine, self._process = library, c_void_p(), os.getpid()
        self.config = config if config is not None else CaptureConfig()
        if not isinstance(self.config, CaptureConfig):
            raise TypeError('config must be CaptureConfig')
        self.config = self.config.for_engine('native')
        if self.config.max_file_bytes < 32768 + self.config.max_record_bytes:
            raise ValueError('file budget must include one record and control reserve')
        if type(generation) is not int or not 1 <= generation < 1 << 64:
            raise ValueError('generation must be positive uint64')
        if str(uuid.UUID(session_id)) != session_id:
            raise ValueError('session_id must be canonical UUID')
        self.capture_id = str(uuid.uuid4())
        self.session_id, self.generation, self.path = session_id, generation, Path(path)
        self._sample, self._lock = _Sample(), Guard()
        self._address = ctypes.addressof(self._sample)
        header = _canonical_body(make_header(self.capture_id, session_id, generation, self.config))
        file = _open_output(self.path) if _fd is None else None
        try:
            # The engine gets its own descriptor; this method closes the original.
            self._start(file, [] if _fd is None else [_fd], header)
            if _created is not None:
                _created.append(self)
        except BaseException:
            if file is not None:
                _remove_unused_output(self.path, file)
            raise
        finally:
            if file is not None:
                file.close()

    def _start(self, file, owned, header):
        c = self.config
        try:
            if file is not None:
                # In one C call: Ctrl-C between dup and an assignment would lose the descriptor.
                owned.extend(map(os.dup, (file.fileno(),)))
            fd = owned[0]
            native = _Config(c.max_pending_records, c.max_pending_bytes, c.max_record_bytes, c.max_file_bytes,
                             max(1, int(c.max_duration_s * 1e9)), c.flush_records,
                             max(1, int(c.flush_interval_s * 1e9)), self.generation,
                             self.capture_id.encode('ascii'), self.session_id.encode('ascii'), header, len(header),
                             fd, c.fsync)
            error = self._library.start(ctypes.byref(native), ctypes.byref(self._engine))
            if error:
                raise OSError(error, 'native capture engine could not start')
            # Same policy and limits as the Python engine; a per-record
            # policy does not use its budget, so it is clamped to the flush interval.
            policy, records, budget = c.resolved_wake()
            wake = _WakeConfig(WAKE_POLICIES.index(policy), records,
                               min(max(1, int(budget * 1e9)), native.flush_interval_ns))
            if self._library.set_wake(self._engine, ctypes.byref(wake), ctypes.sizeof(wake)):
                raise ValueError('native capture engine refused the wake policy')
            if self._library.set_timing(self._engine, int(c.stage_timing)):
                raise ValueError('native capture engine refused stage timing')
        except BaseException:
            # Ctrl-C can arrive after a successful start, when the engine already
            # owns the descriptor. Only the engine pointer says who closes it.
            if self._engine.value is None:
                if owned:
                    os.close(owned.pop())
            else:
                self._library.request_stop(self._engine, True)
                self._library.join(self._engine, -1, 0)
            raise

    def _offer_sample(self, row, source_kind, generation):
        if type(row) is _SampleSnapshot:
            if row.generation != generation:
                return self._refuse_generation()
            values = row.capture_values if row.capture_valid else None
        else:
            values = self._mapping_values(row, source_kind)
        try:
            return self._offer_values(values, generation)
        except MemoryError:
            # The missing record ends the capture visibly, never the acquisition.
            return self._offer_values(None, generation)

    def _offer_values(self, values, generation):
        if values is None:
            return bool(self._library.offer(self._engine, generation, None))
        (index, request, sequence, boot_id, symbol, source, started, received,
         classified, nonce, kind, movement, latency) = values
        boot_id, symbol, source = boot_id.encode(), symbol.encode(), source.encode()
        with self._lock:
            self._sample.__init__(index, started, received, classified, latency, movement,
                                  request, sequence, nonce, _SOURCES[kind], boot_id, symbol, source,
                                  len(boot_id), len(symbol), len(source))
            return bool(self._library.offer(self._engine, generation, self._address))

    @staticmethod
    def _mapping_values(row, source_kind):
        """Rows without a snapshot follow the Python engine's conversion and checks."""
        try:
            values = tuple(row[key] for key in _CAPTURE_KEYS[:10]) + (
                source_kind, round(row['movement_pct'] * 1_000_000), round(row['latency_us'] * 1000))
        except (KeyError, TypeError, ValueError, OverflowError):
            return None
        return values if _capture_values_valid(values) else None

    def _native_status(self):
        status = _Status()
        self._library.status(self._engine, ctypes.byref(status))
        return status

    def _refuse_generation(self):
        # No capture has generation 0, so the engine counts this as a refused generation.
        return bool(self._library.offer(self._engine, 0, None))

    def _native_progress(self):
        progress = _Progress()
        if (self._library.progress(self._engine, ctypes.byref(progress), ctypes.sizeof(progress)) or
                progress.version != PROGRESS_VERSION):
            raise RuntimeError('native capture engine refused a progress snapshot')
        return progress

    def _native_wake(self):
        stats = _WakeStats()
        self._library.wake_stats(self._engine, ctypes.byref(stats), ctypes.sizeof(stats))
        return stats

    def _native_stages(self):
        stats = _StageStats()
        self._library.stage_stats(self._engine, ctypes.byref(stats), ctypes.sizeof(stats))
        return stats

    def progress(self):
        """One coherent snapshot of the engine, as CaptureHandle.progress."""
        p = self._native_progress()
        durable = bool(p.flags & _DURABLE)
        return summarize_progress(
            {name: getattr(p, name) for name in PROGRESS_COUNTERS},
            durable=p.durable if durable else None, durable_ns=p.durable_ns if durable else None,
            oldest_pending_ns=p.oldest_pending_ns if p.flags & _OLDEST else None,
            under_pressure=bool(p.flags & _PRESSURE), writer_alive=bool(p.flags & _WRITER_ALIVE))

    def wake_counters(self):
        """Writer wake policy counters, as CaptureHandle.wake_counters."""
        stats = self._native_wake()
        counters: dict[str, int | str] = {name: getattr(stats, name) for name in _WAKE_STATS}
        counters['policy'] = self.config.resolved_wake()[0]
        return counters

    def stage_timing(self):
        """Capture stage timing since start, as CaptureHandle.stage_timing."""
        stats = self._native_stages()
        raw = {name: getattr(stats, name) for name in ('enabled', 'clock_resolution_ns', 'dropped', 'synced', 'sync_ns')}
        least = self._native_progress()  # Taken later, so no stage counted above lacks its minimum.
        for name in STAGE_NAMES:
            h = getattr(stats, name)
            raw[name] = dict(count=h.count, sum_ns=h.sum_ns, max_ns=h.max_ns, buckets=list(h.buckets),
                             min_ns=getattr(least, f'{name}_min_ns'))
        return summarize_stages(raw)

    def native_counters(self):
        """Engine counters beyond CaptureStatus, including the first errno, for diagnostics."""
        status = self._native_status()
        return {name: getattr(status, name) for name in (
            'writer_waits', 'flushes', 'os_writes', 'bytes_written', 'max_flush_delay_ns', 'os_error')}

    def status(self):
        s = self._native_status()
        primary, cleanup, alive = _ERRORS[s.primary_error], _ERRORS[s.cleanup_error], bool(s.writer_alive)
        state = ('recording' if not s.closed else 'stopping' if alive else 'failed' if primary or cleanup else
                 # Complete first: a cancel after the footer discarded nothing.
                 'complete' if s.complete else 'cancelled' if s.cancelled else 'incomplete')
        return CaptureStatus(self.capture_id, self.session_id, self.generation, state, s.offered, s.admitted,
                             s.rejected, s.written, s.failed, s.discarded, s.pending, s.pending_bytes,
                             s.high_water_records, s.high_water_bytes, alive, bool(s.complete), bool(s.synced),
                             primary, _ERRORS[s.shutdown_error], cleanup)

    def wait(self, *, timeout=None):
        if timeout is not None:
            _timeout(timeout)
        self._join(timeout, True)
        return self.status()

    def _request_stop(self, cancel=False):
        self._library.request_stop(self._engine, cancel)

    def _poll(self, timeout):
        self._join(timeout, False)
        return self.status()

    def _join(self, timeout, record):
        # Short slices keep Ctrl-C responsive during long native waits.
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            left = .1 if deadline is None else min(.1, max(0, deadline - time.monotonic()))
            if self._library.join(self._engine, int(left * 1e9), 0):
                return
            if deadline is not None and time.monotonic() >= deadline:
                self._library.join(self._engine, 0, record)
                return

    def __del__(self):
        # Nothing can offer to an unreferenced handle, so let its writer finish. If
        # storage blocks it, leaking the engine is safer than freeing it. A forked
        # child has no writer thread, and its copy of the locks may stay held.
        engine = getattr(self, '_engine', None)
        if engine is not None and engine.value is not None and os.getpid() == self._process:
            self._library.request_stop(engine, False)
            self._library.join(engine, 1_000_000_000, 0)
            self._library.destroy(engine)
