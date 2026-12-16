"""Adapter giving a native capture engine the CaptureHandle interface.

It works with any library implementing include/pb_capture.h, so the C++20 and
Rust engines run through exactly the same host code. ctypes keeps one binary
usable on every supported Python version, without a compiled extension module.
"""
import ctypes
from ctypes import c_char_p, c_int, c_int32, c_int64, c_size_t, c_uint32, c_uint64, c_void_p
import os
from pathlib import Path
import threading
import time
import uuid

from pi.capture import _open_output, _remove_unused_output, _snapshot_from_row, _timeout
from pi.capture_format import _canonical_body, make_header
from pi.capture_models import CaptureConfig, CaptureStatus
from pi._sample_snapshot import _SampleSnapshot

ABI_VERSION = 1
_ERRORS = (None, 'counter_limit', 'duration_limit', 'invalid_record', 'record_limit', 'queue_limit',
           'byte_limit', 'file_limit', 'write_failed', 'flush_failed', 'sync_failed', 'close_failed',
           'drain_timeout', 'cleanup_timeout')
_SOURCES = {'physical_usb': 0, 'software_fixture': 1, 'custom': 2}


class _Config(ctypes.Structure):
    _fields_ = [(name, c_uint64) for name in (
        'max_pending_records', 'max_pending_bytes', 'max_record_bytes', 'max_file_bytes',
        'max_duration_ns', 'flush_records', 'flush_interval_ns', 'wake_records', 'generation')] + [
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
            'primary_error', 'shutdown_error', 'cleanup_error')]


class Library:
    def __init__(self, path):
        # Short bounded calls keep the GIL: the writer never needs it, so they
        # cannot deadlock, and acquisition avoids waiting to take it back.
        held, released = ctypes.PyDLL(str(path)), ctypes.CDLL(str(path))

        def bind(library, name, result, *arguments):
            function = getattr(library, name)
            function.restype, function.argtypes = result, arguments
            return function
        self.version = bind(held, 'pb_abi_version', c_uint32)
        if self.version() != ABI_VERSION:
            raise RuntimeError('native capture engine has an unsupported interface version')
        self.name = bind(held, 'pb_engine_name', c_char_p)().decode('ascii')
        self.offer = bind(held, 'pb_engine_offer', c_int, c_void_p, c_uint64, c_void_p)
        self.status = bind(held, 'pb_engine_status', None, c_void_p, c_void_p)
        self.request_stop = bind(held, 'pb_engine_request_stop', None, c_void_p, c_int)
        self.start = bind(released, 'pb_engine_start', c_int, c_void_p, c_void_p)
        self.join = bind(released, 'pb_engine_join', c_int, c_void_p, c_int64, c_int)
        self.destroy = bind(released, 'pb_engine_destroy', c_int, c_void_p)


class NativeCaptureHandle:
    """One native capture. The engine is freed only with its last reference."""
    _engine = None

    def __init__(self, library, path, *, session_id, generation, config=None, wake_records=1, _fd=None):
        self.config = config if config is not None else CaptureConfig()
        if not isinstance(self.config, CaptureConfig):
            raise TypeError('config must be CaptureConfig')
        if self.config.max_file_bytes < 32768 + self.config.max_record_bytes:
            raise ValueError('file budget must include one record and control reserve')
        if type(generation) is not int or not 1 <= generation < 1 << 64:
            raise ValueError('generation must be positive uint64')
        if str(uuid.UUID(session_id)) != session_id:
            raise ValueError('session_id must be canonical UUID')
        self._library, self.engine_name = library, library.name
        self.capture_id = str(uuid.uuid4())
        self.session_id, self.generation, self.path = session_id, generation, Path(path)
        self._sample, self._lock = _Sample(), threading.Lock()
        self._address = ctypes.addressof(self._sample)
        header = _canonical_body(make_header(self.capture_id, session_id, generation, self.config))
        c = self.config
        file = _open_output(self.path) if _fd is None else None
        try:
            # The engine gets its own descriptor; this object closes the original.
            fd = os.dup(file.fileno()) if file is not None else _fd
            engine = c_void_p()
            native = _Config(c.max_pending_records, c.max_pending_bytes, c.max_record_bytes, c.max_file_bytes,
                             max(1, int(c.max_duration_s * 1e9)), c.flush_records,
                             max(1, int(c.flush_interval_s * 1e9)), wake_records, generation,
                             self.capture_id.encode('ascii'), session_id.encode('ascii'), header, len(header),
                             fd, c.fsync)
            try:
                error = library.start(ctypes.byref(native), ctypes.byref(engine))
            except BaseException:
                os.close(fd)
                raise
            if error:
                os.close(fd)
                raise OSError(error, 'native capture engine could not start')
        except BaseException:
            if file is not None:
                _remove_unused_output(self.path, file)
            raise
        finally:
            if file is not None:
                file.close()
        self._engine = engine

    def _offer_sample(self, row, source_kind, generation):
        if type(row) is not _SampleSnapshot:
            row = _snapshot_from_row(row, source_kind, generation)
        elif row.generation != generation:
            return False
        if row is None or not row.capture_valid:
            return bool(self._library.offer(self._engine, generation, None))
        (index, request, sequence, boot_id, symbol, source, started, received,
         classified, nonce, kind, movement, latency) = row.capture_values
        boot_id, symbol, source = boot_id.encode(), symbol.encode(), source.encode()
        with self._lock:
            self._sample.__init__(index, started, received, classified, latency, movement,
                                  request, sequence, nonce, _SOURCES[kind], boot_id, symbol, source,
                                  len(boot_id), len(symbol), len(source))
            return bool(self._library.offer(self._engine, generation, self._address))

    def counters(self):
        """Raw native counters, including writer waits and system writes."""
        raw = _Status()
        self._library.status(self._engine, ctypes.byref(raw))
        return {name: getattr(raw, name) for name, _ in _Status._fields_}

    def status(self):
        s = _Status()
        self._library.status(self._engine, ctypes.byref(s))
        primary, cleanup, alive = _ERRORS[s.primary_error], _ERRORS[s.cleanup_error], bool(s.writer_alive)
        state = ('recording' if not s.closed else 'stopping' if alive else 'failed' if primary or cleanup else
                 'cancelled' if s.cancelled else 'complete' if s.complete else 'incomplete')
        return CaptureStatus(self.capture_id, self.session_id, self.generation, state, s.offered, s.admitted,
                             s.rejected, s.written, s.failed, s.discarded, s.pending, s.pending_bytes,
                             s.high_water_records, s.high_water_bytes, alive, bool(s.complete), bool(s.synced),
                             primary, _ERRORS[s.shutdown_error], cleanup)

    def stop(self, *, timeout=5, cancel=False):
        _timeout(timeout)
        if type(cancel) is not bool:
            raise ValueError('cancel must be boolean')
        self._request_stop(cancel)
        return self.wait(timeout=timeout)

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
                return True
            if deadline is not None and time.monotonic() >= deadline:
                return bool(self._library.join(self._engine, 0, record))

    def __del__(self):
        # A live writer keeps its engine: leaking is safer than freeing it.
        if self._engine is not None:
            self._library.destroy(self._engine)
