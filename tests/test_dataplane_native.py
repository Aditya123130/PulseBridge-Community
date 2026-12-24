"""V8.5 native data plane: conformance and differential tests against the Python oracle.

Seeds: PB_TEST_DIFFERENTIAL_SEEDS (default 300 per test; qualification uses
10000). PB_TEST_DATAPLANE_LIBRARY names a prebuilt library (sanitizer and
planted-defect runs); PB_TEST_REQUIRE_NATIVE=1 turns a missing library into a
failure instead of a skip. Test switches avoid the PULSEBRIDGE_* names, which the
client reads as its configuration. Every comparison is exact: floats are compared by their bit patterns.
"""
import binascii
import gc
import os
from pathlib import Path
import random
import struct
import sys
import tempfile
import threading
import time
import unittest
import uuid
import weakref

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pi.engine import Analyzer, State  # noqa: E402
from pi.errors import ConfigurationError  # noqa: E402
from pi.observability import ObservationStore  # noqa: E402
from pi.protocol import RESPONSE, SYMBOLS, BinaryFrames  # noqa: E402
from pi import dataplane_selection  # noqa: E402
from pi import _dataplane_native as dp  # noqa: E402



def _test_library():
    """PB_TEST_DATAPLANE_LIBRARY, else the library in pi/, else a fresh build (as the capture tests do)."""
    if os.environ.get('PB_TEST_DATAPLANE_LIBRARY'):
        dp.LIBRARY = Path(os.environ['PB_TEST_DATAPLANE_LIBRARY'])
    elif dp.installed()[0] is None:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import capture_native_fixture as fixture
        try:
            dp.LIBRARY = fixture.dataplane_path()
        except unittest.SkipTest:
            pass  # no compiler: reported below as unavailable
    return dp.installed()


LIBRARY, REASON = _test_library()
if LIBRARY is None and os.environ.get('PB_TEST_REQUIRE_NATIVE') == '1':
    raise RuntimeError(f'This run must test the native data plane, but it is unavailable: {REASON}')
SEEDS = int(os.environ.get('PB_TEST_DIFFERENTIAL_SEEDS', '300'))
needs_native = unittest.skipIf(LIBRARY is None, f'native data plane unavailable: {REASON}')
TIMING_KEYS = {'latency_us', 'analysis_us', 'write_us', 'wait_us', 'host_us', 'read_us', 'poll_wait_us',
               'validate_us', 'request_started_ns', 'received_ns', 'classified_ns', 'received_at', 'index'}


def bits(value):
    """Exact identity for floats (distinguishes -0.0), ints and None."""
    if type(value) is float:
        return ('f', struct.pack('<d', value))
    if type(value) is dict:
        return {k: bits(v) for k, v in value.items()}
    if type(value) in (list, tuple):
        return [bits(v) for v in value]
    return value


def frame(nonce, request, boot, sequence, ppm, symbol, stamp=0, *, version=3, kind=2, flags=1, reserved=0,
          crc_ok=True):
    raw = RESPONSE.pack(b'PB', version, kind, nonce, request, boot, sequence, stamp, ppm, symbol, flags, reserved)
    crc = binascii.crc_hqx(raw, 0xFFFF) ^ (0 if crc_ok else 0x5A5A)
    return raw + struct.pack('<H', crc)


def movement(rng):
    choice = rng.random()
    if choice < .05:
        return rng.choice((-1_000_000, 1_000_000, 0, 1, -1, 999_999, -999_999))
    if choice < .25:
        return rng.randint(-1_000_000, 1_000_000)
    if choice < .35:
        return rng.choice((5, -5, 0))  # low variance: std below 0.0001
    return rng.randint(-5000, 5000) + rng.randint(-5000, 5000)


class Conformance(unittest.TestCase):
    @needs_native
    def test_crc_vectors_and_random_inputs_match_binascii(self):
        self.assertEqual(LIBRARY.crc16(b'', 0), 0xFFFF)
        self.assertEqual(LIBRARY.crc16(b'123456789', 9), 0x29B1)
        request = bytes.fromhex('504203017856341201000000472a')
        self.assertEqual(LIBRARY.crc16(request[:-2], 12), int.from_bytes(request[-2:], 'little'))
        response = bytes.fromhex('504203027856341201000000ddccbbaa07000000feffffffe0b1ffff020100003408')
        self.assertEqual(LIBRARY.crc16(response[:-2], 32), int.from_bytes(response[-2:], 'little'))
        rng = random.Random(7)
        for _ in range(2000):
            data = rng.randbytes(rng.randint(0, 300))
            self.assertEqual(LIBRARY.crc16(data, len(data)), binascii.crc_hqx(data, 0xFFFF))

    @needs_native
    def test_ratio_is_python_true_division(self):
        rng = random.Random(11)
        cases = [(0, 1), (1, 3), (2**53, 3), (2**53 + 1, 3), (2**54 - 1, 16256), (2**62, 7), (2**63 - 1, 2**62 + 1),
                 (1, 2**62), (3, 2**60 + 1)]
        for n in range(2, 129):
            cases.append((n * 128 * 10**12, n * (n - 1)))
        for _ in range(20000):
            numerator = rng.getrandbits(rng.randint(1, 63))
            denominator = rng.randint(1, rng.choice((16256, 2**20, 2**62)))
            cases.append((numerator, denominator))
        for numerator, denominator in cases:
            self.assertEqual(bits(LIBRARY.ratio(numerator, denominator)), bits(numerator / denominator),
                             (numerator, denominator))

    def test_protocol_movements_round_trip_through_ring_window_rounding(self):
        # RingWindow.append stores round(movement * 10000); the native window stores ppm.
        for ppm in range(-1_000_000, 1_000_001):
            if round(ppm / 10000 * 10000) != ppm:
                self.fail(ppm)


class HostPathHelpers(unittest.TestCase):
    def test_utc_now_keeps_the_v84_format_and_clock(self):
        from datetime import datetime, timezone
        from unittest.mock import patch
        from pi import engine
        for nanoseconds in (0, 999_999, 1_000_000, 1_766_085_176_249_000_123, 1_766_085_176_999_999_999,
                            1_766_085_177_000_000_000, 4_102_444_800_123_456_789):
            engine._utc_text = (-1, '')
            with patch('pi.engine.time.time_ns', return_value=nanoseconds):
                first, second = engine.utc_now(), engine.utc_now()
            expect = datetime.fromtimestamp(nanoseconds // 1000 / 1e6, timezone.utc)
            expect = expect.replace(microsecond=(nanoseconds // 1_000_000 % 1000) * 1000)
            self.assertEqual(first, expect.isoformat(timespec='milliseconds'))
            self.assertIs(second, first)
        before = datetime.now(timezone.utc).isoformat(timespec='milliseconds')
        current = engine.utc_now()
        after = datetime.now(timezone.utc).isoformat(timespec='milliseconds')
        self.assertTrue(before <= current <= after, (before, current, after))
        self.assertRegex(current, r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}\+00:00$')

    def test_adapter_check_is_remembered_only_for_the_confirmed_object(self):
        from pi.transport import SerialWorker
        worker = SerialWorker.__new__(SerialWorker)
        first, second = ScriptedDevice(1, 1, 1), ScriptedDevice(2, 1, 1)
        self.assertTrue(worker._adapter(first))
        self.assertTrue(worker._adapter(first))
        self.assertTrue(worker._adapter(second))
        self.assertFalse(worker._adapter(None))
        self.assertFalse(worker._adapter(object()))


class Reference:
    """The binary branch of SerialWorker.exchange, transcribed for chunk-level fuzzing.

    The worker-level differential below runs the real exchange(); this class
    lets many more random chunk boundaries run quickly.
    """
    def __init__(self, analyzer):
        self.frames, self.analyzer = BinaryFrames(), analyzer
        self.boot = self.sequence = None

    def step(self, chunk, nonce, request, expected):
        packets, errors = self.frames.feed(chunk)
        events, out = [], dict(errors=[(k, c) for k, c in errors.items()])
        for packet in packets:
            if packet['nonce'] != nonce or packet['request_id'] != request:
                events.append(1)
                continue
            if expected is not None and packet['boot_id'] != expected:
                events.append(2)
                continue
            gap = changed = 0
            if self.boot == packet['boot_id'] and self.sequence is not None:
                difference = (packet['sequence'] - self.sequence) & 0xFFFFFFFF
                if difference == 0 or difference >= 0x80000000:
                    events.append(3 if difference == 0 else 4)
                    continue
                if difference > 1:
                    gap = difference - 1
            elif self.boot is not None and self.boot != packet['boot_id']:
                changed = 1
            self.boot, self.sequence = packet['boot_id'], packet['sequence']
            analysis = self.analyzer.process(packet['symbol'], packet['movement_pct'])
            out.update(packet=dict(packet, **analysis), gap=gap, changed=changed)
            break
        out['events'] = events
        out['lengths'] = [len(self.analyzer.windows[s]) for s in SYMBOLS]
        return out


class Native:
    def __init__(self, analyzer):
        self.path = dp.NativeBinaryPath(analyzer)
        self.boot = self.sequence = None

    def step(self, chunk, nonce, request, expected):
        fields, codes = self.path.feed(chunk, nonce, request, expected, self.boot, self.sequence)
        counts = (0, fields[5], fields[6], fields[7])
        out = dict(errors=[(dp.FEED_ERRORS[k], counts[k]) for k in fields[2:2 + fields[1]]])
        if fields[0]:
            boot = f'{fields[12]:08X}'
            self.boot, self.sequence = boot, fields[13]
            packet = {'nonce': fields[10], 'request_id': fields[11], 'boot_id': boot, 'sequence': fields[13],
                      'esp_us': fields[14], 'symbol_id': fields[16], 'symbol': SYMBOLS[fields[16]],
                      'movement_pct': fields[15] / 10000, 'flags': 1, 'source': 'SYNTHETIC', 'protocol_version': 3}
            packet.update(dp.analysis_dict(fields[29:38]))
            out.update(packet=packet, gap=fields[17], changed=fields[18])
            if not fields[26] <= fields[27] <= fields[28]:
                raise AssertionError('stage timestamps out of order')
        out['events'] = list(codes)
        out['lengths'] = [len(self.path.analyzer.windows[s]) for s in SYMBOLS]
        return out


def stream(rng, nonce, boot):
    """Yield (chunk, request_id, expected_boot) covering every parser and identity branch."""
    request = sequence = 0
    expected = f'{boot:08X}' if rng.random() < .8 else None
    pending = bytearray()
    for _ in range(rng.randint(150, 400)):
        request = (request + 1) & 0xFFFFFFFF
        parts = []
        roll = rng.random()
        if roll < .05:
            parts.append(rng.randbytes(rng.randint(1, 40)))
        if roll < .08:
            parts.append(b'P')
        if rng.random() < .05:
            parts.append(frame(nonce, request - 1, boot, sequence, 0, 0))  # stale request
        if rng.random() < .03:
            parts.append(frame(nonce ^ 1, request, boot, (sequence + 1) & 0xFFFFFFFF, 0, 0))
        if rng.random() < .03:
            parts.append(frame(nonce, request, boot ^ 0x10, (sequence + 1) & 0xFFFFFFFF, 0, 0))  # other boot
        if rng.random() < .04:
            parts.append(frame(nonce, request, boot, sequence, 0, 0))  # duplicate
        if rng.random() < .03:
            parts.append(frame(nonce, request, boot, (sequence - 5) & 0xFFFFFFFF, 0, 0))  # out of order
        if rng.random() < .04:
            parts.append(frame(nonce, request, boot, (sequence + 1) & 0xFFFFFFFF, 0, 0, crc_ok=False))
        if rng.random() < .04:
            bad = rng.choice((dict(version=2), dict(kind=1), dict(flags=0), dict(reserved=1)))
            parts.append(frame(nonce, request, boot, (sequence + 1) & 0xFFFFFFFF, 0, 0, **bad))
        if rng.random() < .02:
            parts.append(frame(nonce, request, boot, (sequence + 1) & 0xFFFFFFFF, 1_000_001, 0))
        if rng.random() < .02:
            parts.append(frame(nonce, request, boot, (sequence + 1) & 0xFFFFFFFF, 0, 6))
        if rng.random() < .02 and expected is None:
            boot = rng.getrandbits(32)  # boot change without a handshake identity
        step = rng.choice((1, 1, 1, 1, 2, 3, 2**31 - 1, 2**31, 2**31 + 7)) if rng.random() < .1 else 1
        sequence = (sequence + step) & 0xFFFFFFFF
        if rng.random() < .95:
            parts.append(frame(nonce, request, boot, sequence, movement(rng), rng.randrange(6), rng.getrandbits(32)))
        if rng.random() < .03:
            parts.append(frame(nonce, request, boot, (sequence + 1) & 0xFFFFFFFF, 0, 0))  # after the accepted one
        pending += b''.join(parts)
        if rng.random() < .01:
            pending = bytearray(rng.randbytes(rng.randint(4097, 6000))) + pending  # oversized
        while pending:
            size = rng.choice((1, 2, 7, 33, 34, 35, 64, 200, len(pending)))
            chunk, pending = bytes(pending[:size]), pending[size:]
            if len(chunk) > 4096 and rng.random() < .5:
                yield chunk, request, expected
                continue
            yield chunk, request, expected
        if rng.random() < .01:
            yield b'', request, expected


def prefilled(rng, threshold):
    """An Analyzer whose windows start at random lengths, so every readiness boundary is reached."""
    analyzer = Analyzer(threshold)
    if rng.random() < .4:
        analyzer.source = 'Imported: differential fuzz'
    ready = 100 if analyzer.source.startswith('Imported:') else 128
    for symbol in SYMBOLS:
        size = rng.choice((0, rng.randint(0, 128), ready - 1, ready - 2, ready, 128))
        for _ in range(size):
            analyzer.windows[symbol].append(movement(rng) / 10000)
    return analyzer


def full_window(analyzer, symbol, values):
    for ppm in values:
        analyzer.windows[symbol].append(ppm / 10000)


@needs_native
class ChunkDifferential(unittest.TestCase):
    def test_random_streams_match_reference(self):
        for seed in range(SEEDS):
            rng = random.Random(seed)
            nonce, boot = rng.getrandbits(32), rng.getrandbits(32)
            reference = Reference(prefilled(rng, rng.choice((2.0, 1.0, 0.5, 3.5))))
            # NativeAnalyzer copies the windows and source; the reference keeps its own.
            native = Native(dp.NativeAnalyzer(LIBRARY, source=reference.analyzer))
            for index, (chunk, request, expected) in enumerate(stream(rng, nonce, boot)):
                expect = reference.step(chunk, nonce, request, expected)
                actual = native.step(chunk, nonce, request, expected)
                if bits(actual) != bits(expect):
                    self.fail(f'seed {seed} chunk {index}: {actual} != {expect}')
            for symbol in SYMBOLS:
                self.assertEqual(list(native.path.analyzer.windows[symbol].values),
                                 list(reference.analyzer.windows[symbol].values), (seed, symbol))

    def test_imported_history_sets_readiness_at_100(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'history.csv'
            rng = random.Random(3)
            lines = ['symbol,movement_pct,source']
            for symbol in SYMBOLS:
                lines += [f'{symbol},{rng.randint(-20000, 20000) / 10000:.4f},seed' for _ in range(rng.randint(100, 140))]
            path.write_text('\n'.join(lines) + '\n')
            python = Analyzer(2.0, path)
            native = dp.NativeAnalyzer(LIBRARY, 2.0, path)
            self.assertEqual(native.source, python.source)
            for _ in range(3000):
                symbol, value = rng.choice(SYMBOLS), movement(rng) / 10000
                self.assertEqual(bits(native.process(symbol, value)), bits(python.process(symbol, value)))

    def test_z_exactly_at_the_threshold_is_unusual(self):
        rng = random.Random(17)
        checked = 0
        for _ in range(400):
            values = [movement(rng) for _ in range(128)]
            probe = Analyzer(float('inf'))
            full_window(probe, 'ITC', values)
            ppm = movement(rng)
            z = probe.process('ITC', ppm / 10000)['z']
            if z is None or z == 0 or ppm == 0:  # a zero movement is STAY whatever z is
                continue
            python = Analyzer(abs(z))
            full_window(python, 'ITC', values)
            native = dp.NativeAnalyzer(LIBRARY, source=python)
            expect = python.process('ITC', ppm / 10000)
            self.assertIn(expect['decision'], ('BUY', 'SELL'))  # >= threshold, not >
            self.assertEqual(bits(native.process('ITC', ppm / 10000)), bits(expect))
            checked += 1
        self.assertGreater(checked, 300)

    def test_standard_deviation_exactly_at_the_floor_is_used(self):
        # No 128 integers have a sample standard deviation of exactly 1 ppm (sum x^2 and sum x
        # would need opposite parity), but 100 can: 55 x (+1) and 45 x (-1) give
        # (100 * 100 - 10^2) / (100 * 99) = 1. Imported history is ready at 100 values.
        values = [1] * 55 + [-1] * 45
        random.Random(2).shuffle(values)
        for ppm in (0, 3, -3, 1, 5000):
            python = Analyzer(2.0)
            python.source = 'Imported: boundary'
            full_window(python, 'LT', values)
            self.assertEqual(python.windows['LT'].statistics()[1], 0.0001)
            native = dp.NativeAnalyzer(LIBRARY, source=python)
            expect = python.process('LT', ppm / 10000)
            self.assertIsNotNone(expect['z'])
            self.assertEqual(bits(native.process('LT', ppm / 10000)), bits(expect))

    def test_native_analyzer_refuses_values_outside_the_protocol(self):
        native = dp.NativeAnalyzer(LIBRARY)
        for value in (100.0001, -100.0001, float('nan'), float('inf'), 0.00001):
            with self.assertRaises(ValueError):
                native.process('TCS', value)

    def test_save_writes_the_python_format(self):
        python, native = Analyzer(), dp.NativeAnalyzer(LIBRARY)
        rng = random.Random(5)
        for _ in range(900):
            symbol, value = rng.choice(SYMBOLS), movement(rng) / 10000
            python.process(symbol, value)
            native.process(symbol, value)
        with tempfile.TemporaryDirectory() as folder:
            python.save(Path(folder) / 'a.csv')
            native.save(Path(folder) / 'b.csv')
            self.assertEqual((Path(folder) / 'a.csv').read_bytes(), (Path(folder) / 'b.csv').read_bytes())


class ScriptedDevice:
    """Trusted in-memory Transport; responses depend only on the requests received."""
    source_kind = 'custom'

    def __init__(self, seed, nonce, boot, clock=None):
        self.rng = random.Random(seed)
        self.nonce, self.boot, self.sequence = nonce, boot, 0
        self.chunks = []
        self.clock = clock

    def open(self, stop): pass
    def configure(self, baud): pass
    def reset_input(self): self.chunks = []
    def close(self): pass

    def write(self, data, timeout, stop):
        request = int.from_bytes(data[8:12], 'little')
        rng = self.rng
        parts = []
        if rng.random() < .05:
            parts.append(rng.randbytes(rng.randint(1, 50)))
        if rng.random() < .05:
            parts.append(frame(self.nonce, request - 1, self.boot, self.sequence, 0, 0))
        if rng.random() < .04:
            parts.append(frame(self.nonce, request, self.boot, self.sequence, 0, 0))
        if rng.random() < .03:
            parts.append(frame(self.nonce, request, self.boot ^ 4, (self.sequence + 1) & 0xFFFFFFFF, 0, 0))
        if rng.random() < .04:
            parts.append(frame(self.nonce, request, self.boot, (self.sequence + 1) & 0xFFFFFFFF, 0, 0, crc_ok=False))
        step = rng.choice((1, 2, 9)) if rng.random() < .05 else 1
        if rng.random() < .97:
            self.sequence = (self.sequence + step) & 0xFFFFFFFF
            parts.append(frame(self.nonce, request, self.boot, self.sequence, movement(rng), rng.randrange(6)))
        data = b''.join(parts)
        if rng.random() < .01:
            data = rng.randbytes(4200) + data
        self.chunks = []
        while data:
            size = rng.choice((5, 34, 60, len(data), 4096))
            self.chunks.append(data[:size])
            data = data[size:]
        return 14

    def read(self, maximum, timeout, stop):
        if self.chunks:
            return self.chunks.pop(0)[:maximum]
        if self.clock is not None:
            self.clock.expire()  # the script is exhausted: the exchange deadline passes now
        return b''


class ScriptClock:
    """time for pi.transport whose monotonic clock moves only when the script runs out.

    With the wall clock, a scheduling pause longer than the 2 ms exchange timeout could
    end an exchange while scripted chunks were still queued, so the two data planes saw
    different inputs. Here the deadline passes exactly when the device has nothing left.
    """
    def __init__(self):
        import time
        self._time, self._now = time, 1000.0

    def monotonic(self):
        return self._now

    def expire(self):
        self._now += 1.0

    def __getattr__(self, name):
        return getattr(self._time, name)


def run_worker(engine, seed, exchanges=150):
    from pi.app import RunConfig
    from pi.transport import SerialWorker
    rng = random.Random(seed * 7919)
    nonce, boot = rng.getrandbits(32), rng.getrandbits(32)
    with tempfile.TemporaryDirectory() as folder:
        args = RunConfig(port='auto', profile='fast', baud=460800, rate=0, warmup_rate=0, threshold=2.0,
                         timeout=.002, boot_wait=0, board_profile=1, protocol='3', history=None, device_seed=0,
                         log='off', quiet=True, target_us=9000, terminal='tape', run_dir=Path(folder),
                         data_plane=engine)
        state, stop = State(0, 2.0), threading.Event()
        worker = SerialWorker(state, args, stop)
        observations = ObservationStore(str(uuid.uuid4()), 1)
        worker.observations = observations
        events = []
        state.event_sink = lambda kind, message, count: events.append((kind, message, count))
        worker.nonce, worker.request_id = nonce, 0
        worker.expected_boot = worker.boot = f'{boot:08X}' if seed % 3 else None
        worker.idle_seconds = float('inf')
        from unittest.mock import patch
        from pi import adapters, transport
        clock = ScriptClock()
        device = ScriptedDevice(seed, nonce, boot, clock)
        rows = []
        try:
            with patch.object(transport, 'time', clock), patch.object(adapters, 'time', clock):
                for _ in range(exchanges):
                    row = worker.exchange(device)
                    rows.append(None if row is None else {k: v for k, v in row.items() if k not in TIMING_KEYS})
        finally:
            worker.close_outputs()
        windows = {s: list(worker.analyzer.windows[s].values) for s in SYMBOLS}
        return dict(rows=rows, events=events, errors=dict(state.errors), gaps=state.sequence_gaps,
                    resets=state.resets, protocol_resets=state.protocol_resets, requests=state.requests,
                    counters=dict(observations._counters), windows=windows,
                    boot=worker.boot, sequence=worker.sequence, data_plane=worker.data_plane)


@needs_native
class WorkerDifferential(unittest.TestCase):
    def test_exchange_side_effects_match_python(self):
        for seed in range(max(20, SEEDS // 10)):
            python, native = run_worker('python', seed), run_worker('native', seed)
            self.assertEqual((python.pop('data_plane'), native.pop('data_plane')), ('python', 'native'))
            for key in python:
                self.assertEqual(bits(native[key]), bits(python[key]), f'seed {seed}: {key}')


class LateDevice:
    """Real-clock Transport: listed exchanges answer only after the exchange deadline.

    A late frame is delivered at the start of the next exchange, ahead of that
    exchange's own frame, so the stale response must be discarded there.
    """
    source_kind = 'custom'

    def __init__(self, nonce, boot, late):
        self.nonce, self.boot, self.late = nonce, boot, late
        self.exchange, self.sequence, self.held, self.chunks = -1, 0, b'', []

    def open(self, stop): pass
    def configure(self, baud): pass
    def reset_input(self): self.chunks = []
    def close(self): pass

    def write(self, data, timeout, stop):
        request = int.from_bytes(data[8:12], 'little')
        self.exchange += 1
        self.sequence = (self.sequence + 1) & 0xFFFFFFFF
        response = frame(self.nonce, request, self.boot, self.sequence, 1000 * self.exchange, self.exchange % 6)
        if self.exchange in self.late:
            self.chunks, self.held = [], self.held + response
        else:
            self.chunks, self.held = [self.held, response], b''
        return 14

    def read(self, maximum, timeout, stop):
        while self.chunks:
            chunk = self.chunks.pop(0)[:maximum]
            if chunk:
                return chunk
        time.sleep(min(timeout, .005))  # Nothing arrives: the real deadline must end the exchange.
        return b''


def run_real_clock_worker(engine, late, exchanges=24, timeout=.25):
    from pi.app import RunConfig
    from pi.transport import SerialWorker
    with tempfile.TemporaryDirectory() as folder:
        args = RunConfig(port='auto', profile='fast', baud=460800, rate=0, warmup_rate=0, threshold=2.0,
                         timeout=timeout, boot_wait=0, board_profile=1, protocol='3', history=None, device_seed=0,
                         log='off', quiet=True, target_us=9000, terminal='tape', run_dir=Path(folder),
                         data_plane=engine)
        state, stop = State(0, 2.0), threading.Event()
        worker = SerialWorker(state, args, stop)
        worker.observations = ObservationStore(str(uuid.uuid4()), 1)
        worker.nonce, worker.request_id = 0x1234ABCD, 0
        worker.expected_boot = worker.boot = f'{0xB007:08X}'
        worker.idle_seconds = float('inf')
        device = LateDevice(0x1234ABCD, 0xB007, late)
        rows, spans = [], []
        try:
            for _ in range(exchanges):
                started = time.monotonic()
                row = worker.exchange(device)
                spans.append(time.monotonic() - started)
                rows.append(None if row is None else {k: v for k, v in row.items() if k not in TIMING_KEYS})
        finally:
            worker.close_outputs()
        return dict(rows=rows, errors=dict(state.errors), gaps=state.sequence_gaps, requests=state.requests,
                    data_plane=worker.data_plane), spans


@needs_native
class RealClockDeadline(unittest.TestCase):
    """The scripted clock above cannot show a deadline defect; this uses the real one."""
    def test_late_responses_time_out_and_are_discarded_alike(self):
        late, timeout = {3, 4, 11, 17}, .25
        results = {}
        for engine in ('python', 'native'):
            result, spans = run_real_clock_worker(engine, late, timeout=timeout)
            self.assertEqual(result.pop('data_plane'), engine)
            self.assertEqual([i for i, row in enumerate(result['rows']) if row is None], sorted(late), engine)
            for index in late:  # Each late exchange lasted at least its deadline, on the real clock.
                self.assertGreaterEqual(spans[index], timeout * .9, (engine, index))
            # The stale frame never becomes the next exchange's row.
            self.assertEqual([row['request_id'] for i, row in enumerate(result['rows']) if row is not None],
                             [i + 1 for i in range(len(result['rows'])) if i not in late], engine)
            results[engine] = result
        self.assertEqual(bits(results['native']), bits(results['python']))


class Selection(unittest.TestCase):
    def test_python_is_always_available_and_native_never_falls_back(self):
        self.assertEqual(dataplane_selection.select('python', '3'), (None, None))
        with self.assertRaises(ConfigurationError):
            dataplane_selection.select('fastest', '3')
        library, reason = dataplane_selection.select('auto', 'legacy2')
        self.assertEqual((library, reason), (None, 'unsupported_protocol'))
        with self.assertRaises(ConfigurationError):
            dataplane_selection.select('native', 'legacy1')

    def test_missing_library_is_reported_not_hidden(self):
        from unittest.mock import patch
        with patch.object(dp, 'LIBRARY', Path('/nonexistent/libpulsebridge_dataplane.so')):
            self.assertEqual(dataplane_selection.select('auto', '3'), (None, 'not_installed'))
            with self.assertRaisesRegex(ConfigurationError, 'not_installed'):
                dataplane_selection.select('native', '3')

    @needs_native
    def test_worker_reports_its_data_plane(self):
        report = run_worker('auto', 1, exchanges=3)
        self.assertEqual(report['data_plane'], 'native')

    def worker(self, data_plane, profile='fast', analyzer=None, adopt_analyzer=False):
        from pi.app import RunConfig
        from pi.transport import SerialWorker
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        args = RunConfig(port='auto', profile=profile, baud=460800, rate=0, warmup_rate=0, threshold=2.0,
                         timeout=.01, boot_wait=0, board_profile=1, protocol='3', history=None, device_seed=0,
                         log='off', quiet=True, target_us=9000, terminal='tape', run_dir=Path(folder.name),
                         data_plane=data_plane, adopt_analyzer=adopt_analyzer)
        worker = SerialWorker(State(0, 2.0), args, threading.Event(), analyzer)
        self.addCleanup(worker.close_outputs)
        return worker

    @needs_native
    def test_caller_analyzers_keep_the_python_data_plane(self):
        from unittest.mock import patch
        supplied = Analyzer()
        worker = self.worker('auto', analyzer=supplied)
        self.assertIs(worker.analyzer, supplied)
        self.assertEqual((worker.data_plane, worker.data_plane_fallback), ('python', 'supplied_analyzer'))
        with self.assertRaisesRegex(ConfigurationError, 'supplied_analyzer'):
            self.worker('native', analyzer=Analyzer())
        adopted = self.worker('auto', analyzer=Analyzer(), adopt_analyzer=True)
        self.assertEqual(adopted.data_plane, 'native')

        class Custom(Analyzer):
            pass
        worker = self.worker('auto', analyzer=Custom(), adopt_analyzer=True)
        self.assertEqual((worker.data_plane, worker.data_plane_fallback), ('python', 'custom_analyzer'))
        with patch.object(Analyzer, 'process', lambda *args: {}):
            worker = self.worker('auto')
        self.assertEqual((worker.data_plane, worker.data_plane_fallback), ('python', 'custom_analyzer'))

    def test_ascii_profile_keeps_the_python_data_plane(self):
        worker = self.worker('auto', profile='compat')
        self.assertEqual((worker.data_plane, worker.data_plane_fallback), ('python', 'ascii_profile'))
        with self.assertRaisesRegex(ConfigurationError, 'ascii_profile'):
            self.worker('native', profile='compat')

    @needs_native
    def test_native_windows_offer_the_ring_window_interface(self):
        python, native = Analyzer(), dp.NativeAnalyzer(LIBRARY)
        rng = random.Random(9)
        for _ in range(140):
            value = movement(rng) / 10000
            python.windows['INFY'].append(value)
            native.windows['INFY'].append(value)
        self.assertEqual(len(native.windows['INFY']), len(python.windows['INFY']))
        self.assertEqual(list(native.windows['INFY']), list(python.windows['INFY']))
        self.assertEqual(bits(native.windows['INFY'].statistics()), bits(python.windows['INFY'].statistics()))
        self.assertEqual(bits(native.process('INFY', .5)), bits(python.process('INFY', .5)))
        self.assertEqual(native.windows['INFY'][0], python.windows['INFY'].values[0] / 10000)
        self.assertEqual(native.windows['INFY'][-1], python.windows['INFY'].values[-1] / 10000)

    @needs_native
    def test_a_released_analyzer_frees_its_native_plane_without_the_garbage_collector(self):
        freed, library = [], DefensivePaths.library_with(destroy=lambda handle: (freed.append(1), LIBRARY.destroy(handle)))
        self.stop_garbage_collection()
        native = dp.NativeAnalyzer(library)
        window = native.windows['TCS']
        window.append(.5)
        native.process('TCS', .25)
        released = weakref.ref(native)
        del native
        self.assertIsNone(released(), 'a reference cycle keeps the analyzer')
        self.assertEqual((freed, len(window), window[-1]), ([], 2, .25))  # a view still in use keeps the plane
        del window
        self.assertEqual(freed, [1])

    @needs_native
    def test_closed_clients_leave_no_analyzer_behind(self):
        from pi import Client, ClientConfig
        self.stop_garbage_collection()
        before = {id(x) for x in gc.get_objects() if type(x) is dp.NativeAnalyzer}
        for _ in range(3):
            client = Client(ClientConfig(backend='simulator', boot_wait=0, profile='fast')).open()
            client.read_sample(10)
            during = [x for x in gc.get_objects() if type(x) is dp.NativeAnalyzer and id(x) not in before]
            self.assertEqual(len(during), 1)
            del during
            client.close()
            del client
        self.assertEqual([x for x in gc.get_objects() if type(x) is dp.NativeAnalyzer and id(x) not in before], [])

    def stop_garbage_collection(self):
        gc.collect()
        if gc.isenabled():
            gc.disable()
            self.addCleanup(gc.enable)


@needs_native
class DefensivePaths(unittest.TestCase):
    """Every way the native data plane can refuse, reported as a reason or a ValueError, never a crash."""

    @staticmethod
    def library_with(**calls):
        from types import SimpleNamespace
        return SimpleNamespace(**dict(vars(LIBRARY), **calls))

    def test_unavailable_libraries_are_reported_with_a_reason(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            junk = Path(directory, 'junk.so')
            junk.write_bytes(b'not a shared library')
            self.assertEqual(dp.installed(junk), (None, 'load_failed'))
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import capture_native_fixture as fixture
        try:
            capture = fixture.library_path()  # loads, but is a different library
        except unittest.SkipTest:
            capture = None
        if capture is not None:
            self.assertEqual(dp.installed(capture), (None, 'incompatible'))
        with patch.object(dp, 'ABI_VERSION', dp.ABI_VERSION + 1), tempfile.TemporaryDirectory() as directory:
            copy = Path(directory, 'copy.so')
            copy.write_bytes(Path(dp.LIBRARY).read_bytes())  # a new path, so it is loaded afresh
            self.assertEqual(dp.installed(copy), (None, 'incompatible'))
        with patch.object(dp.sys, 'platform', 'win32'):
            self.assertEqual(dp.installed(), (None, 'unsupported_platform'))

    def test_data_planes_reports_the_selection(self):
        report = dataplane_selection.data_planes()
        self.assertEqual(report, dict(python=True, native=True, auto='native', native_unavailable=None,
                                      native_interface=dp.ABI_VERSION))
        from unittest.mock import patch
        with patch.object(dp, 'LIBRARY', Path('/nonexistent/libpulsebridge_dataplane.so')):
            report = dataplane_selection.data_planes()
        self.assertEqual((report['native'], report['auto'], report['native_unavailable']),
                         (False, 'python', 'not_installed'))
        with self.assertRaises(ConfigurationError):
            dataplane_selection.check('fastest')
        with self.assertRaises(ConfigurationError):
            dataplane_selection.check(None)

    def test_native_refusals_are_value_errors(self):
        with self.assertRaises(OSError):
            dp.NativeAnalyzer(self.library_with(create=lambda config, out: 7))
        history = Analyzer()
        history.windows['TCS'].values.append(2_000_000)  # outside the protocol range
        with self.assertRaisesRegex(ValueError, 'history value'):
            dp.NativeAnalyzer(LIBRARY, source=history)
        native = dp.NativeAnalyzer(LIBRARY)
        with self.assertRaisesRegex(ValueError, 'protocol range'):
            native.windows['TCS'].append(101.0)
        self.assertEqual(len(native.windows['TCS']), 0)
        native._plane.library = self.library_with(analyze=lambda *arguments: 1)
        with self.assertRaisesRegex(ValueError, 'invalid native analysis'):
            native.process('TCS', 0.5)
        path = dp.NativeBinaryPath(dp.NativeAnalyzer(LIBRARY))
        path._feed = lambda *arguments: 1
        with self.assertRaisesRegex(ValueError, 'invalid native feed'):
            path.feed(b'PB', 1, 1, None, None, None)

    def test_boot_ids_must_be_canonical(self):
        path = dp.NativeBinaryPath(dp.NativeAnalyzer(LIBRARY))
        self.assertEqual(path.boot_value('0000ABCD'), 0xABCD)
        for text in ('0000abcd', 'ABCD', '0x00ABCD', 'GGGGGGGG', ' 000ABCD', 12345678, None):
            self.assertIsNone(path.boot_value(text), text)
        with self.assertRaisesRegex(ValueError, 'canonical'):
            path.feed(b'', 1, 1, None, '0000abcd', None)
        # A non-canonical expected boot never matches any frame (mode NEVER), as in Python.
        path.feed(b'', 1, 1, 'zzzzzzzz', None, None)
        self.assertEqual((path.identity.expected_mode, path.identity.expected_boot), (2, 0))
        for value in range(200):  # the cache of parsed ids stays bounded
            self.assertEqual(path.boot_value(f'{value:08X}'), value)
            self.assertLessEqual(len(path._boots), 65)


if __name__ == '__main__':
    unittest.main()
