"""The native runtime (V8.5 A1): C ABI, lifecycle, conformance with the Python reference, and the program.

Needs Linux and a C++20 compiler; PB_TEST_REQUIRE_NATIVE=1 turns a skip into a failure.
PB_TEST_RUNTIME_DIRECTORY names a prebuilt library and program (sanitizer and planted-defect
runs). PB_TEST_RUNTIME_SEEDS sets the seeds of the differential test (default 20).
"""
from concurrent.futures import ThreadPoolExecutor
import ctypes
import errno
import importlib.util
import json
import math
import os
from pathlib import Path
import random
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pi import CaptureConfig  # noqa: E402
from pi._capture_native import _ERRORS  # noqa: E402
from pi.capture_format import CaptureReader, _canonical_body, make_header  # noqa: E402
from pi.engine import Analyzer  # noqa: E402
from pi.protocol import REQUEST, RESPONSE, SYMBOLS  # noqa: E402
from pi.simulator import ProtocolSimulator  # noqa: E402
from pi.version import __version__  # noqa: E402
from tests import runtime_native_fixture as fixture  # noqa: E402
from tests.runtime_native_fixture import CREATED, SECOND, TERMINAL, Session, default_config  # noqa: E402

SESSION = '12345678-1234-4678-8234-567812345678'
CAPTURE = '87654321-4321-4765-8321-876543218765'
SEEDS = int(os.environ.get('PB_TEST_RUNTIME_SEEDS', '20'))
UNLIMITED = {'interval_ns': 3600 * SECOND, 'kind': 1}  # Periodic: one request, then an hour's wait.
PREBUILT = bool(os.environ.get('PB_TEST_RUNTIME_DIRECTORY'))


def load_tool(name):
    # Loaded by path so tools/ never goes on sys.path (V85-D14).
    spec = importlib.util.spec_from_file_location(name, ROOT / f'tools/{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def bits(value):
    return None if value is None else struct.pack('<d', value)


def reference(seed, nonce, count, *, threshold=2.0, dropped=()):
    """The samples the Python simulator and analyzer produce for the same requests."""
    device = ProtocolSimulator(threading.Event())
    device.active = device.binary = True
    device.nonce, device.rng = nonce, seed or 42
    analyzer, out = Analyzer(threshold), []
    try:
        for request in range(1, count + 1):
            reply = device.reply(nonce, request)
            if request in dropped:
                continue
            _, _, _, got_nonce, got_request, boot, sequence, _, ppm, symbol, _, _ = RESPONSE.unpack(reply[:-2])
            out.append(dict(nonce=got_nonce, request_id=got_request, boot_id=boot, sequence=sequence, movement_ppm=ppm,
                            symbol=symbol, **analyzer.process(SYMBOLS[symbol], ppm / 10000)))
    finally:
        device.close()
    return out


def observed(sample, name):
    def optional(value, flag):
        return value if sample.flags & flag else None
    return dict(nonce=sample.nonce, request_id=sample.request_id, boot_id=sample.boot_id, sequence=sample.sequence,
                movement_ppm=sample.movement_ppm, symbol=sample.symbol, history_n=sample.history_n,
                mean_pct=optional(sample.mean_pct, 1), std_pct=optional(sample.std_pct, 2), z=optional(sample.z, 4),
                stats_valid=bool(sample.flags & 8), decision=name(8, sample.decision).decode())


def exact(row):
    return {k: bits(v) if k in ('mean_pct', 'std_pct', 'z') else v for k, v in row.items()}


class RuntimeCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = fixture.runtime_library()
        cls.program = str(fixture.runtime_paths()[1])

    def skip_if_sanitized(self):
        symbols = subprocess.run(['nm', '-D', fixture.runtime_paths()[0]], capture_output=True, text=True, check=True)
        if re.search(r'__[at]san_', symbols.stdout):
            self.skipTest('a sanitizer build has further symbols and dependencies')

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def name(self, kind, code):
        text = self.lib.pb_rt_name(kind, code)
        return text and text.decode()

    def run_session(self, config):
        with Session(config) as session:
            started = session.start()
            end, rows = session.read_all() if started == 0 else (None, [])
            self.assertEqual(session.wait(), 0)
            if started == 0:
                self.assertEqual(end, errno.ENODATA)
            return started, rows, session.status(), session.metrics()


class ABITests(RuntimeCase):
    def test_versions_capabilities_and_defaults(self):
        self.assertEqual(self.lib.pb_rt_abi_version(), 1)
        self.assertEqual(self.lib.pb_rt_capabilities(), 0b1111011)  # Everything but replay.
        if not PREBUILT:
            self.assertEqual(self.lib.pb_rt_software_version().decode(), __version__)
        config, capture = default_config(), CaptureConfig()
        self.assertEqual((config.abi_version, config.transport, config.threshold, config.ready_n), (1, 1, 2.0, 128))
        for field in ('max_pending_records', 'max_pending_bytes', 'max_record_bytes', 'max_file_bytes', 'flush_records'):
            self.assertEqual(getattr(config.capture, field), getattr(capture, field), field)
        self.assertEqual(config.capture.flush_interval_ns, round(capture.flush_interval_s * 1e9))
        self.assertEqual(config.capture.max_duration_ns, round(capture.max_duration_s * 1e9))
        self.assertEqual(bool(config.capture.fsync), capture.fsync)

    @unittest.skipIf(PREBUILT, 'the consumer is built and run by tools/runtime_checks.py')
    def test_a_c_program_uses_the_runtime(self):
        for standard in ('c11', 'c17'):
            with self.subTest(standard=standard):
                program = fixture.build_consumer(self.directory / standard, fixture.runtime_paths()[0], standard=standard)
                work = self.directory / f'work-{standard}'
                work.mkdir()
                done = subprocess.run([program, work], capture_output=True, text=True, timeout=120, env={})
                self.assertEqual((done.returncode, done.stderr), (0, ''))
                self.assertIn('all checks passed', done.stdout)
        # The structs of the test binding are the structs of the C header.
        layout = dict(line.rsplit(' ', 1) for line in subprocess.run(
            [program, '--layout'], capture_output=True, text=True, check=True).stdout.splitlines())
        self.assertGreater(len(layout), 30)
        for name, kind in fixture.STRUCTS.items():
            self.assertEqual(int(layout[name]), ctypes.sizeof(kind), name)
        for key, value in layout.items():
            if '.' in key:
                name, member = key.split('.')
                self.assertEqual(int(value), getattr(fixture.STRUCTS[name], member).offset, key)

    def test_the_library_exports_its_abi_and_nothing_else(self):
        self.skip_if_sanitized()
        header = (ROOT / 'native/pb_runtime.h').read_text()
        declared = set(re.findall(r'^[a-z].*?\b(pb_rt_\w+)\(', header, re.M))
        symbols = subprocess.run(['nm', '-D', '--defined-only', fixture.runtime_paths()[0]], capture_output=True,
                                 text=True, check=True).stdout
        exported = {line.split()[-1].split('@')[0] for line in symbols.splitlines()}
        self.assertEqual(len(declared), 20)
        self.assertEqual(exported, declared)

    def test_library_and_program_depend_on_the_c_library_only(self):
        self.skip_if_sanitized()
        for path in fixture.runtime_paths():
            needed = re.findall(r'NEEDED.*\[(.*?)\]', subprocess.run(
                ['readelf', '-d', path], capture_output=True, text=True, check=True).stdout)
            self.assertTrue(needed)
            for name in needed:
                self.assertRegex(name, r'^(libc|libm|libpthread|ld-linux[-\w]*)\.so')
            self.assertNotIn(b'Py_Initialize', path.read_bytes())

    def test_invalid_configurations_are_rejected_without_a_runtime(self):
        nan, big = math.nan, 1 << 63
        path = str(self.directory / 'never').encode()
        cases = [
            (errno.ENOTSUP, dict(abi_version=0)), (errno.ENOTSUP, dict(abi_version=2)),
            (errno.EINVAL, dict(transport=2)), (errno.ENOTSUP, dict(required_capabilities=0b100)),
            (errno.ENOTSUP, dict(required_capabilities=1 << 40)),
            *((errno.EINVAL, fields) for fields in (
                dict(transport=0), dict(transport=3), dict(response_timeout_ns=0), dict(response_timeout_ns=big),
                dict(threshold=0.0), dict(threshold=-1.0), dict(threshold=nan), dict(threshold=math.inf),
                dict(ready_n=1), dict(ready_n=129), dict(sample_capacity=0), dict(sample_capacity=65537),
                dict(reserved=1), dict(generation=0), dict(session_id=SESSION.upper().replace('1', 'A').encode()),
                dict(session_id=b'x' * 36),
                dict(workload=dict(kind=4)), dict(workload=dict(reserved=1)), dict(workload=dict(kind=1)),
                dict(workload=dict(kind=1, interval_ns=big)), dict(workload=dict(kind=2)),
                dict(workload=dict(kind=2, period_ns=10, burst_events=3, interval_ns=6)),
                dict(workload=dict(kind=2, period_ns=10, burst_events=1 << 40, interval_ns=0)),
                dict(workload=dict(kind=3)), dict(workload=dict(kind=3, schedule_length=1)),
                dict(workload=dict(kind=3, schedule_ns=(ctypes.c_uint64 * 2)(5, 4), schedule_length=2)),
                dict(synthetic=dict(read_chunk=4097)), dict(synthetic=dict(reply_delay_ns=big)),
                dict(synthetic=dict(fail_open=4096)), dict(synthetic=dict(fail_handshake=1 << 31)))),
            *((errno.EINVAL, dict(capture=dict(path=path, **fields))) for fields in (
                dict(capture_id=b'0' * 36), dict(fsync=2), dict(stage_timing=2), dict(reserved=1),
                dict(max_pending_records=0), dict(max_pending_records=65537), dict(max_pending_bytes=0),
                dict(max_record_bytes=255), dict(max_file_bytes=1), dict(max_duration_ns=0), dict(flush_records=0),
                dict(flush_interval_ns=0), dict(wake_policy=4), dict(wake_max_batch=0), dict(wake_budget_ns=0),
                dict(wake_budget_ns=60 * SECOND)))]
        for expected, fields in cases:
            with self.subTest(**{k: str(v) for k, v in fields.items()}):
                session = Session(default_config(**fields))
                self.assertEqual(session.created, expected)
                self.assertFalse(session.handle)
        capture = default_config().capture
        self.assertEqual((capture.wake_policy, capture.wake_max_batch, capture.wake_budget_ns), (1, 16, 2_000_000))
        config = default_config()
        config.capture.path = path  # Without a length.
        self.assertEqual(Session(config).created, errno.EINVAL)
        config = default_config(capture=dict(path=path))
        config.capture.path_length = 4096
        self.assertEqual(Session(config).created, errno.EINVAL)
        embedded = ctypes.create_string_buffer(b'a\0b')
        config.capture.path, config.capture.path_length = ctypes.cast(embedded, ctypes.c_char_p), 3
        self.assertEqual(Session(config).created, errno.EINVAL)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_every_code_has_one_name(self):
        expected = {
            1: ('created', 'running', 'stopping', 'finalizing', 'terminal'),
            2: ('none', 'complete', 'cancelled', 'failed', 'incomplete'),
            4: ('none', 'recording', 'stopping', 'complete', 'cancelled', 'failed', 'incomplete'),
            5: tuple(text or 'none' for text in _ERRORS), 7: tuple(SYMBOLS), 8: ('WARMUP', 'STAY', 'BUY', 'SELL')}
        for kind, names in expected.items():
            self.assertEqual(tuple(self.name(kind, code) for code in range(len(names))), names)
            self.assertIsNone(self.name(kind, len(names)))
        header = (ROOT / 'native/pb_runtime.h').read_text()
        for kind, prefix in ((3, 'PB_RT_REASON_'), (6, 'PB_RT_EVENT_')):
            codes = {name.lower(): int(value) for name, value in re.findall(prefix + r'(\w+) = (\d+)', header)}
            self.assertGreater(len(codes), 10)
            for name, code in codes.items():
                self.assertEqual(self.name(kind, code), name)
            self.assertIsNone(self.name(kind, max(codes.values()) + 1))


class LifecycleTests(RuntimeCase):
    def test_events_show_the_transitions_in_order(self):
        with Session(default_config(max_events=3, capture=dict(path=str(self.directory / 'c').encode()))) as session:
            self.assertEqual(session.event_names(), ['created'])
            self.assertEqual(session.start(), 0)
            self.assertEqual(session.wait(), 0)
            self.assertEqual(session.event_names(), ['created', 'link_open', 'link_ready', 'capture_started', 'running',
                                                     'stopping', 'link_closed', 'finalizing', 'terminal'])
            events = session.events()
            self.assertEqual([event.sequence for event in events], list(range(1, 10)))
            self.assertEqual(sorted(event.time_ns for event in events), [event.time_ns for event in events])
            self.assertEqual([event.sequence for event in session.events(after=7)], [8, 9])
            self.assertEqual([event.sequence for event in session.events(after=2, capacity=2)], [3, 4])

    def test_stop_drains_and_cancel_discards(self):
        for cancel in (False, True):
            with self.subTest(cancel=cancel), Session(default_config(workload=UNLIMITED)) as session:
                self.assertEqual(session.start(), 0)
                while session.status().samples == 0:
                    time.sleep(.001)
                self.assertEqual(session.stop(cancel), 0)
                self.assertEqual(session.wait(), 0)
                status = session.status()
                self.assertEqual(self.name(2, status.outcome), 'cancelled' if cancel else 'complete')
                self.assertEqual(self.name(3, status.reason), 'cancel' if cancel else 'stop')
                self.assertEqual((status.queued, status.discarded), (0, 1) if cancel else (1, 0))
                self.assertEqual(len(session.read_all()[1]), 0 if cancel else 1)

    def test_a_wait_that_times_out_changes_nothing(self):
        with Session(default_config(workload=UNLIMITED)) as session:
            self.assertEqual(session.wait(0), errno.EPERM)
            self.assertEqual(session.read()[0], errno.EPERM)
            self.assertEqual(session.status().state, CREATED)
            self.assertEqual(session.start(), 0)
            begin = time.monotonic()
            self.assertEqual(session.wait(20_000_000), errno.ETIMEDOUT)
            self.assertGreaterEqual(time.monotonic() - begin, .02)
            self.assertEqual(session.read()[0], 0)
            self.assertEqual(session.read(timeout_ns=1_000_000)[0], errno.ETIMEDOUT)
            self.assertEqual(session.status().state, 1)

    def test_limits_end_the_session_with_their_reason(self):
        schedule = (ctypes.c_uint64 * 3)(0, 0, 1000)
        for expected, samples, fields in (
                ('event_limit', 5, dict(max_events=5)),
                ('duration_limit', None, dict(max_duration_ns=20_000_000)),
                ('duration_limit', 1, dict(max_duration_ns=5_000_000, workload=UNLIMITED)),
                ('duration_limit', 0, dict(max_duration_ns=60_000_000, synthetic=dict(reply_delay_ns=50_000_000,
                                                                                    drop_every=1))),
                ('workload_end', 3, dict(workload=dict(kind=3, schedule_ns=schedule, schedule_length=3))),
                ('event_limit', 2, dict(max_events=2, workload=dict(kind=3, schedule_ns=schedule, schedule_length=3)))):
            with self.subTest(expected=expected, samples=samples):
                started, _, status, metrics = self.run_session(default_config(**fields))
                self.assertEqual((started, self.name(3, status.reason)), (0, expected))
                self.assertEqual(self.name(2, status.outcome), 'complete')
                if samples is not None:
                    self.assertEqual(status.samples, samples)
                if fields.get('max_duration_ns'):
                    self.assertGreaterEqual(metrics.running_ns, fields['max_duration_ns'])

    def test_a_full_queue_drops_the_newest_sample_and_counts_it(self):
        with Session(default_config(max_events=100, sample_capacity=7)) as session:
            self.assertEqual(session.start(), 0)
            self.assertEqual(session.wait(), 0)
            status = session.status()
            self.assertEqual((status.samples, status.queued, status.dropped), (100, 7, 93))
            _, rows = session.read_all()
            self.assertEqual([row.index for row in rows], list(range(1, 8)))
            self.assertEqual(session.event_names().count('first_drop'), 1)

    def test_a_batch_read_waits_for_the_wanted_samples(self):
        schedule = (ctypes.c_uint64 * 11)(*[0] * 10, 3600 * SECOND)  # Ten at once, then nothing.
        with Session(default_config(sample_capacity=16, workload=dict(kind=3, schedule_ns=schedule,
                                                                      schedule_length=11))) as session:
            self.assertEqual(session.start(), 0)
            rc, rows = session.read(capacity=8, wanted=6)
            self.assertEqual(rc, 0)
            self.assertTrue(6 <= len(rows) <= 8, len(rows))
            begin = time.monotonic()
            rc, rest = session.read(capacity=16, wanted=16, timeout_ns=30_000_000)
            self.assertGreaterEqual(time.monotonic() - begin, .03)
            self.assertEqual((rc, [row.index for row in [*rows, *rest]]), (0, list(range(1, 11))))
            self.assertEqual(session.read(wanted=2, timeout_ns=1_000_000), (errno.ETIMEDOUT, []))
            for capacity, wanted in ((4, 5), (4, 0), (32, 17)):
                self.assertEqual(session.read(capacity=capacity, wanted=wanted, timeout_ns=0)[0], errno.EINVAL)
            self.assertEqual(session.stop(), 0)
            self.assertEqual(session.read(capacity=16, wanted=16), (errno.ENODATA, []))

    def test_identities_are_random_unless_given(self):
        given = dict(session_id=SESSION.encode(), nonce=7)
        with Session(default_config(**given)) as session:
            self.assertEqual(session.status().session_id.decode(), SESSION)
        found = set()
        for _ in range(20):
            with Session(default_config()) as session:
                found.add(session.status().session_id.decode())
        self.assertEqual(len(found), 20)
        for text in found:
            self.assertRegex(text, r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$')

    @unittest.skipIf(PREBUILT, 'tools/runtime_checks.py runs this program in the sanitizer builds')
    def test_faults_ownership_and_concurrency(self):
        program = fixture.build_runtime_check(self.directory / 'check')
        work = self.directory / 'work'
        work.mkdir()
        done = subprocess.run([program, work, '60'], capture_output=True, text=True, timeout=300)
        self.assertEqual((done.returncode, done.stderr), (0, ''), done.stdout)
        self.assertEqual(done.stdout.count('\nok '), 20, done.stdout)

    @unittest.skipIf(PREBUILT, 'tools/runtime_checks.py runs this program in the sanitizer builds')
    def test_runtime_threads_do_not_allocate_while_capturing(self):
        # A3 (A1-04): every allocation is counted by thread and session phase; the acquisition
        # and capture threads make none between start and stop, with or without a capture.
        program = fixture.build_runtime_check(self.directory / 'allocation_check', name='allocation_check')
        work = self.directory / 'allocation-work'
        work.mkdir()
        done = subprocess.run([program, work], capture_output=True, text=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr[-4000:])
        self.assertIn('no steady-state allocation by the runtime', done.stdout)
        self.assertIn('"scenario":"positive_control","acquire":3,"writer":1', done.stdout)


class ConformanceTests(RuntimeCase):
    """The same requests give the same samples, decisions and capture as the Python reference."""

    def compare(self, seed, count, *, dropped=(), threshold=2.0, **synthetic):
        config = default_config(max_events=count, sample_capacity=count, nonce=0x1234 + seed, threshold=threshold,
                                response_timeout_ns=5_000_000 if dropped else SECOND,
                                synthetic=dict(seed=seed, **synthetic))
        started, rows, status, metrics = self.run_session(config)
        self.assertEqual((started, status.dropped), (0, 0))
        expected = reference(seed, config.nonce, count, threshold=threshold, dropped=dropped)
        self.assertEqual(len(rows), len(expected))
        for sample, row in zip(rows, expected):
            self.assertEqual(exact(observed(sample, self.lib.pb_rt_name)), exact(row))
        self.assertEqual([row.index for row in rows], list(range(1, len(rows) + 1)))
        return rows, metrics

    def test_samples_and_decisions_match_python_bit_for_bit(self):
        rng, decisions = random.Random(5), set()
        for seed in (0, 1, 42, 0xFFFFFFFF, *(rng.getrandbits(32) for _ in range(SEEDS))):
            with self.subTest(seed=seed):
                rows, _ = self.compare(seed, 1200, threshold=rng.choice((.5, 2.0, 3.0)), read_chunk=rng.choice((0, 1, 5, 33)))
                decisions |= {self.name(8, row.decision) for row in rows}
        self.assertEqual(decisions, {'WARMUP', 'STAY', 'BUY', 'SELL'})

    def test_faults_are_counted_and_do_not_change_the_samples(self):
        _, metrics = self.compare(9, 300, stale_every=3, duplicate_every=4)
        self.assertEqual((metrics.stale_replies + metrics.duplicate_replies + metrics.out_of_order_replies > 0,
                          metrics.timeouts, metrics.responses), (True, 0, 300))
        rows, metrics = self.compare(9, 300, dropped=range(50, 301, 50), drop_every=50)
        self.assertEqual((metrics.timeouts, metrics.sequence_gaps, metrics.crc_errors), (6, 5, 0))
        self.assertEqual([row.request_id for row in rows if row.sequence_gap], [51, 101, 151, 201, 251])
        _, metrics = self.compare(9, 300, dropped=range(50, 301, 50), corrupt_every=50)
        self.assertEqual((metrics.timeouts, metrics.sequence_gaps, metrics.crc_errors), (6, 5, 6))
        self.assertEqual((metrics.requests, metrics.responses, metrics.bytes_tx), (300, 294, 300 * (REQUEST.size + 2)))

    def test_the_native_capture_is_a_python_capture(self):
        path = self.directory / 'native.jsonl'
        config = default_config(max_events=600, sample_capacity=600, session_id=SESSION.encode(), nonce=99, generation=3,
                                capture=dict(path=str(path).encode(), capture_id=CAPTURE.encode()))
        started, rows, status, _ = self.run_session(config)
        self.assertEqual((started, self.name(4, status.capture_state), status.capture_written), (0, 'complete', 601))
        first = path.read_bytes().split(b'\n', 1)[0]
        header = _canonical_body(make_header(CAPTURE, SESSION, 3, CaptureConfig()))
        if PREBUILT:  # Built with another version text.
            header = header.replace(__version__.encode(), self.lib.pb_rt_software_version())
        self.assertIn(b'{"data":' + header + b',"sha256":"', first)
        reader = CaptureReader(path)
        self.assertTrue(reader.verify().complete)
        records = list(reader.records())
        samples = [record.payload for record in records if record.kind == 'sample']
        self.assertEqual(len(samples), 600)
        for payload, row in zip(samples, rows):
            self.assertEqual(dict(payload), dict(
                index=row.index, request_id=row.request_id, sequence=row.sequence, boot_id=f'{row.boot_id:08X}',
                symbol=SYMBOLS[row.symbol], movement_micro_pct=row.movement_ppm * 100, source='SYNTHETIC',
                source_kind='software_fixture', latency_ns=row.classified_ns - row.request_started_ns,
                request_started_ns=row.request_started_ns, received_ns=row.received_ns,
                classified_ns=row.classified_ns, nonce=99))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_live_captures_are_python_captures(self):
        # Two captures of one session: each holds exactly the samples between its start and its stop.
        workload = dict(kind=1, interval_ns=200_000)
        config = default_config(sample_capacity=65536, workload=workload, session_id=SESSION.encode())
        found, seen = [], {}
        with Session(config) as session:
            self.assertEqual(session.start(), 0)
            self.assertEqual(session.capture_status().offered, 0)
            for call in (session.capture_stop, session.capture_wait):
                self.assertEqual(call(), errno.EPERM)
            for number in range(2):
                path = self.directory / f'live-{number}.jsonl'
                before = session.status().samples
                self.assertEqual(session.capture_start(path, capture_id=CAPTURE.encode() if number else None), 0)
                started = session.status()
                self.assertEqual(self.name(4, started.capture_state), 'recording')
                self.assertEqual(session.capture_start(self.directory / 'busy.jsonl'), errno.EBUSY)
                while session.status().samples < started.samples + 200:
                    time.sleep(.001)
                stopping = session.status().samples
                self.assertEqual(session.capture_stop(), 0)
                stopped = session.status().samples
                self.assertEqual(session.capture_wait(), 0)
                status = session.capture_status()
                self.assertEqual((status.writer_alive, status.primary_error), (0, 0))
                self.assertEqual(self.name(4, session.status().capture_state), 'complete')
                found.append((path, before, started.samples, stopping, stopped, status.written, started.capture_id))
                self.assertEqual(session.status().state, 1)
            self.assertEqual(session.capture_start(path), errno.EEXIST)
            self.assertEqual(session.capture_start(self.directory / 'no' / 'where'), errno.ENOENT)
            self.assertFalse((self.directory / 'busy.jsonl').exists())
            self.assertEqual(session.stop(), 0)
            self.assertEqual(session.capture_start(self.directory / 'late.jsonl'), errno.EPERM)
            seen = {row.index: row for row in session.read_all()[1]}
            self.assertEqual(session.wait(), 0)
            self.assertEqual(self.name(2, session.status().outcome), 'complete')
            self.assertEqual(session.event_names().count('capture_started'), 2)
            self.assertEqual(session.event_names().count('capture_ended'), 2)
        for path, before, started, stopping, stopped, written, capture_id in found:
            reader = CaptureReader(path)
            self.assertTrue(reader.verify().complete)
            records = list(reader.records())
            samples = [record.payload for record in records if record.kind == 'sample']
            indices = [payload['index'] for payload in samples]
            self.assertEqual(len(records), written)
            self.assertEqual(indices, list(range(indices[0], indices[-1] + 1)))
            self.assertTrue(before < indices[0] <= started + 1 and stopping <= indices[-1] <= stopped, (indices[0], indices[-1]))
            for payload in samples:
                self.assertEqual(payload['classified_ns'], seen[payload['index']].classified_ns)
        self.assertEqual(found[1][-1].decode(), CAPTURE)
        self.assertNotEqual(found[0][-1].decode(), CAPTURE)

    def test_a_dangling_link_is_not_followed(self):
        target, link = self.directory / 'target', self.directory / 'link'
        link.symlink_to(target)
        started, _, status, _ = self.run_session(default_config(capture=dict(path=str(link).encode())))
        self.assertEqual((started, status.os_error), (errno.EIO, errno.EEXIST))
        self.assertTrue(link.is_symlink() and not target.exists())

    def test_named_workloads_are_those_of_the_workload_study(self):
        study = load_tool('workload_study')
        for name in ('burst', 'overload', 'low-rate'):
            with self.subTest(workload=name):
                expected = study.arrivals(name, 0)
                kind = dict(burst=dict(kind=2, interval_ns=50_000, period_ns=250_000_000, burst_events=250),
                            overload=dict(kind=2, interval_ns=0, period_ns=SECOND, burst_events=2000))
                kind['low-rate'] = dict(kind=1, interval_ns=50_000_000)
                count = min(len(expected), 600 if name != 'low-rate' else 6)
                _, rows, _, metrics = self.run_session(default_config(max_events=count, sample_capacity=count,
                                                                      workload=kind[name]))
                self.assertEqual([row.due_ns - rows[0].due_ns for row in rows], expected[:count])
                self.assertTrue(all(row.request_started_ns >= row.due_ns for row in rows))
                self.assertEqual(metrics.lateness.count, count)
                self.assertEqual(metrics.lateness.sum_ns, sum(row.request_started_ns - row.due_ns for row in rows))

    def test_histograms_agree_with_the_samples(self):
        _, rows, _, metrics = self.run_session(default_config(max_events=2000, sample_capacity=2000))
        for histogram, durations in ((metrics.exchange, [r.classified_ns - r.request_started_ns for r in rows]),
                                     (metrics.host, [r.classified_ns - r.received_ns for r in rows])):
            buckets = [0] * 65
            for duration in durations:
                buckets[duration.bit_length()] += 1
            self.assertEqual((histogram.count, histogram.sum_ns, histogram.max_ns, list(histogram.buckets)),
                             (2000, sum(durations), max(durations), buckets))


class ObservationTests(RuntimeCase):
    """pb_rt_observe (V8.5 A5): T0 to T5, epochs, queue pressure and the capture's counters."""

    def test_stages_are_the_samples_own_times(self):
        with Session(default_config(max_events=2000, sample_capacity=2000)) as session:
            before = session.observe()
            self.assertEqual((before.version, before.epoch, before.samples, before.queue_capacity), (1, 0, 0, 2000))
            self.assertEqual(session.start(), 0)
            self.assertEqual(session.wait(), 0)
            seen, (_, rows) = session.observe(), session.read_all()
        self.assertEqual((seen.epoch, seen.epoch_requests, seen.epoch_samples, seen.samples, seen.frames), (1, 2000, 2000, 2000, 2000))
        self.assertEqual((seen.queued, seen.queue_high_water, seen.clock_anomalies), (2000, 2000, 0))
        self.assertGreaterEqual(seen.oldest_queued_ns, seen.snapshot_ns - rows[0].received_ns - 1)
        validate, process, accept = (getattr(seen, n) for n in ('validate', 'process', 'accept'))
        self.assertEqual((validate.durations.count, process.durations.count, accept.durations.count), (2000, 2000, 0))
        # T0 to T1 and T1 to T2 together are exactly T0 to T2 of the samples.
        self.assertEqual(validate.durations.sum_ns + process.durations.sum_ns,
                         sum(r.classified_ns - r.received_ns for r in rows))
        for stage in (validate, process):
            self.assertEqual(sum(stage.durations.buckets), 2000)
            self.assertGreater(stage.durations.sum_ns, 0)  # Two clock readings, not one used twice.
            self.assertLessEqual(stage.min_ns, stage.durations.sum_ns // 2000)
            self.assertLessEqual(stage.durations.sum_ns // 2000, stage.durations.max_ns)

    def test_the_capture_is_accounted_to_durability(self):
        path = str(self.directory / 'c').encode()
        with Session(default_config(max_events=500, sample_capacity=500, capture=dict(path=path, fsync=1))) as session:
            self.assertEqual(session.start(), 0)
            while session.wait(0):
                p = session.observe().capture
                self.assertEqual(p.offered, p.admitted + p.rejected)
                self.assertEqual(p.admitted, p.written + p.failed + p.discarded + p.pending)
                self.assertTrue(p.durable <= p.flushed <= p.written)
            seen = session.observe()
        p = seen.capture
        self.assertEqual((p.version, p.offered, p.written, p.flushed, p.durable, p.pending), (1, 501, 501, 501, 501, 0))
        self.assertEqual((seen.accept.durations.count, p.flags, p.clock_anomalies), (500, 1 | 4, 0))
        self.assertEqual(seen.stages.write.count, 501)

    def test_every_loss_is_in_one_counter(self):
        faults = dict(corrupt_every=10, drop_every=15, stale_every=21)
        with Session(default_config(max_events=300, response_timeout_ns=20_000_000, synthetic=faults)) as session:
            self.assertEqual(session.start(), 0)
            self.assertEqual(session.wait(), 0)
            seen, metrics = session.observe(), session.metrics()
            self.assertEqual(session.status().outcome, 1, session.event_names())
        self.assertEqual(metrics.requests, metrics.responses + metrics.timeouts + metrics.abandoned)
        self.assertEqual(seen.samples, metrics.responses)
        self.assertEqual(seen.frames, metrics.responses + metrics.stale_replies + metrics.duplicate_replies)
        self.assertGreater(metrics.crc_errors, 0)
        self.assertGreater(metrics.stale_replies, 0)
        self.assertEqual(seen.validate.durations.count, metrics.responses)  # An invalid frame has no T1.

    def test_the_interface_checks_its_arguments(self):
        with Session(default_config()) as session:
            out = fixture.Observation()
            size = ctypes.sizeof(out)
            self.assertEqual(self.lib.pb_rt_observe(session.handle, out, size - 8), errno.EINVAL)
            self.assertEqual(self.lib.pb_rt_observe(session.handle, None, size), errno.EINVAL)
            self.assertEqual(self.lib.pb_rt_observe(None, out, size), errno.EINVAL)

    def test_the_summary_reports_the_observation(self):
        done = subprocess.run([self.program, '--events', '300', '--capture', str(self.directory / 'c'), '--fsync'],
                              capture_output=True, text=True, timeout=60, env={})
        seen = json.loads(done.stdout.splitlines()[-1])['observation']
        self.assertEqual((seen['epoch'], seen['epoch_requests'], seen['frames']), (1, 300, 300))
        self.assertEqual((seen['capture']['flushed'], seen['capture']['durable']), (301, 301))
        self.assertIsNotNone(seen['capture']['write']['min_ns'])


class ProgramTests(RuntimeCase):
    """The program runs with an empty environment, so nothing of Python is involved."""

    def run_program(self, *arguments, **options):
        done = subprocess.run([self.program, *map(str, arguments)], capture_output=True, text=True, timeout=120,
                              env=self.environment(), **options)
        return done.returncode, [json.loads(line) for line in done.stdout.splitlines()], done.stderr

    @staticmethod
    def environment():
        return {name: value for name, value in os.environ.items() if name.endswith('SAN_OPTIONS')}

    def test_a_session_with_capture_and_samples(self):
        path = self.directory / 'capture.jsonl'
        code, lines, errors = self.run_program('--events', 300, '--queue', 300, '--samples', '--capture', path, '--fsync',
                                               '--session-id', SESSION, '--capture-id', CAPTURE, '--wake', 'batch')
        self.assertEqual((code, errors, len(lines)), (0, '', 301))
        summary = lines.pop()
        self.assertEqual((summary['kind'], summary['outcome'], summary['reason'], summary['samples'], summary['session_id'],
                          summary['source_kind']), ('summary', 'complete', 'event_limit', 300, SESSION, 'software_fixture'))
        self.assertEqual((summary['capture']['state'], summary['capture']['written'], summary['capture']['capture_id']),
                         ('complete', 301, CAPTURE))
        self.assertEqual(summary['metrics']['exchange']['count'], 300)
        for line, row in zip(lines, reference(0, 1, 300)):
            self.assertEqual((line['symbol'], line['movement_ppm'], line['decision'], line['mean_pct'], line['std_pct'],
                              line['z']), (SYMBOLS[row['symbol']], row['movement_ppm'], row['decision'], row['mean_pct'],
                                           row['std_pct'], row['z']))
        self.assertTrue(CaptureReader(path).verify().complete)
        code, lines, errors = self.run_program('--capture', path)  # Never replaced.
        self.assertEqual((code, lines[0]['reason'], lines[0]['capture']['state']), (4, 'capture_start_failed', 'none'))
        self.assertIn('File exists', errors)

    def test_every_wake_form_writes_a_complete_capture(self):
        """V8.5 A4: the co-located policy, fixed batches, the time-only policy and adaptive."""
        for number, wake in enumerate(('colocated', 'immediate', 'batch:4:2000', 'batch:64:500',
                                       'batch:65536:2000', 'adaptive:64:2000')):
            with self.subTest(wake=wake):
                path = self.directory / f'wake-{number}.jsonl'
                code, lines, errors = self.run_program('--events', 300, '--capture', path, '--wake', wake)
                self.assertEqual((code, errors, lines[0]['capture']['state'], lines[0]['capture']['written']),
                                 (0, '', 'complete', 301))
                self.assertTrue(CaptureReader(path).verify().complete)

    def test_named_workloads_and_the_event_limit_in_any_order(self):
        for arguments in (('--events', 5, '--workload', 'burst'), ('--workload', 'burst', '--events', 5)):
            code, lines, _ = self.run_program(*arguments)
            self.assertEqual((code, lines[0]['samples'], lines[0]['metrics']['lateness']['count']), (0, 5, 5))

    def test_a_schedule_file(self):
        study, path = load_tool('workload_study'), self.directory / 'schedule'
        offsets = study.arrivals('synthetic-market', 1)[:200]
        path.write_text(''.join(f'{offset}\n' for offset in offsets))
        code, lines, _ = self.run_program('--schedule', path, '--samples')
        self.assertEqual((code, lines[-1]['reason'], lines[-1]['samples']), (0, 'workload_end', 200))
        due = [line['due_ns'] for line in lines[:-1]]
        self.assertEqual([value - due[0] for value in due], [offset - offsets[0] for offset in offsets])

    def test_failures_have_their_exit_status(self):
        code, lines, errors = self.run_program('--disconnect-after', 3)
        self.assertEqual((code, lines[0]['reason'], lines[0]['samples']), (4, 'link_lost', 3))
        self.assertIn('link_lost', errors)
        code, lines, _ = self.run_program('--events', 5000, '--capture-queue', 1, '--capture', self.directory / 'small')
        self.assertEqual((code, lines[0]['outcome'], lines[0]['capture']['primary_error']), (5, 'incomplete', 'queue_limit'))

    def test_usage_errors(self):
        empty, wrong = self.directory / 'empty', self.directory / 'wrong'
        empty.write_text('')
        wrong.write_text('1\ntwo\n')
        long = self.directory / 'long'
        long.write_text('0' * 63 + '1\n')
        for arguments in (['--unknown', '1'], ['--events'], ['--events', '-1'], ['--events', '1x'], ['--events', ''],
                          ['--workload', 'x'], ['--wake', 'x'], ['--threshold', 'nan'], ['--threshold', '2x'],
                          ['--wake', 'batch:0'], ['--wake', 'batch:65537'], ['--wake', 'batch:x'],
                          ['--wake', 'batch:4:'], ['--wake', 'batch:4:0'], ['--wake', 'colocated:4:2x'],
                          ['--ready-n', '4294967298'], ['--duration-ms', str(1 << 63)], ['--queue', '0'],
                          ['--session-id', 'x'], ['--session-id', 'z' * 36], ['--capture-id', 'x'], ['--capture', ''],
                          ['--schedule', long], ['--schedule', empty], ['--schedule', wrong], ['--schedule', self.directory / 'missing']):
            with self.subTest(arguments=arguments):
                code, lines, errors = self.run_program(*arguments)
                self.assertEqual((code, lines), (2, []))
                self.assertTrue(errors.startswith('pulsebridge-runtime: '))

    def test_help_and_version(self):
        done = subprocess.run([self.program, '--help'], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0)
        source = (ROOT / 'native/runtime/main.cpp').read_text()
        options = set(re.findall(r'name == "(--[\w-]+)"', source))
        self.assertGreater(len(options), 25)
        commands = re.findall(r'if \(name == "(\w+)"\) return Command::', source)
        self.assertEqual(commands, re.findall(r'^  ([a-z]+)(?: [A-Z]+)?  +\S', done.stdout.split('\ndemo,')[0], re.M))
        self.assertEqual(options, set(re.findall(r'(?<!\w)--[a-z][\w-]*', done.stdout)))
        for command in commands:
            self.assertEqual(self.run_command(command, '--help'), (0, done.stdout.splitlines(), ''))
        done = subprocess.run([self.program, '--version'], capture_output=True, text=True, timeout=60)
        self.assertRegex(done.stdout, r'^pulsebridge-runtime \S+ \(ABI 1\)\n$')

    def run_command(self, *arguments):
        done = subprocess.run([self.program, *map(str, arguments)], capture_output=True, text=True, timeout=120,
                              env=self.environment())
        return done.returncode, done.stdout.splitlines(), done.stderr

    def test_version_and_capabilities(self):
        code, lines, errors = self.run_command('version', '--json')
        report = json.loads(lines[0])
        self.assertEqual((code, errors, report['abi_version'], report['software_version']),
                         (0, '', 1, self.lib.pb_rt_software_version().decode()))
        self.assertEqual(report['capabilities'],
                         ['serial', 'capture', 'synthetic', 'schedule', 'live_capture', 'batch_read'])
        code, lines, _ = self.run_command('version')
        self.assertEqual((code, lines[1]), (0, 'capabilities: ' + ', '.join(report['capabilities'])))

    def test_demo_prints_text_or_json(self):
        code, lines, errors = self.run_command('demo', '--events', 3)
        self.assertEqual((code, errors, len(lines)), (0, '', 4))
        self.assertIn('RELIANCE', lines[0])
        self.assertRegex(lines[3], r'^complete \(event_limit\): 3 samples from software_fixture in .*, 0 timeouts, 0 dropped$')
        code, lines, _ = self.run_command('demo', '--events', 3, '--json')
        rows = [json.loads(line) for line in lines]
        self.assertEqual([row['kind'] for row in rows], ['sample'] * 3 + ['summary'])
        self.assertGreaterEqual(rows[2]['due_ns'] - rows[0]['due_ns'], 200_000_000)  # 100 ms apart.
        self.assertEqual(len(self.run_command('demo', '--events', 3, '--quiet')[1]), 1)

    def test_capture_records_a_session(self):
        path = self.directory / 'capture.jsonl'
        code, lines, errors = self.run_command('capture', path, '--events', 5, '--periodic', 1000)
        self.assertEqual((code, errors, len(lines)), (0, '', 2))
        self.assertEqual(lines[1], 'capture complete: 6 of 6 records written, error none')
        self.assertTrue(CaptureReader(path).verify().complete)
        self.assertEqual(self.run_command('capture', path, '--events', 5)[0], 4)  # Never replaced.
        self.assertTrue(CaptureReader(path).verify().complete)

    def test_config_shows_what_would_run_and_runs_nothing(self):
        path = self.directory / 'not "created" \u00e9'
        code, lines, errors = self.run_command('config', '--capture', path, '--workload', 'burst', '--events', 7,
                                               '--wake', 'colocated', '--fsync', '--seed', 9)
        report = json.loads(lines[0])
        self.assertEqual((code, errors, len(lines)), (0, '', 1))
        self.assertEqual((report['kind'], report['transport'], report['max_events'], report['sample_capacity'],
                          report['workload']['kind'], report['synthetic']['seed'], report['session_id']),
                         ('config', 'synthetic', 7, 256, 'burst', 9, None))
        self.assertEqual((report['capture']['path'], report['capture']['wake_policy'], report['capture']['fsync']),
                         (str(path), 'colocated', True))
        self.assertFalse(path.exists())
        code, lines, _ = self.run_command('config', '--port', '/dev/no-such-port')  # Not opened.
        report = json.loads(lines[0])
        self.assertEqual((code, report['transport'], report['serial']['baud'], report['capture']), (0, 'serial', 460800, None))
        self.assertEqual(self.run_command('config', '--queue', 0)[:2], (2, []))

    def test_doctor(self):
        code, lines, errors = self.run_command('doctor')
        self.assertEqual((code, errors, [line.split()[0] for line in lines]), (0, '', ['ok'] * 3))
        code, lines, _ = self.run_command('doctor', '--json', '--port', '/dev/no-such-port')
        report = json.loads(lines[0])
        self.assertEqual((code, report['passed'], [check['passed'] for check in report['checks']]),
                         (4, False, [True, True, True, False]))
        self.assertIn('open_failed', report['checks'][3]['detail'])
        temporary = self.directory / 'temporary'
        temporary.mkdir()
        for directory, code in ((temporary, 0), (self.directory / 'missing', 4)):
            done = subprocess.run([self.program, 'doctor'], env=dict(self.environment(), TMPDIR=str(directory)),
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, code, done.stdout)
        self.assertEqual(list(temporary.iterdir()), [])

    def test_usage_errors_of_commands(self):
        for arguments in (['nope'], [''], ['connect'], ['connect', '--json'], ['capture'], ['capture', ''],
                          ['demo', '--port', '/dev/x'], ['version', '--events', '1'], ['doctor', '--events', '1'],
                          ['connect', 'relative'], ['connect', '/dev/x', '--seed', '1'], ['demo', 'demo'],
                          ['connect', '/dev/x', '--port', '/dev/y'], ['capture', 'one', '--capture', 'two'],
                          ['demo', '--capture', 'one', '--capture', 'two']):
            with self.subTest(arguments=arguments):
                code, lines, errors = self.run_command(*arguments)
                self.assertEqual((code, lines), (2, []))
                self.assertTrue(errors.startswith('pulsebridge-runtime: '))

    def signalled(self, *arguments, signals):
        process = subprocess.Popen([self.program, *map(str, arguments)], stdout=subprocess.PIPE, text=True,
                                   env=self.environment())
        with process:
            time.sleep(.3)
            for number in signals:
                process.send_signal(number)
            out, _ = process.communicate(timeout=30)
        return process.returncode, json.loads(out.splitlines()[-1])

    def test_signals_stop_and_drain(self):
        path = self.directory / 'capture'
        for number in (signal.SIGINT, signal.SIGTERM):
            code, summary = self.signalled('--periodic', 1_000_000, '--capture', f'{path}{number}', signals=[number])
            self.assertEqual((code, summary['outcome'], summary['reason']), (0, 'complete', 'stop'))
            self.assertEqual(summary['capture']['written'], summary['samples'] + 1)
            self.assertTrue(CaptureReader(f'{path}{number}').verify().complete)
        # While it is starting, a stop is a cancelled start only if no session ran; here the link never answers.
        code, summary = self.signalled('--periodic', 3600 * SECOND, signals=[signal.SIGTERM])
        self.assertEqual((code, summary['reason']), (0, 'stop'))

    def test_samples_of_a_slow_session_are_not_held_back(self):
        process = subprocess.Popen([self.program, '--samples', '--periodic', str(3600 * SECOND)], stdout=subprocess.PIPE,
                                   env=self.environment())
        with process:
            ready, _, _ = select.select([process.stdout], [], [], 30)
            first = process.stdout.readline() if ready else b'{}'
            process.send_signal(signal.SIGTERM)
            process.communicate(timeout=30)
        self.assertEqual(json.loads(first).get('kind'), 'sample')

    def test_a_second_signal_cancels_a_drain_that_the_disk_holds_up(self):
        self.skip_if_sanitized()  # The replaced write() must be loaded before everything else.
        source, shim, gate = self.directory / 'gate.c', self.directory / 'gate.so', self.directory / 'gate'
        source.write_text('''
            #include <stdlib.h>
            #include <sys/stat.h>
            #include <sys/syscall.h>
            #include <unistd.h>
            ssize_t write(int fd, const void *data, size_t size) {
                struct stat s;
                if (fstat(fd, &s) == 0 && S_ISREG(s.st_mode))
                    while (access(getenv("GATE"), F_OK) == 0) usleep(1000);
                return syscall(SYS_write, fd, data, size);
            }''')
        subprocess.run([*fixture.c_compiler(), '-shared', '-fPIC', '-D_GNU_SOURCE', source, '-o', shim], check=True)
        gate.touch()
        process = subprocess.Popen([self.program, '--periodic', '1000000', '--capture', self.directory / 'capture'],
                                   stdout=subprocess.PIPE, text=True, env=dict(LD_PRELOAD=str(shim), GATE=str(gate)))
        with process:
            for number in (signal.SIGINT, signal.SIGTERM):
                time.sleep(.3)
                self.assertIsNone(process.poll())
                process.send_signal(number)
            time.sleep(.3)
            gate.unlink()
            out, _ = process.communicate(timeout=30)
        summary = json.loads(out)
        self.assertEqual((process.returncode, summary['outcome'], summary['reason'], summary['capture']['state']),
                         (3, 'cancelled', 'stop', 'cancelled'))
        self.assertGreater(summary['capture']['discarded'], 0)

    def test_output_that_cannot_be_written_is_an_error(self):
        with open('/dev/full', 'w') as full:
            done = subprocess.run([self.program, '--events', '10'], stdout=full, stderr=subprocess.PIPE, text=True,
                                  timeout=60)
        self.assertEqual(done.returncode, 1)
        self.assertIn('could not write the output', done.stderr)
        read, write = os.pipe()
        os.close(read)
        try:  # An endless session whose reader has gone ends by itself.
            done = subprocess.run([self.program, '--samples', '--periodic', '1000000'], stdout=write,
                                  stderr=subprocess.PIPE, timeout=60)
        finally:
            os.close(write)
        self.assertEqual(done.returncode, 1)


class BuildAndCoexistenceTests(RuntimeCase):
    @unittest.skipIf(PREBUILT, 'one build is enough')
    def test_two_builds_from_different_places_are_identical(self):
        module = fixture.builder()

        def build(name):
            source = self.directory / name / 'native'
            shutil.copytree(ROOT / 'native', source, ignore=shutil.ignore_patterns('__pycache__', '*.so'))
            shutil.copytree(ROOT / 'pi', source.parent / 'pi', ignore=shutil.ignore_patterns('__pycache__', '*.so'))
            return [path.read_bytes() for path in module.build_runtime(self.directory / name / 'out', source=source)]
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(build, ('one', 'a-longer-name')))
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0], [path.read_bytes() for path in fixture.runtime_paths()])

    def test_the_python_package_uses_the_runtime_only_on_request(self):
        # A6: one module binds the library, and nothing loads it before engine="native" or
        # session_engines() asks for it.
        users = [path.name for path in sorted((ROOT / 'pi').rglob('*.py'))
                 if 'pulsebridge_runtime' in path.read_text(encoding='utf-8')]
        self.assertEqual(users, ['_runtime_native.py'])
        code = ("import pi, sys\n"
                "with pi.Client(pi.ClientConfig(backend='simulator', profile='fast')) as client:\n"
                "    client.read_sample()\n"
                "print(client.engine, 'pulsebridge_runtime' in open('/proc/self/maps').read())\n")
        result = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual((result.stdout, result.stderr), ('python False\n', ''))

    def test_the_runtime_leaves_the_qualified_engines_unchanged(self):
        # The runtime compiles the same sources that the capture and data plane libraries are built from.
        sources = fixture.builder().RUNTIME_SOURCES
        self.assertIn('capture_engine.cpp', sources)
        self.assertIn('dataplane.cpp', sources)
        for path in (ROOT / 'native/runtime').glob('*.cpp'):
            self.assertTrue(f'runtime/{path.name}' in sources or path.name == 'main.cpp', path)


class LifecycleModelTests(unittest.TestCase):
    """The lifecycle model (tools/runtime_lifecycle_model.py) and its planted defects."""

    @classmethod
    def setUpClass(cls):
        cls.model = load_tool('runtime_lifecycle_model')

    def test_rules_hold_in_every_reachable_state(self):
        for samples in (1, 3, 4):
            for capture in (False, True):
                with self.subTest(samples=samples, capture=capture):
                    result = self.model.explore(dict(samples=samples, capture=capture))
                    self.assertEqual(result['violations'], [])
                    self.assertEqual(set(result['outcomes']),
                                     {'complete', 'cancelled', 'failed'} | ({'incomplete'} if capture else set()))
                    self.assertEqual(len(result['state_changes']), len(self.model.TABLE))

    def test_rules_hold_with_captures_of_a_running_session(self):
        for samples, capture, lives in ((2, False, 1), (1, False, 2), (2, True, 1)):
            with self.subTest(samples=samples, capture=capture, lives=lives):
                result = self.model.explore(dict(samples=samples, capture=capture, lives=lives))
                self.assertEqual(result['violations'], [])
                self.assertEqual(set(result['outcomes']), {'complete', 'cancelled', 'failed', 'incomplete'})

    def test_every_planted_defect_is_found(self):
        expected = dict(run_after_stop='start', start_twice='start', admit_after_stop='admission', reason_replaced='reason',
                        cancel_while_finalizing='finality', finalize_with_pending='finality',
                        discard_not_counted='accounting', file_left_behind='file', start_never_returns='progress',
                        destroy_while_running='destroy', failure_reported_complete='outcome',
                        live_replaces_writer='live', live_starts_after_stop='live', live_destroy_while_creating='destroy',
                        live_file_left='file', live_cancel_is_loss='outcome')
        controls = self.model.controls(dict(samples=1, capture=True, lives=1))
        self.assertEqual({name: control['rule'] and control['rule'].split(':')[0] for name, control in controls.items()},
                         expected)

    def test_planted_defects_and_sanitizer_controls_still_have_their_place(self):
        """A control that changes nothing would make a clean sanitizer run worthless."""
        self.assertEqual(load_tool('runtime_checks').misplaced(), [])

    def test_the_transcribed_rules_are_still_the_runtime(self):
        """If one of these lines changes, re-derive the model before trusting it."""
        source = (ROOT / 'native/runtime/runtime.cpp').read_text()
        for line in ('if (!unstarted()) return EPERM;',
                     'if (state_ >= PB_RT_FINALIZING) return;',
                     'if (cancel ? cancel_requested_ : stop_requested_ || state_ == PB_RT_STOPPING) return;',
                     'if (reason_ == PB_RT_REASON_NONE) reason_ = cancel ? PB_RT_REASON_CANCEL : PB_RT_REASON_STOP;',
                     'if (e.result == Exchange::Result::kAbandoned || state_ != PB_RT_RUNNING) {',
                     'if (joined || capture_->status().pending == 0) {',
                     'if (!ran) start_result_ = outcome == PB_RT_CANCELLED ? ECANCELED : EIO;',
                     'if (created != nullptr) created->abandon();\n        return {};',
                     'return (unstarted() || state_ == PB_RT_TERMINAL) && !start_returning_ && !capture_starting_;',
                     'if (state_ != PB_RT_RUNNING) return EPERM;',
                     'if (capture_starting_ || capture_->status().writer_alive != 0) return EBUSY;',
                     'if (late) created->abandon();',
                     'if (capture_cancelled_ && capture == PB_RT_CAPTURE_CANCELLED) capture = PB_RT_CAPTURE_NONE;'):
            self.assertEqual(source.count(line), 1, line)


if __name__ == '__main__':
    unittest.main()
