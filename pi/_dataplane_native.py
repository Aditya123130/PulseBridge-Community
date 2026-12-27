"""Host side of the optional C++20 data plane (native/pb_dataplane.h, ABI 1).

The Python reference path (protocol.BinaryFrames, the checks in
SerialWorker.exchange and engine.Analyzer) stays the oracle and the fallback.
Results are read with one struct.unpack_from per call: a ctypes Structure
field read costs more than the native work it reports.
"""
from __future__ import annotations

import ctypes
from ctypes import c_char_p, c_double, c_int, c_int32, c_size_t, c_uint16, c_uint32, c_uint64, c_void_p
from functools import lru_cache
import math
from pathlib import Path
import struct
import sys

from .engine import WINDOW, Analyzer
from .protocol import SYMBOLS

ABI_VERSION = 1
LIBRARY = Path(__file__).with_name('libpulsebridge_dataplane.so')
DECISIONS = ('WARMUP', 'STAY', 'BUY', 'SELL')
FEED_ERRORS = (None, 'format_errors', 'crc_errors', 'parser_overflows')
MAX_EVENTS = 128
_SYMBOL_INDEX = {name: index for index, name in enumerate(SYMBOLS)}


class _Config(ctypes.Structure):
    _fields_ = [('threshold', c_double), ('ready_n', c_uint32), ('reserved', c_uint32)]


class _Identity(ctypes.Structure):
    _fields_ = [(name, c_uint32) for name in (
        'nonce', 'request_id', 'expected_mode', 'expected_boot', 'boot_valid', 'boot',
        'sequence_valid', 'sequence')]


class _Analysis(ctypes.Structure):
    _fields_ = [(name, c_uint32) for name in (
        'history_n', 'decision', 'has_mean', 'has_std', 'has_z', 'stats_valid')] + [
        (name, c_double) for name in ('mean_pct', 'std_pct', 'z')]


class _Result(ctypes.Structure):
    _fields_ = [(name, c_uint32) for name in (
        'accepted', 'error_kinds', 'error_order0', 'error_order1', 'error_order2', 'format_errors',
        'crc_errors', 'parser_overflows', 'events', 'frames', 'nonce', 'request_id', 'boot', 'sequence',
        'esp_us')] + [('ppm', c_int32)] + [(name, c_uint32) for name in (
            'symbol', 'sequence_gap', 'boot_changed', 'w0', 'w1', 'w2', 'w3', 'w4', 'w5', 'reserved')] + [
        (name, c_uint64) for name in ('parse_end_ns', 'analysis_start_ns', 'analysis_end_ns')] + [
        ('analysis', _Analysis), ('event_codes', ctypes.c_uint8 * MAX_EVENTS)]


# accepted .. reserved (25 x u32/i32), 3 x u64, analysis (6 x u32, 3 x f64).
_RESULT = struct.Struct('<15Ii10I3Q6I3d')
_ANALYSIS = struct.Struct('<6I3d')
assert _RESULT.size == _Result.event_codes.offset
assert _ANALYSIS.size == ctypes.sizeof(_Analysis)
_EVENTS_OFFSET = _Result.event_codes.offset


class EngineUnavailable(Exception):
    """The native data plane cannot be used here; the argument is a finite code."""


class Library:
    def __init__(self, path):
        # Calls are short and bounded: keep the GIL (PyDLL) instead of paying to
        # release and reacquire it around a few microseconds of work.
        try:
            held = ctypes.PyDLL(str(path))
        except OSError:
            raise EngineUnavailable('load_failed') from None

        def bind(name, result, *arguments):
            function = getattr(held, name)
            function.restype, function.argtypes = result, arguments
            return function
        try:
            sizes = [ctypes.sizeof(s) for s in (_Config, _Identity, _Analysis, _Result)]
            if (bind('pb_dp_abi_version', c_uint32)() != ABI_VERSION or
                    bind('pb_dp_abi_matches', c_int, c_size_t, c_size_t, c_size_t, c_size_t)(*sizes) != 1):
                raise EngineUnavailable('incompatible')
            self.create = bind('pb_dp_create', c_int, c_void_p, c_void_p)
            self.destroy = bind('pb_dp_destroy', None, c_void_p)
            self.reset_frames = bind('pb_dp_reset_frames', None, c_void_p)
            self.feed_binary = bind('pb_dp_feed_binary', c_int, c_void_p, c_char_p, c_size_t, c_void_p, c_void_p)
            self.analyze = bind('pb_dp_analyze', c_int, c_void_p, c_uint32, c_int32, c_void_p)
            self.window_append = bind('pb_dp_window_append', c_int, c_void_p, c_uint32, c_int32)
            self.window_values = bind('pb_dp_window_values', c_uint32, c_void_p, c_uint32, c_void_p, c_uint32)
            self.window_length = bind('pb_dp_window_length', c_uint32, c_void_p, c_uint32)
            self.crc16 = bind('pb_dp_crc16', c_uint16, c_char_p, c_size_t)
            self.ratio = bind('pb_dp_ratio', c_double, c_uint64, c_uint64)
        except AttributeError:
            raise EngineUnavailable('incompatible') from None


@lru_cache(maxsize=None)
def _load(path):
    return Library(path)


def installed(path=None):
    """Return (library, None) or (None, reason) without raising.

    Reasons are unsupported_platform, not_installed, load_failed and incompatible,
    the same finite set the capture engine reports.
    """
    if not sys.platform.startswith('linux'):
        return None, 'unsupported_platform'
    path = Path(path or LIBRARY)  # tests point LIBRARY at another build
    if not path.is_file():
        return None, 'not_installed'
    try:
        return _load(str(path)), None
    except EngineUnavailable as error:
        return None, str(error.args[0])


class _Plane:
    """One owned native data plane; freed exactly once."""
    def __init__(self, library, threshold, ready_n):
        self.library = library
        self.handle = c_void_p()
        config = _Config(threshold, ready_n, 0)
        code = library.create(ctypes.byref(config), ctypes.byref(self.handle))
        if code:
            raise OSError(code, 'native data plane could not be created')

    def __del__(self):
        handle, self.handle = getattr(self, 'handle', None), None
        if handle:
            self.library.destroy(handle)


class _WindowView:
    """Read-only RingWindow view: len() is cached, values are copied on demand.

    It holds the plane, not the analyzer: a cycle would keep a closed client's
    native memory until the garbage collector runs.
    """
    __slots__ = ('_plane', '_lengths', '_index')

    def __init__(self, plane, lengths, index):
        self._plane, self._lengths, self._index = plane, lengths, index

    def __len__(self):
        return self._lengths[self._index]

    def _ppm(self):
        plane = self._plane
        out = (c_int32 * WINDOW)()
        count = plane.library.window_values(plane.handle, self._index, out, WINDOW)
        return list(out[:count])

    @property
    def values(self):
        return self._ppm()

    def __iter__(self):
        return (x / 10000 for x in self._ppm())

    def __getitem__(self, index):
        return self._ppm()[index] / 10000

    def append(self, value):
        """RingWindow.append: stores round(value * 10000), within the protocol range."""
        plane = self._plane
        if plane.library.window_append(plane.handle, self._index, round(value * 10000)):
            raise ValueError('window value outside the protocol range')
        self._lengths[self._index] = plane.library.window_length(plane.handle, self._index)

    def statistics(self):
        """RingWindow.statistics, from the same exact integer sums."""
        values = self._ppm()
        n, total = len(values), sum(values)
        mean = total / n / 10000 if n else None
        numerator = n * sum(x * x for x in values) - total * total
        return mean, (math.sqrt(numerator / (n * (n - 1))) / 10000 if n >= 2 else None)


class NativeAnalyzer:
    """engine.Analyzer with its six windows held by the native data plane.

    Movements must be ppm / 10000 with |ppm| <= 1000000, as every protocol 3
    sample is. load() and save() keep the Python CSV format and checks.
    """
    def __init__(self, library, threshold=2.0, history=None, *, source=None):
        reference = source if source is not None else Analyzer(threshold, history)
        self.threshold = reference.threshold
        self.source = reference.source
        ready = 100 if self.source.startswith('Imported:') else WINDOW
        self._plane = _Plane(library, float(self.threshold), ready)
        self._lengths = [0] * len(SYMBOLS)
        self.windows = {name: _WindowView(self._plane, self._lengths, i) for i, name in enumerate(SYMBOLS)}
        for index, name in enumerate(SYMBOLS):
            for ppm in reference.windows[name].values:
                if library.window_append(self._plane.handle, index, ppm):
                    raise ValueError('history value outside the protocol range')
            self._lengths[index] = library.window_length(self._plane.handle, index)
        self._analysis = _Analysis()
        self._analysis_address = ctypes.addressof(self._analysis)

    def process(self, symbol, movement):
        if type(movement) not in (int, float) or not math.isfinite(movement):
            raise ValueError('native analysis needs a protocol 3 movement (ppm / 10000)')
        ppm = round(movement * 10000)
        if abs(ppm) > 1_000_000 or ppm / 10000 != movement:
            raise ValueError('native analysis needs a protocol 3 movement (ppm / 10000)')
        index = _SYMBOL_INDEX[symbol]
        plane = self._plane
        if plane.library.analyze(plane.handle, index, ppm, self._analysis_address):
            raise ValueError('invalid native analysis input')
        values = _ANALYSIS.unpack_from(self._analysis)
        self._lengths[index] += self._lengths[index] < WINDOW
        return analysis_dict(values)

    def save(self, path):
        Analyzer.save(self, path)  # type: ignore[arg-type]


def analysis_dict(v):
    """The Analysis mapping from (history_n, decision, has_mean, has_std, has_z, valid, mean, std, z)."""
    return {"history_n": v[0], "mean_pct": v[6] if v[2] else None, "std_pct": v[7] if v[3] else None,
            "z": v[8] if v[4] else None, "decision": DECISIONS[v[1]], "stats_valid": bool(v[5])}


class NativeBinaryPath:
    """Fused binary frame reassembly, identity checks and analysis for one worker."""
    def __init__(self, analyzer: NativeAnalyzer):
        self.analyzer = analyzer
        self._plane = analyzer._plane
        self._library = analyzer._plane.library
        self.identity = _Identity()
        self._identity_address = ctypes.addressof(self.identity)
        self.result = _Result()
        self._result_address = ctypes.addressof(self.result)
        self._feed = self._library.feed_binary
        self._boots = {}

    def reset(self):
        self._library.reset_frames(self._plane.handle)

    def boot_value(self, text):
        """uint32 of a canonical boot id string, or None for any other string."""
        value = self._boots.get(text)
        if value is None and type(text) is str and len(text) == 8:
            try:
                parsed = int(text, 16)
            except ValueError:
                return None
            if f'{parsed:08X}' == text:
                if len(self._boots) > 64:
                    self._boots.clear()
                self._boots[text] = value = parsed
        return value

    def feed(self, chunk, nonce, request_id, expected_boot, boot, sequence):
        """One chunk. Returns (fields, event codes); fields is the _RESULT tuple."""
        identity = self.identity
        identity.nonce, identity.request_id = nonce, request_id
        if expected_boot is None:
            identity.expected_mode = 0
        else:
            expected = self.boot_value(expected_boot)
            identity.expected_mode, identity.expected_boot = (2, 0) if expected is None else (1, expected)
        known = None if boot is None else self.boot_value(boot)
        if boot is not None and known is None:
            # Unreachable: boot is None, a handshake boot id or a packet's, all canonical.
            # Never switch parsers mid-session; fail the exchange visibly instead.
            raise ValueError('worker boot id is not a canonical 8-digit hex string')
        identity.boot_valid, identity.boot = (0, 0) if known is None else (1, known)
        identity.sequence_valid, identity.sequence = (0, 0) if sequence is None else (1, sequence)
        if self._feed(self._plane.handle, chunk, len(chunk), self._identity_address, self._result_address):
            raise ValueError('invalid native feed')
        fields = _RESULT.unpack_from(self.result)
        events = fields[8]
        codes = bytes(self.result.event_codes[:events]) if events else b''
        if fields[0]:
            lengths = self.analyzer._lengths
            lengths[:] = fields[19:25]
        return fields, codes
