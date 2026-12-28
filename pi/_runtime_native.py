"""Host side of the C++20 session runtime (native/pb_runtime.h), for Client(engine="native").

One Runtime object owns one native session. The library is freed of it only with the last
reference, and only after the session ended, so no call can use a freed handle: a caller
holds a reference for as long as its call lasts.
"""
import atexit
import ctypes
from ctypes import c_char, c_char_p, c_double, c_int, c_int32, c_int64, c_size_t, c_uint32, c_uint64, c_void_p
from errno import EINTR, ENODATA, EPERM, ETIMEDOUT
from functools import lru_cache
import os
from pathlib import Path
import struct
import sys
import threading
import time
import weakref

from ._interrupt import Guard
from ._capture_native import EngineUnavailable, _Progress, _StageStats, _Status, _WakeStats, _whole
from .errors import InvalidStateError
from .protocol import SYMBOLS
from .sdk_models import _SOURCE_KINDS, Sample
from .version import __version__

ABI_VERSION = 1
LIBRARY = Path(__file__).with_name('libpulsebridge_runtime.so')
# Serial port, capture, software device, live captures, batch reads (PB_RT_CAP_*).
CAPABILITIES = {'serial': 0x01, 'capture': 0x02, 'replay': 0x04, 'synthetic': 0x08, 'schedule': 0x10,
                'live_capture': 0x20, 'batch_read': 0x40}
_REQUIRED = 0x01 | 0x02 | 0x08 | 0x20 | 0x40
_SLICE = .1  # A native wait never lasts longer, so Ctrl-C stays responsive.

CREATED, RUNNING, STOPPING, FINALIZING, TERMINAL = range(5)
SYNTHETIC, SERIAL = 1, 2
CLOSED_LOOP, PERIODIC = 0, 1
FAILED = 3  # outcome
OPEN_FAILED = 6  # The first of the reasons that make a session fail.
_STATE, _OUTCOME, _REASON, _CAPTURE_STATE = 1, 2, 3, 4  # PB_RT_NAME_*


def _many(kind, names):
    return [(name, kind) for name in names.split()]


class _Workload(ctypes.Structure):
    _fields_ = [*_many(c_uint32, 'kind reserved'), *_many(c_uint64, 'interval_ns period_ns burst_events'),
                ('schedule_ns', c_void_p), ('schedule_length', c_uint64)]


class _Synthetic(ctypes.Structure):
    _fields_ = [*_many(c_uint32, 'seed read_chunk'), *_many(
        c_uint64, 'reply_delay_ns corrupt_every drop_every stale_every duplicate_every disconnect_after'),
        *_many(c_uint32, 'fail_open fail_handshake')]


class _Serial(ctypes.Structure):
    _fields_ = [('port', c_char_p), *_many(c_uint32, 'port_length baud board_profile device_seed')]


class _Capture(ctypes.Structure):
    _fields_ = [*_many(c_char_p, 'path capture_id'), *_many(c_uint32, 'path_length fsync'), *_many(
        c_uint64, 'max_pending_records max_pending_bytes max_record_bytes max_file_bytes max_duration_ns '
                  'flush_records flush_interval_ns wake_budget_ns'),
        *_many(c_uint32, 'wake_policy wake_max_batch stage_timing reserved')]


class _Config(ctypes.Structure):
    _fields_ = [*_many(c_uint32, 'abi_version transport'), *_many(
        c_uint64, 'required_capabilities max_events max_duration_ns response_timeout_ns'), ('threshold', c_double),
        *_many(c_uint32, 'ready_n sample_capacity nonce reserved'), ('generation', c_uint64),
        ('session_id', c_char_p), ('workload', _Workload), ('synthetic', _Synthetic), ('serial', _Serial),
        ('capture', _Capture)]


class _SessionStatus(ctypes.Structure):
    _fields_ = [*_many(c_uint32, 'state outcome reason os_error stop_requested cancel_requested capture_state '
                                 'capture_primary_error capture_cleanup_error capture_os_error'),
                *_many(c_uint64, 'samples queued delivered dropped discarded capture_offered capture_admitted '
                                 'capture_rejected capture_written capture_failed capture_discarded capture_pending'),
                ('session_id', c_char * 40), ('capture_id', c_char * 40)]


class _Histogram(ctypes.Structure):
    _fields_ = [*_many(c_uint64, 'count sum_ns max_ns'), ('buckets', c_uint64 * 65)]


class _Metrics(ctypes.Structure):
    _fields_ = [*_many(c_uint64, 'requests responses timeouts abandoned format_errors crc_errors parser_overflows '
                                 'stale_replies duplicate_replies out_of_order_replies sequence_gaps boot_changes '
                                 'reads bytes_rx bytes_tx start_ns stop_ns running_ns acquire_cpu_ns'),
                *_many(_Histogram, 'exchange host lateness')]


class _Event(ctypes.Structure):
    _fields_ = [*_many(c_uint64, 'sequence time_ns detail'), *_many(c_uint32, 'code os_error')]


class _Stage(ctypes.Structure):
    _fields_ = [('durations', _Histogram), ('min_ns', c_uint64)]


class _Observation(ctypes.Structure):
    _fields_ = [*_many(c_uint32, 'version state capture_state epoch_nonce'), *_many(
        c_uint64, 'snapshot_ns epoch epoch_started_ns epoch_requests epoch_samples samples frames clock_anomalies '
                  'queued queue_capacity queue_high_water oldest_queued_ns'),
        *_many(_Stage, 'validate process accept'),
        ('capture', _Progress), ('wake', _WakeStats), ('stages', _StageStats)]


# pb_rt_sample. Unpacking whole rows is several times faster than reading ctypes fields.
_ROW = struct.Struct('=6Q3di11I')
_EVENT_CAPACITY = 64


class Library:
    def __init__(self, path):
        # Short bounded calls keep the GIL: the acquisition thread never needs it. Calls that
        # wait for a link, a disk or a sample release it.
        try:
            held, released = ctypes.PyDLL(str(path)), ctypes.CDLL(str(path))
        except OSError:  # Wrong architecture, damaged file or missing system library.
            raise EngineUnavailable('load_failed') from None

        def bind(library, name, result, *arguments):
            function = getattr(library, 'pb_rt_' + name)
            function.restype, function.argtypes = result, arguments
            return function
        try:
            if bind(held, 'abi_version', c_uint32)() != ABI_VERSION:
                raise EngineUnavailable('incompatible')
            self.capabilities = bind(held, 'capabilities', c_uint64)()
            self.version = bind(held, 'software_version', c_char_p)().decode()
            self.config_init = bind(held, 'config_init', c_int, c_void_p, c_size_t)
            self.status = bind(held, 'status', c_int, c_void_p, c_void_p, c_size_t)
            self.metrics = bind(held, 'metrics', c_int, c_void_p, c_void_p, c_size_t)
            self.observe = bind(held, 'observe', c_int, c_void_p, c_void_p, c_size_t)
            self.events = bind(held, 'events', c_int, c_void_p, c_uint64, c_void_p, c_size_t, c_uint32, c_void_p)
            self.request_stop = bind(held, 'request_stop', c_int, c_void_p, c_int)
            self.name = bind(held, 'name', c_char_p, c_uint32, c_uint32)
            self.capture_stop = bind(held, 'capture_stop', c_int, c_void_p, c_int)
            self.capture_status = bind(held, 'capture_status', c_int, c_void_p, c_void_p, c_size_t)
            read = (c_void_p, c_void_p, c_size_t, c_uint32, c_uint32, c_int64, c_void_p)
            self.take = bind(held, 'read_batch', c_int, *read)  # Only with a timeout of 0.
            self.read = bind(released, 'read_batch', c_int, *read)
            self.create = bind(released, 'create', c_int, c_void_p, c_size_t, c_void_p)
            self.start = bind(released, 'start', c_int, c_void_p)
            self.wait = bind(released, 'wait', c_int, c_void_p, c_int64)
            self.destroy = bind(released, 'destroy', c_int, c_void_p)
            self.capture_start = bind(released, 'capture_start', c_int, c_void_p, c_void_p, c_size_t)
            self.capture_wait = bind(released, 'capture_wait', c_int, c_void_p, c_int64)
        except AttributeError:  # Some other shared library, or an older runtime.
            raise EngineUnavailable('incompatible') from None
        # A library of another version of the package would pass the ABI check and still behave differently.
        if self.capabilities & _REQUIRED != _REQUIRED or self.version != __version__:
            raise EngineUnavailable('incompatible')
        if self.config_init(ctypes.byref(_Config()), ctypes.sizeof(_Config)):
            raise EngineUnavailable('incompatible')

    def label(self, kind, code):
        name = self.name(kind, code)
        return 'unknown' if name is None else name.decode('ascii')

    def capability_names(self):
        return tuple(name for name, bit in CAPABILITIES.items() if self.capabilities & bit)


def load(path):
    """Load one library file, or raise EngineUnavailable."""
    if not sys.platform.startswith('linux'):
        raise EngineUnavailable('unsupported_platform')
    if not Path(path).is_file():
        raise EngineUnavailable('not_installed')
    if not _whole(Path(path)):
        raise EngineUnavailable('load_failed')
    return Library(path)


@lru_cache(maxsize=1)
def installed():
    """Return (library, None) or (None, reason). Only the packaged file is considered."""
    try:
        return load(LIBRARY), None
    except EngineUnavailable as error:
        return None, str(error)


def _build_samples(rows, generation, _new=Sample.__new__, _set=object.__setattr__, _symbols=tuple(SYMBOLS)):
    """Samples from pb_rt_sample rows.

    The constructor's checks cost more than the whole exchange. They hold here by the types
    and the clock of the runtime; the tests rebuild samples through the constructor.
    """
    samples = []
    for (index, _due, started, _written, received, classified, _mean, _std, _z, movement, symbol, _decision,
         _history, request, nonce, sequence, _gap, boot, _device, source, _flags) in rows:
        sample = _new(Sample)
        _set(sample, '__dict__', {
            'index': index, 'request_id': request, 'sequence': sequence, 'boot_id': '%08X' % boot,
            'symbol': _symbols[symbol], 'movement_pct': movement / 10000, 'source': 'SYNTHETIC',
            'source_kind': _SOURCE_KINDS[source], 'latency_us': (classified - started) / 1000,
            'request_started_ns': started, 'received_ns': received, 'classified_ns': classified,
            'nonce': nonce, 'generation': generation})
        samples.append(sample)
    return samples


_runtimes: 'weakref.WeakSet[Runtime]' = weakref.WeakSet()
_exiting = False


@atexit.register
def _end_sessions():
    """At exit: let captures finish for up to a second, then cancel. Nothing is freed, because
    daemon threads may still be inside a call."""
    global _exiting
    _exiting = True
    mine = [runtime for runtime in list(_runtimes) if runtime._process == os.getpid()]
    for runtime in mine:
        runtime._library.request_stop(runtime._handle, 0)
    deadline = time.monotonic() + 1
    for runtime in mine:
        if runtime._library.wait(runtime._handle, max(0, int((deadline - time.monotonic()) * 1e9))) == ETIMEDOUT:
            runtime._library.request_stop(runtime._handle, 1)
            runtime._library.wait(runtime._handle, 200_000_000)


class Runtime:
    """One native session. Every method may be called from any thread of the creating process."""

    def __init__(self, library, config):
        self._library, self._handle, self._process = library, c_void_p(), os.getpid()
        self.generation = config.generation
        self._stored: list[Sample] = []  # Read, but their reader was interrupted.
        self._stored_lock = Guard()
        error = library.create(ctypes.byref(config), ctypes.sizeof(config), ctypes.byref(self._handle))
        if error:
            raise OSError(error, os.strerror(error))
        _runtimes.add(self)

    @staticmethod
    def config(library):
        config = _Config()
        library.config_init(ctypes.byref(config), ctypes.sizeof(config))
        config.required_capabilities = _REQUIRED
        return config

    def _own(self):
        if os.getpid() != self._process:
            raise InvalidStateError('A native session does not survive fork; open a new client in the child')
        return self._handle

    def _copy(self, function, kind):
        out = kind()
        error = function(self._own(), ctypes.byref(out), ctypes.sizeof(out))
        if error:
            raise RuntimeError(f'the native runtime refused a snapshot: {os.strerror(error)}')
        return out

    def status(self):
        return self._copy(self._library.status, _SessionStatus)

    def metrics(self):
        return self._copy(self._library.metrics, _Metrics)

    def observe(self):
        return self._copy(self._library.observe, _Observation)

    def capture_status(self):
        return self._copy(self._library.capture_status, _Status)

    def start(self):
        return self._library.start(self._own())

    def stop(self, cancel):
        self._library.request_stop(self._own(), cancel)

    def wait(self, deadline):
        """Whether the session ended by the deadline (time.monotonic)."""
        return self._ended(self._library.wait, deadline) != ETIMEDOUT

    def capture_start(self, capture):
        return self._library.capture_start(self._own(), ctypes.byref(capture), ctypes.sizeof(capture))

    def capture_stop(self, cancel):
        self._library.capture_stop(self._own(), cancel)

    def capture_wait(self, deadline):
        return self._ended(self._library.capture_wait, deadline) != ETIMEDOUT

    def _ended(self, wait, deadline):
        handle = self._own()
        while True:
            left = _SLICE if deadline is None else max(0, deadline - time.monotonic())
            error = wait(handle, int(min(left, _SLICE) * 1e9))
            if error != ETIMEDOUT or (deadline is not None and time.monotonic() >= deadline):
                return error

    def label(self, kind, code):
        return self._library.label(kind, code)

    def events(self, after):
        rows, count = (_Event * _EVENT_CAPACITY)(), c_uint32()
        self._library.events(self._own(), after, ctypes.byref(rows), ctypes.sizeof(_Event), _EVENT_CAPACITY,
                             ctypes.byref(count))
        return rows[:count.value]

    def read(self, most, least, timeout):
        """1 to most samples after waiting up to timeout for least; [] if none came, None if none will."""
        handle, library = self._own(), self._library
        if self._stored:
            kept: list[Sample] = []
            try:
                with self._stored_lock:
                    kept, self._stored = self._stored[:most], self._stored[most:]
                if kept:
                    return kept
            except BaseException:
                with self._stored_lock:
                    self._stored = kept + self._stored
                raise
        buffer, count, got = ctypes.create_string_buffer(_ROW.size * most), c_uint32(), 0
        address, pointer = ctypes.addressof(buffer), ctypes.byref(count)
        try:
            # What is queued is taken with the GIL held: giving it up could cost a whole
            # switch interval (5 ms) when another thread computes.
            error = library.take(handle, address, _ROW.size, most, least, 0, pointer)
            got, count.value = count.value, 0
            if got < least and error in (0, ETIMEDOUT) and timeout > 0:
                deadline = time.monotonic() + timeout
                left = timeout
                while True:
                    if left <= 0:
                        break
                    error = library.read(handle, address + got * _ROW.size, _ROW.size, most - got, least - got,
                                         max(1, int(min(left, _SLICE) * 1e9)), pointer)
                    taken, count.value = count.value, 0
                    got += taken
                    if got >= least or error not in (0, ETIMEDOUT, EINTR):
                        break
                    left = deadline - time.monotonic()  # Last, so that try covers the loop's jump.
            if got:
                return self._samples(buffer, got)
        except BaseException:
            # Ctrl-C: samples already taken go to the next reader. A second Ctrl-C right here, or
            # a lasting lack of memory, still loses them.
            got += count.value
            if got:
                with self._stored_lock:
                    self._stored += self._samples(buffer, got)
            raise
        if error in (ENODATA, EPERM):
            while _exiting and threading.current_thread().daemon:
                # The end of the process ended the session. An exception here would be printed
                # while the interpreter shuts down, which can abort it before Python 3.13.
                time.sleep(1)
            return None
        if error in (0, ETIMEDOUT, EINTR):
            return []
        raise RuntimeError(f'the native runtime refused a read: {os.strerror(error)}')

    def _samples(self, buffer, count):
        return _build_samples(_ROW.iter_unpack(memoryview(buffer)[:count * _ROW.size]), self.generation)

    def __del__(self):
        # Without close, let the session end by itself. If storage blocks it, leaking the
        # session is safer than freeing it. A forked child has no session thread.
        handle = getattr(self, '_handle', None)
        if handle is None or handle.value is None or os.getpid() != self._process:
            return
        library = self._library
        try:
            library.request_stop(handle, 0)
            if library.wait(handle, 1_000_000_000) == ETIMEDOUT:
                library.request_stop(handle, 1)
                library.wait(handle, 200_000_000)
        finally:
            library.destroy(handle)  # Refuses while the session runs.
