"""The native serial transport (V8.5 A2) over pseudo-terminals, against the Python reference.

Needs Linux and a C++20 compiler; PB_TEST_REQUIRE_NATIVE=1 turns a skip into a failure.
PB_TEST_RUNTIME_DIRECTORY names prebuilt programs. PB_TEST_SERIAL_SEEDS sets the seeds of
the differential test (default 200; qualification uses 10000). A pseudo-terminal is not
hardware: nothing here says anything about a UART, a USB adapter or an ESP32.
"""
import binascii
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import ctypes
import errno
import fcntl
import json
import os
from pathlib import Path
import random
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pi import adapters, transport  # noqa: E402
from pi.app import RunConfig  # noqa: E402
from pi.capture_format import CaptureReader  # noqa: E402
from pi.engine import State  # noqa: E402
from pi.protocol import SYMBOLS, Lines, PacketError, parse_ack  # noqa: E402
from pi.simulator import ProtocolSimulator  # noqa: E402
from tests import runtime_native_fixture as fixture  # noqa: E402
from tests import test_runtime_native as native  # noqa: E402
from tests.runtime_native_fixture import SECOND, Session, default_config  # noqa: E402
from tests.test_dataplane_native import ScriptClock, bits  # noqa: E402

SEEDS = int(os.environ.get('PB_TEST_SERIAL_SEEDS', '200'))
WORKERS = min(8, max(2, (os.cpu_count() or 1) // 2))
NONCE = 0x1234ABCD
SERIAL = 2  # PB_RT_TRANSPORT_SERIAL
ACCEPTED, TIMEOUT, ABANDONED = range(3)
KINDS = ('format_errors', 'crc_errors', 'parser_overflows', 'stale_replies', 'duplicate_sequences')


def check(*arguments, **options):
    """The output lines of serial_check."""
    done = subprocess.run([fixture.serial_paths()[0], *map(str, arguments)], capture_output=True, text=True, timeout=600,
                          **options)
    if done.returncode:
        raise AssertionError(f'serial_check {arguments}: {done.returncode} {done.stderr[-2000:]}')
    return done.stdout.splitlines()


class Replay:
    """The recorded reads of one exchange after the other, as a transport of the Python client."""
    source_kind = 'software_fixture'

    def __init__(self, clock):
        self.clock, self.written = clock, []
        self.chunks, self.result, self.lost = [], ACCEPTED, False

    def open(self, stop): pass
    def configure(self, baud): pass
    def reset_input(self): pass
    def close(self): pass

    def write(self, data, timeout, stop):
        self.written.append(bytes(data).hex())
        if self.lost:
            raise OSError(errno.EIO, 'the native write failed here')
        return len(data)

    def read(self, maximum, timeout, stop):
        if self.chunks:
            return self.chunks.pop(0)
        if self.result == ACCEPTED:
            raise AssertionError('Python did not accept the reply that the native session accepted')
        if self.result == ABANDONED:
            raise OSError(errno.EIO, 'the native session ended here')
        self.clock.expire()
        return b''


def replay(session):
    """Runs the Python client's own exchange on the same reads. Returns the event counts."""
    seen = Counter()
    with tempfile.TemporaryDirectory() as folder:
        args = RunConfig(port='auto', profile='fast', baud=460800, rate=0, warmup_rate=0, threshold=2.0, timeout=.002,
                         boot_wait=0, board_profile=1, protocol='3', history=None, device_seed=0, log='off', quiet=True,
                         target_us=9000, terminal='tape', run_dir=Path(folder), data_plane='python')
        state = State(0, 2.0)
        worker = transport.SerialWorker(state, args, threading.Event())
        worker.nonce, worker.request_id, worker.idle_seconds = session['nonce'], 0, float('inf')
        worker.boot = worker.expected_boot = f"{session['boot']:08X}"
        clock = ScriptClock()
        device, received = Replay(clock), b''
        try:
            with patch.object(transport, 'time', clock), patch.object(adapters, 'time', clock):
                for number, exchange in enumerate(session['exchanges'], 1):
                    where = f"{session['name']}, exchange {number}"
                    device.chunks = [bytes.fromhex(chunk) for chunk in exchange['c']]
                    device.result = exchange['r']
                    received += b''.join(device.chunks)
                    (*counts, gap, boot_changes, reads, bytes_rx, bytes_tx) = exchange['n']
                    facts = (reads, bytes_rx, bytes_tx)
                    # A device that hung up after the last exchange timed out: the request cannot be written.
                    device.lost = facts == (0, 0, 0) and exchange['r'] == ABANDONED
                    if facts != (len(device.chunks), sum(map(len, device.chunks)), 0 if device.lost else 14):
                        raise AssertionError(f'{where}: reads and bytes {facts}')
                    errors, gaps, resets = Counter(state.errors), state.sequence_gaps, state.resets
                    try:
                        row = worker.exchange(device)
                    except OSError:
                        if exchange['r'] != ABANDONED:
                            raise
                        row = None
                    if device.chunks or device.written[-1] != exchange['q'] or (row is None) != (exchange['r'] != ACCEPTED):
                        raise AssertionError(f'{where}: request, result or unread data differ')
                    errors = Counter(state.errors) - errors
                    if errors.pop('timeouts', 0) != (exchange['r'] == TIMEOUT):
                        raise AssertionError(f'{where}: timeout')
                    formats, crcs, overflows, stale, duplicate, out_of_order = counts
                    expected = (formats, crcs, overflows, stale, duplicate + out_of_order)
                    if tuple(errors.pop(kind, 0) for kind in KINDS) != expected or errors:
                        raise AssertionError(f'{where}: Python counts {state.errors}, native {exchange["n"]}')
                    if (state.sequence_gaps - gaps, state.resets - resets) != (gap, boot_changes):
                        raise AssertionError(f'{where}: sequence gap or boot change')
                    seen.update(dict(zip(KINDS, expected)), gaps=gap, accepted=exchange['r'] == ACCEPTED,
                                timeouts=exchange['r'] == TIMEOUT, abandoned=exchange['r'] == ABANDONED,
                                out_of_order=out_of_order, split=reads > 1 and exchange['r'] == ACCEPTED)
                    if row is not None and python_sample(row, gap) != native_sample(exchange['s']):
                        raise AssertionError(f"{where}: sample {row}, native {exchange['s']}")
        finally:
            worker.close_outputs()
    if not bytes.fromhex(session['written']).startswith(received):
        raise AssertionError(f"{session['name']}: the session received bytes that the device did not send in this order")
    if session['wrong_settings'] or session['requests'] > len(session['exchanges']):
        raise AssertionError(f"{session['name']}: device report")
    results = [exchange['r'] for exchange in session['exchanges']]
    end = ('event_limit', 0)
    if results[-1] == ABANDONED:
        end = ('link_lost', errno.EIO)
    elif results[-3:] == [TIMEOUT] * 3:
        end = ('link_lost', errno.ETIMEDOUT)
    if (fixture.runtime_library().pb_rt_name(3, session['reason']).decode(), session['os_error']) != end:
        raise AssertionError(f"{session['name']}: ended with {session['reason']}, {session['os_error']}; expected {end}")
    seen.update(sessions=1, **{end[0]: 1}, wrapped=any(
        e['r'] == ACCEPTED and e['s'][10] < 100 for e in session['exchanges']) and session['exchanges'][0]['s'][10] > 1 << 31)
    return seen


def python_sample(row, gap):
    return (row['stats_valid'], *(bits(row[k]) for k in ('mean_pct', 'std_pct', 'z')), row['movement_pct'], row['symbol'],
            row['decision'], row['history_n'], row['request_id'], row['nonce'], row['sequence'], gap, row['boot_id'],
            row['esp_us'], 1)


def native_sample(values):
    flags, *reals, ppm, symbol, decision, history, request, nonce, sequence, gap, boot, device_us, source = values
    present = [('f', value.to_bytes(8, 'little')) if flags & bit else None for value, bit in zip(reals, (1, 2, 4))]
    return (bool(flags & 8), *present, ppm / 10000, SYMBOLS[symbol],
            fixture.runtime_library().pb_rt_name(8, decision).decode(), history, request, nonce, sequence, gap,
            f'{boot:08X}', device_us, source)


def replay_seeds(first, count):
    seen = Counter()
    for line in check('--differential', first, count):
        seen += replay(json.loads(line))
    return seen


class SerialCase(native.RuntimeCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.check, cls.device = map(str, fixture.serial_paths())


class TransportTests(SerialCase):
    def test_faults_cancellation_ownership_and_sessions(self):
        done = subprocess.run([self.check, self.directory, '60'], capture_output=True, text=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue(done.stdout.endswith('all checks passed\n'))

    def test_invalid_configurations_are_rejected(self):
        port = b'/dev/ttyUSB0'
        cases = [(errno.EINVAL, dict(port=None)), (errno.EINVAL, dict(port=b'')), (errno.EINVAL, dict(port=b'ttyUSB0')),
                 (errno.EINVAL, dict(port=b'/tmp/tty')), (errno.EINVAL, dict(port=b'/dev/')),
                 (errno.EINVAL, dict(port=b'/dev/' + b'x' * 4091)), (errno.EINVAL, dict(port=port, board_profile=6)),
                 *((errno.ENOTSUP, dict(port=port, baud=baud)) for baud in (0, 9600, 115200, 460801, 1_000_000))]
        for expected, serial in cases:
            with self.subTest(serial=serial):
                self.assertEqual(Session(default_config(transport=SERIAL, serial=serial)).created, expected)
        config = default_config(transport=SERIAL, serial=dict(port=port))
        config.serial.port_length += 1  # The terminating zero is not part of a path.
        self.assertEqual(Session(config).created, errno.EINVAL)
        # Without the serial transport the fields mean nothing.
        with Session(default_config(serial=dict(port=b'x', baud=1, board_profile=9))):
            pass

    def test_the_port_name_is_copied(self):
        name = ctypes.create_string_buffer(b'/dev/pb-missing')
        config = default_config(transport=SERIAL, max_events=1)
        config.serial.port, config.serial.port_length = ctypes.addressof(name), len(name) - 1
        with Session(config) as session:
            name.raw = b'/dev/null' + b'\0' * 7
            self.assertEqual((session.start(), session.status().os_error), (errno.EIO, errno.ENOENT))
            self.assertEqual(self.name(3, session.status().reason), 'open_failed')


class DifferentialTests(SerialCase):
    """The same bytes at the same read boundaries give the same result in both implementations."""

    def test_seeded_sessions_match_python(self):
        step = max(1, min(50, SEEDS // WORKERS))
        starts = range(1, SEEDS + 1, step)
        with ProcessPoolExecutor(WORKERS) as pool:
            parts = list(pool.map(replay_seeds, starts, [min(step, SEEDS + 1 - first) for first in starts]))
        seen = sum(parts, Counter())
        self.assertEqual(seen['sessions'], SEEDS)
        if SEEDS >= 200:  # Every kind of fault occurred, so the comparison says something about each.
            # Not parser_overflows: the native session never reads more than the parser takes at once.
            self.assertEqual(seen['parser_overflows'], 0)
            for kind in ('format_errors', 'crc_errors', 'stale_replies', 'duplicate_sequences', 'gaps', 'accepted', 'timeouts', 'abandoned', 'out_of_order', 'split', 'event_limit',
                         'link_lost', 'wrapped'):
                self.assertGreater(seen[kind], 0, kind)
        print(f'serial differential: {json.dumps(seen, sort_keys=True)}', file=sys.stderr)

    def test_a_request_that_cannot_be_written(self):
        # Depends on timing in a real session, so a recorded one is changed.
        for line in check('--differential', 1, 200):
            session = json.loads(line)
            last = session['exchanges'][-1]
            if last['r'] == ABANDONED and not last['c']:
                break
        self.assertEqual(last['n'][-3:], [0, 0, 14])
        replay(session)
        last['n'][-1] = 0
        self.assertEqual(replay(session)['abandoned'], 1)
        accepted = next(e for e in session['exchanges'] if e['r'] == ACCEPTED)
        accepted['n'][-1] = 0  # Only the end of a session may lack its request.
        with self.assertRaisesRegex(AssertionError, 'reads and bytes'):
            replay(session)

    def test_every_split_of_a_reply(self):
        [line] = check('--splits')
        session = json.loads(line)
        seen = replay(session)
        self.assertEqual((seen['accepted'], seen['timeouts']), (99, 0))
        first = {len(exchange['c'][0]) // 2 for exchange in session['exchanges'] if len(exchange['c']) == 2}
        self.assertEqual(first, set(range(1, 34)))

    def test_every_single_bit_error_is_rejected(self):
        [line] = check('--flips')
        session = json.loads(line)
        seen = replay(session)
        self.assertEqual((seen['accepted'], seen['timeouts'], seen['stale_replies'], seen['duplicate_sequences']),
                         (272, 0, 0, 0))
        flipped = set()
        for exchange in session['exchanges']:
            data = bytes.fromhex(''.join(exchange['c']))
            self.assertEqual(len(data), 68)
            flipped.add(int.from_bytes(data[:34], 'little') ^ int.from_bytes(data[34:], 'little'))
        self.assertEqual(flipped, {1 << bit for bit in range(272)})

    def test_acknowledgements_match_python(self):
        rng = random.Random(3)

        def packet(body):
            return body + b'*%04X' % binascii.crc_hqx(body, 0xFFFF)
        good = b'A,3,1234ABCD,B,460800,0BAD0001,2'
        cases = [good + b'*0000', packet(good), packet(good) + b'\r', packet(good) + b'\r\r', b'\r' + packet(good),
                 packet(good).lower(), good + b'*' + packet(good)[-4:].lower(), packet(good) + b' ', b' ' + packet(good),
                 packet(good)[:-1], packet(good) + b'0', packet(good + b',1'), packet(good[:-2]), b'', b'*FFFF']
        cases += [packet(good.replace(*change)) for change in (
            (b'A,', b'a,'), (b',3,', b',4,'), (b'1234ABCD', b'1234abcd'), (b'1234ABCD', b'1234ABCE'), (b',B,', b',A,'),
            (b'460800', b'921600'), (b'460800', b'0460800'), (b'0BAD0001', b'0bad0001'), (b'0BAD0001', b'BAD0001'),
            (b'0BAD0001', b'+BAD0001'), (b'0BAD0001', b'0BAD000G'), (b',2', b',0'), (b',2', b',6'), (b',2', b',02'),
            (b',2', b',\xb2'))]
        # Around the 191 bytes that a line may have, with and without a valid line inside.
        cases += [b'x' * n for n in (190, 191, 192, 5000)] + [b'x' * (191 - len(packet(good)) + n) + packet(good) for n in (0, 1)]
        for _ in range(500):
            text = bytearray(good if rng.random() < .5 else packet(good))
            for _ in range(rng.choice((1, 1, 1, 2, 3))):
                at, kind = rng.randrange(len(text)), rng.randrange(3)
                byte = rng.choice(b'0123456789ABCDEFabcdef,*\r ') if rng.random() < .7 else rng.choice(
                    [n for n in range(256) if n != 10])
                text[at:at + (kind != 1)] = b'' if kind == 2 else bytes([byte])
            cases.append(packet(bytes(text)) if rng.random() < .5 else bytes(text))
        end = packet(b'A,3,1234ABCD,B,460800,FFFFFFFF,1') + b'\n'  # The device's own, after every case.

        def reference(case):
            for line in Lines().feed(case + b'\n' + end)[0]:
                try:
                    return int(parse_ack(line, NONCE, True, 460800)['boot_id'], 16)
                except PacketError:
                    continue
            raise AssertionError('the correct acknowledgement was rejected')
        expected = [reference(case) for case in cases]
        answers = [int(line) for line in check('--acks', input=''.join(f'{(case + bytes([10])).hex()}\n' for case in cases))]
        for case, want, got in zip(cases, expected, answers, strict=True):
            self.assertEqual(got, want, case)
        taken = sum(value != 0xFFFFFFFF for value in expected)
        self.assertGreater(taken, 5)
        self.assertGreater(len(cases) - taken, 300)


class Device:
    """pulsebridge-pty-device as a context manager."""

    def __init__(self, *arguments):
        self.process = subprocess.Popen([fixture.serial_paths()[1], '--seconds', '120', *map(str, arguments)],
                                        stdout=subprocess.PIPE, text=True, env=native.ProgramTests.environment())
        self.path = self.process.stdout.readline().strip()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGTERM)
        self.process.communicate(timeout=30)

    def report(self):
        self.process.send_signal(signal.SIGTERM)
        out, _ = self.process.communicate(timeout=30)
        return json.loads(out)


class SerialProgramTests(SerialCase):
    """pulsebridge-runtime --port, with an empty environment."""
    run_program = native.ProgramTests.run_program
    signalled = native.ProgramTests.signalled
    environment = staticmethod(native.ProgramTests.environment)

    def session(self, number, port, *arguments):
        """One session with a capture; returns its summary after checking the samples and the capture."""
        path = self.directory / f'capture-{number}'
        code, lines, errors = self.run_program('--port', port, '--events', 1500, '--queue', 4096, '--capture-queue', 4096,
                                               '--samples', '--capture', path, *arguments)
        self.assertEqual((code, errors, len(lines)), (0, '', 1501))
        summary = lines.pop()
        self.assertEqual((summary['source_kind'], summary['reason'], summary['dropped'], summary['metrics']['timeouts']),
                         ('software_fixture', 'event_limit', 0, 0))
        reader = CaptureReader(path)
        self.assertTrue(reader.verify().complete)
        captured = [record.payload for record in reader.records() if record.kind == 'sample']
        keys = ('index', 'request_id', 'sequence', 'symbol')
        self.assertEqual([[row[k] for k in keys] for row in captured], [[line[k] for k in keys] for line in lines])
        self.assertEqual({row['source_kind'] for row in captured}, {'software_fixture'})
        return summary, lines

    def test_sessions_with_the_python_simulator(self):
        def one(number, baud, seed):
            simulator = ProtocolSimulator(threading.Event(), 2)
            try:
                _, lines = self.session(number, simulator.start(), '--baud', baud, '--board', 2, '--device-seed', seed)
            finally:
                simulator.close()
            for line, row in zip(lines, native.reference(seed, 1, 1500), strict=True):
                self.assertEqual((line['symbol'], line['movement_ppm'], line['decision'], line['mean_pct'], line['std_pct'],
                                  line['z'], line['sequence']),
                                 (SYMBOLS[row['symbol']], row['movement_ppm'], row['decision'], row['mean_pct'],
                                  row['std_pct'], row['z'], row['sequence']))
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(one, (1, 2), (460800, 921600), (7, 0xFFFFFFFF)))

    def test_connect_capture_and_doctor_use_the_port(self):
        path = self.directory / 'command.jsonl'
        with Device() as device:
            connect = subprocess.run([self.program, 'connect', device.path, '--events', '3'], capture_output=True, text=True,
                                     timeout=60, env=self.environment())
            capture = subprocess.run([self.program, 'capture', path, '--port', device.path, '--events', '3', '--json'],
                                     capture_output=True, text=True, timeout=60, env=self.environment())
            doctor = subprocess.run([self.program, 'doctor', '--port', device.path], capture_output=True, text=True,
                                    timeout=60, env=self.environment())
        self.assertEqual((connect.returncode, connect.stderr, len(connect.stdout.splitlines())), (0, '', 4))
        self.assertIn('3 samples from software_fixture', connect.stdout)
        summary = json.loads(capture.stdout)
        self.assertEqual((capture.returncode, summary['samples'], summary['capture']['written']), (0, 3, 4))
        self.assertTrue(CaptureReader(path).verify().complete)
        self.assertEqual((doctor.returncode, doctor.stdout.splitlines()[-1].split()),
                         (0, 'ok serial device 20 of 20 samples from software_fixture'.split()))

    def test_sessions_with_the_software_device(self):
        with Device('--fragment', 11, '--noise-every', 3, '--duplicate-every', 4, '--stale-every', 5,
                    '--skip-sequence-every', 100) as device:
            summary, lines = self.session(1, device.path, '--device-seed', 7)
            # The next session of the same port, after the device has ended the last one.
            again, _ = self.session(2, device.path, '--device-seed', 7, '--baud', 921600)
            report = device.report()
        self.assertEqual([(line['symbol'], line['movement_ppm'], line['z']) for line in lines],
                         [(SYMBOLS[row['symbol']], row['movement_ppm'], row['z']) for row in native.reference(7, 1, 1500)])
        self.assertEqual((report['handshakes'], report['requests'], report['wrong_settings'], report['rejected']),
                         (2, 3000, 0, 0))
        metrics = summary['metrics']
        # 300 old replies come before their request's reply. A repeated reply counts as well when it
        # arrives in a later read than the reply itself, which depends on timing; in the same read it
        # is passed over, as in Python.
        self.assertTrue(300 <= metrics['stale_replies'] <= 300 + 375, metrics['stale_replies'])
        self.assertEqual((metrics['sequence_gaps'], again['metrics']['responses']), (15, 1500))

    def test_a_renewed_session_is_a_new_epoch(self):
        # The device forgets a session after 2 s without a request, so each of these needs its own.
        with Device() as device:
            code, lines, errors = self.run_program('--port', device.path, '--events', 3, '--samples', '--periodic', 2_300_000_000)
            report = device.report()
        self.assertEqual((code, errors), (0, ''))
        summary, seen = lines[-1], lines[-1]['observation']
        self.assertEqual((seen['epoch'], report['handshakes']), (report['handshakes'], 3))
        self.assertEqual((seen['epoch_requests'], seen['epoch_samples'], summary['metrics']['responses']), (1, 1, 3))
        self.assertEqual([line['request_id'] for line in lines[:-1]], [1, 1, 1])
        self.assertEqual((summary['metrics']['sequence_gaps'], summary['metrics']['stale_replies'], seen['clock_anomalies']), (0, 0, 0))

    def test_failures_have_their_exit_status(self):
        missing = self.directory / 'missing'
        cases = [('--port', '/dev/pb-missing', 'open_failed', errno.ENOENT), ('--port', '/dev/null', 'open_failed', errno.ENOTTY)]
        for option, port, reason, error in cases:
            code, lines, errors = self.run_program(option, port, '--capture', missing)
            self.assertEqual((code, lines[0]['reason'], lines[0]['os_error'], lines[0]['capture']['state']),
                             (4, reason, error, 'none'))
            self.assertIn(os.strerror(error), errors)
        self.assertFalse(missing.exists())  # No capture without a session.
        with Device() as busy, Device('--board', 3) as board, Device('--hangup-after', 20) as hangup:
            def locked():
                # Without O_NOCTTY it could become this process's terminal, whose hangup is fatal.
                with open(os.open(busy.path, os.O_RDWR | os.O_NOCTTY), 'rb', buffering=0) as other:
                    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return self.run_program('--port', busy.path)
            capture = self.directory / 'hangup'
            with ThreadPoolExecutor(3) as pool:
                results = [future.result() for future in (
                    pool.submit(locked), pool.submit(self.run_program, '--port', board.path, '--board', 2),
                    pool.submit(self.run_program, '--port', hangup.path, '--capture', capture))]
        for (code, lines, errors), reason, error in zip(results, ('open_failed', 'handshake_failed', 'link_lost'),
                                                        (errno.EBUSY, errno.EPROTO, errno.EIO)):
            self.assertEqual((code, lines[-1]['reason'], lines[-1]['os_error']), (4, reason, error))
            self.assertIn(reason, errors)
        self.assertEqual((results[2][1][-1]['samples'], results[2][1][-1]['capture']['written']), (20, 21))
        self.assertTrue(CaptureReader(capture).verify().integrity_verified)

    def test_usage_errors(self):
        for arguments in (['--port'], ['--port', ''], ['--port', 'ttyUSB0'], ['--port', '/etc/passwd'], ['--port', '/dev/'],
                          ['--port', '/dev/null', '--baud', '115200'], ['--port', '/dev/null', '--baud', 'fast'],
                          ['--port', '/dev/null', '--board', '6'], ['--port', '/dev/null', '--device-seed', '4294967296']):
            with self.subTest(arguments=arguments):
                code, lines, errors = self.run_program(*arguments)
                self.assertEqual((code, lines), (2, []))
                self.assertTrue(errors.startswith('pulsebridge-runtime: '))

    def test_signals_end_a_session_and_a_start(self):
        with Device() as device:
            begin = time.monotonic()  # The start waits 2.2 s for an old session of the device to end.
            code, summary = self.signalled('--port', device.path, signals=[signal.SIGINT, signal.SIGINT])
            self.assertLess(time.monotonic() - begin, 1.5)
            self.assertEqual((code, summary['outcome'], summary['reason'], summary['samples']), (3, 'cancelled', 'stop', 0))
            process = subprocess.Popen([self.program, '--port', device.path, '--samples', '--periodic', '1000000'],
                                       stdout=subprocess.PIPE, text=True, env=self.environment())
            with process:
                process.stdout.readline()  # The first sample.
                process.send_signal(signal.SIGTERM)
                out, _ = process.communicate(timeout=30)
            summary = json.loads(out.splitlines()[-1])
            self.assertEqual((process.returncode, summary['outcome'], summary['reason']), (0, 'complete', 'stop'))
            self.assertEqual(summary['delivered'], summary['samples'])


class DeviceProgramTests(SerialCase):
    def test_help_and_usage(self):
        done = subprocess.run([self.device, '--help'], capture_output=True, text=True, timeout=60)
        source = (ROOT / 'native/fixture/main.cpp').read_text()
        self.assertEqual(done.returncode, 0)
        self.assertIn('It is not hardware.', done.stdout)
        self.assertEqual({*re.findall(r'\{"(--[\w-]+)"', source), '--seconds'}, set(re.findall(r'--[a-z][\w-]*', done.stdout)))
        for arguments in (['--unknown', '1'], ['--seconds'], ['--seconds', 'x'], ['--board', '6'], ['--seed', '4294967296']):
            done = subprocess.run([self.device, *arguments], capture_output=True, text=True, timeout=60)
            self.assertEqual((done.returncode, done.stdout), (2, ''), arguments)

    def test_the_python_client_reads_the_device(self):
        # So the device is a Protocol 3 device for the reference as well, not only for the code it tests.
        stop, state = threading.Event(), State(0, 2.0)
        with Device('--fragment', 20, '--stale-every', 5) as device:
            args = RunConfig(port=device.path, profile='fast', baud=460800, rate=0, warmup_rate=0, threshold=2.0, timeout=.5,
                             boot_wait=0, board_profile=1, protocol='3', history=None, device_seed=7, log='off', quiet=True,
                             target_us=9000, terminal='tape', run_dir=self.directory, data_plane='python')
            worker = transport.SerialWorker(state, args, stop)
            worker.start()
            limit = time.monotonic() + 30
            while state.total < 200 and time.monotonic() < limit:
                time.sleep(.01)
            stop.set()
            worker.join(10)
            report = device.report()
        self.assertGreaterEqual(state.total, 200)
        self.assertEqual((state.errors.get('crc_errors', 0), report['wrong_settings']), (0, 0))
        self.assertGreater(state.errors['stale_replies'], 0)


if __name__ == '__main__':
    unittest.main()
