"""One contract for both session engines, and what only the native one must do."""
import contextlib
import gc
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from pi import (CaptureConfig, CaptureError, CaptureReader, Client, ClientConfig, ConfigurationError, ConnectionError,
                EventTimeout, InvalidStateError, Sample, SampleTimeout, session_engines)
from pi import _runtime_native as binding
from pi._capture_native import EngineUnavailable
from pi.native_session import NativeSession, RuntimeCapture
from pi.observability import EventSubscription
from pi.session import SampleBuffer

ROOT = Path(__file__).resolve().parents[1]
NATIVE = session_engines()['native']
if not NATIVE and os.environ.get('PB_TEST_REQUIRE_NATIVE') == '1':
    raise RuntimeError('This run must test the native session engine, but it is not installed: '
                       f'{session_engines()["native_unavailable"]}; run python native/build.py --package')
ENGINES = ('python', 'native') if NATIVE else ('python',)


def config(**values):
    return ClientConfig(**{'backend': 'simulator', 'profile': 'fast', **values})


def each_engine(test):
    def run(self):
        for engine in ENGINES:
            with self.subTest(engine=engine):
                test(self, engine)
    run.__name__, run.__doc__ = test.__name__, test.__doc__
    return run


def records(path):
    with contextlib.closing(CaptureReader(path).records()) as rows:
        return [row for row in rows if row.kind == 'sample']


class SampleContractTests(unittest.TestCase):
    @each_engine
    def test_samples_are_complete_ordered_and_valid(self, engine):
        with Client(config(), engine=engine, sample_capacity=4096) as client:
            self.assertEqual(client.engine, engine)
            samples = [client.read_sample() for _ in range(20)]
            while len(samples) < 200:
                samples += client.read_samples(50, 1)
        self.assertEqual([s.index for s in samples], list(range(1, len(samples) + 1)))
        for sample in samples:
            Sample(**vars(sample))  # The public constructor's checks hold for every engine.
            self.assertLessEqual(sample.request_started_ns, sample.received_ns)
            self.assertLessEqual(sample.received_ns, sample.classified_ns)
            self.assertEqual((sample.source, sample.source_kind, sample.generation), ('SYNTHETIC', 'software_fixture', 1))

    @unittest.skipUnless(NATIVE, 'native runtime not built')
    def test_both_engines_decode_the_same_device_stream(self):
        streams = []
        for engine in ENGINES:
            with Client(config(), engine=engine, sample_capacity=4096) as client:
                rows = []
                while len(rows) < 150:
                    rows += client.read_samples(150 - len(rows), 1)
            streams.append([(s.index, s.request_id, s.sequence, s.boot_id, s.symbol, s.movement_pct) for s in rows])
        self.assertEqual(*streams)

    @each_engine
    def test_bulk_read_limits(self, engine):
        with Client(config(rate=20, warmup_rate=20), engine=engine, sample_capacity=8) as client:
            for bad in (dict(max_count=0), dict(max_count=1.0), dict(max_count=True), dict(max_count=65537),
                        dict(max_count=2, min_count=3), dict(max_count=20, min_count=9), dict(min_count=0),
                        dict(timeout=-1), dict(timeout=float('nan')), dict(timeout=float('inf'))):
                with self.subTest(**bad), self.assertRaises(ValueError):
                    client.read_samples(**bad)
            self.assertEqual(len(client.read_samples(4, 2, min_count=4)), 4)
            while True:  # Empty the queue without waiting.
                try:
                    client.read_samples(8, 0)
                except SampleTimeout:
                    break
            begin = time.monotonic()
            partial = client.read_samples(8, .2, min_count=8)  # 20 a second: about 4, and 8 need 400 ms.
            self.assertLess(time.monotonic() - begin, 1)
            self.assertTrue(1 <= len(partial) < 8, len(partial))

    @each_engine
    def test_overflow_drops_the_newest_and_is_counted(self, engine):
        with Client(config(), engine=engine, sample_capacity=4) as client:
            deadline = time.monotonic() + 5
            while client.metrics().dropped < 5 and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertEqual([s.index for s in client.read_samples(4, 1)], [1, 2, 3, 4])
            events = client.events()
            kinds = [events.get(0).kind for _ in range(5)]
        self.assertEqual(kinds.count('queue_overflow'), 1)
        m = client.metrics()
        self.assertGreaterEqual(m.dropped, 5)
        self.assertEqual(m.accepted, m.delivered + m.dropped + m.discarded + m.queued)
        self.assertEqual(m.queued, 0)
        self.assertGreaterEqual(m.requests, m.accepted)

    @each_engine
    def test_concurrent_readers_share_the_stream_without_loss_or_duplicates(self, engine):
        seen, lock = [], threading.Lock()
        with Client(config(), engine=engine, sample_capacity=4096) as client:
            def read(bulk):
                mine = []
                while len(mine) < 100:
                    rows = client.read_samples(16, 1) if bulk else [client.read_sample(1)]
                    self.assertEqual([r.index for r in rows], sorted(r.index for r in rows))
                    mine += rows
                with lock:
                    seen.extend(r.index for r in mine)
            threads = [threading.Thread(target=read, args=(n % 2,)) for n in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(20)
            rest = []
            client_rows = client.metrics().queued
            if client_rows:
                rest = [s.index for s in client.read_samples(4096, 0)]
        everything = sorted(seen + rest)
        self.assertGreaterEqual(len(seen), 400)
        self.assertEqual(everything, list(range(1, len(everything) + 1)))


class SampleBufferTests(unittest.TestCase):
    def test_a_row_reaches_the_reader_it_is_enough_for(self):
        """The reader that waits for more was first in line for the wake-up."""
        buffer, got = SampleBuffer(8), []

        def wait_for(count):
            deadline = time.monotonic() + 5
            while len(buffer._condition._waiters) < count and time.monotonic() < deadline:
                time.sleep(.001)
        readers = [threading.Thread(target=lambda: got.append(('many', len(buffer.get_many(8, 3, 20))))),
                   threading.Thread(target=lambda: got.append(('one', buffer.get(20)['index'])))]
        for number, reader in enumerate(readers, 1):
            reader.start()
            wait_for(number)
        buffer.push({'index': 1})
        readers[1].join(5)
        self.assertEqual(got, [('one', 1)])
        for index in (2, 3, 4):
            buffer.push({'index': index})
        readers[0].join(5)
        self.assertEqual(got, [('one', 1), ('many', 3)])


class LifecycleContractTests(unittest.TestCase):
    @each_engine
    def test_closed_client(self, engine):
        client = Client(config(), engine=engine)
        self.assertEqual((client.status.state, client.status.generation), ('closed', 0))
        self.assertEqual(client.metrics().accepted, 0)
        self.assertEqual(client.observability().health, 'stopped')
        for call in (client.read_sample, client.read_samples, lambda: client.start_capture('unused')):
            with self.assertRaises(InvalidStateError):
                call()
        client.close()
        with client:
            with self.assertRaises(InvalidStateError):
                client.open()
            client.read_sample()
            self.assertTrue(client.status.connected)
            self.assertEqual(client.observability().health, 'active')
        client.close()
        self.assertEqual((client.status.state, client.status.connected), ('closed', False))
        with self.assertRaises(InvalidStateError):
            client.read_sample()

    @each_engine
    def test_sessions_can_be_repeated(self, engine):
        client, identities = Client(config(), engine=engine), set()
        for generation in range(1, 6):
            with client:
                self.assertEqual(client.read_sample().generation, generation)
                self.assertEqual(client.read_sample().index, 2)
                identities.add(client.observability().session_id)
        self.assertEqual(len(identities), 5)
        self.assertIsNone(client.failure)

    @each_engine
    def test_close_ends_a_waiting_read(self, engine):
        client = Client(config(rate=1, warmup_rate=1), engine=engine).open()
        client.read_sample(3)
        result = []

        def read():
            try:
                client.read_samples(8, 30, min_count=8)
            except InvalidStateError as error:
                result.append(error)
        thread = threading.Thread(target=read)
        thread.start()
        time.sleep(.1)
        begin = time.monotonic()
        client.close()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertLess(time.monotonic() - begin, 3)
        self.assertEqual(len(result), 1)

    @each_engine
    def test_events_describe_the_session(self, engine):
        client = Client(config(), engine=engine).open()
        events, kinds = client.events(), []
        client.close()
        while True:
            try:
                kinds.append((events.get(0).kind, ))
            except (EventTimeout, InvalidStateError):
                break
        self.assertEqual([k for k, in kinds], ['session_starting', 'transport_opening', 'transport_opened',
                                               'session_active', 'session_stopping', 'session_stopped'])

    @each_engine
    def test_events_before_the_stop_come_before_it(self, engine):
        client = Client(config(), engine=engine, sample_capacity=2).open()
        events, seen = client.events(), []
        deadline = time.monotonic() + 5
        while not client.metrics().dropped and time.monotonic() < deadline:
            time.sleep(.005)
        client.close()
        with contextlib.suppress(EventTimeout, InvalidStateError):
            while True:
                seen.append(events.get(0))
        kinds = [event.kind for event in seen]
        self.assertLess(kinds.index('queue_overflow'), kinds.index('session_stopping'))
        times = [event.logical_ns for event in seen]
        self.assertEqual(times, sorted(times))


class CaptureContractTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name)

    @each_engine
    def test_captures_start_and_stop_during_acquisition(self, engine):
        with Client(config(), engine=engine, sample_capacity=4096) as client:
            client.read_sample()
            for number in (1, 2):
                path = self.path / f'{engine}-{number}'
                handle = client.start_capture(path)
                self.assertTrue(handle.engine == 'native' or engine == 'python')
                with self.assertRaises(InvalidStateError):
                    client.start_capture(self.path / 'second')
                self.assertFalse((self.path / 'second').exists())
                time.sleep(.1)
                status = handle.stop()
                self.assertEqual(status.state, 'complete')
                rows = records(path)
                self.assertEqual(len(rows), status.written - 1)  # One lifecycle record opens the file.
                self.assertGreater(len(rows), 5)
                indexes = [row.payload['index'] for row in rows]
                self.assertEqual(indexes, list(range(indexes[0], indexes[0] + len(rows))))
                self.assertEqual(status.session_id, client.observability().session_id)
                if number == 1:
                    first = handle, status
            # The first handle still reports the first capture.
            self.assertEqual(first[0].status(), first[1])
            self.assertEqual(first[0].progress()['written'], first[1].written)
            self.assertGreater(client.read_sample().index, 0)

    @each_engine
    def test_close_cancels_the_capture(self, engine):
        client = Client(config(), engine=engine).open()
        handle = client.start_capture(self.path / engine)
        time.sleep(.05)
        client.close()
        status = handle.status()
        self.assertIn(status.state, ('cancelled', 'complete'))
        self.assertFalse(status.writer_alive)
        self.assertEqual(status.admitted, status.written + status.failed + status.discarded)
        self.assertIsNone(client.failure)

    @each_engine
    def test_an_existing_file_is_never_replaced(self, engine):
        path = self.path / engine
        path.write_text('mine')
        with Client(config(), engine=engine) as client:
            with self.assertRaises(FileExistsError):
                client.start_capture(path)
            client.read_sample()
            self.assertEqual(client.start_capture(self.path / (engine + '-2')).stop().state, 'complete')
        self.assertEqual(path.read_text(), 'mine')

    @each_engine
    def test_a_failed_capture_does_not_end_the_session(self, engine):
        small = CaptureConfig(max_record_bytes=1024, max_file_bytes=32768 + 1024)
        with Client(config(), engine=engine, sample_capacity=4096) as client:
            handle = client.start_capture(self.path / engine, config=small)
            deadline = time.monotonic() + 10
            while handle.status().writer_alive and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertEqual((handle.status().state, handle.status().primary_error), ('failed', 'file_limit'))
            before = client.metrics().accepted
            time.sleep(.1)
            self.assertGreater(client.metrics().accepted, before)
            self.assertIsNone(client.failure)


@unittest.skipUnless(NATIVE, 'native runtime not built')
class NativeEngineTests(unittest.TestCase):
    def test_unsupported_requests_are_refused_before_anything_opens(self):
        cases = (
            (dict(profile='compat'), {}, 'text protocol'),
            (dict(rate=100, warmup_rate=50), {}, 'one rate'),
            (dict(backend='serial', port='/dev/null', boot_wait=3), {}, 'boot_wait'),
            ({}, dict(transport_factory=lambda: self.fail('opened')), 'custom transport'),
            (dict(rate=1e-4, warmup_rate=1e-4), {}, 'an hour'),
            (dict(backend='serial', port='replay.log', boot_wait=0), {}, 'below /dev/'),
            (dict(backend='serial', port='/dev/', boot_wait=0), {}, 'below /dev/'),
            (dict(backend='serial', port='/dev/' + 'x' * 4091, boot_wait=0), {}, 'below /dev/'),
            (dict(backend='serial', port='/dev/tty\0', boot_wait=0), {}, 'below /dev/'),
        )
        for values, options, text in cases:
            with self.subTest(text), self.assertRaisesRegex(ConfigurationError, text):
                Client(config(**values), engine='native', **options)
        for engine in ('auto', 'c++', None, 1):
            with self.subTest(engine=engine), self.assertRaises(ConfigurationError):
                Client(config(), engine=engine)

    def test_a_missing_library_is_an_error_and_never_a_fallback(self):
        for reason in ('not_installed', 'incompatible', 'load_failed', 'unsupported_platform'):
            with mock.patch.object(binding, 'installed', lambda reason=reason: (None, reason)):
                with self.assertRaisesRegex(ConfigurationError, reason):
                    Client(config(), engine='native')
                self.assertEqual(session_engines()['native_unavailable'], reason)
                Client(config())

    def test_library_checks(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'lib.so'
            for content, reason in ((None, 'not_installed'), (b'', 'load_failed'), (b'text', 'load_failed'),
                                    (binding.LIBRARY.read_bytes()[:9000], 'load_failed')):
                if content is not None:
                    path.write_bytes(content)
                with self.subTest(reason=reason), self.assertRaisesRegex(EngineUnavailable, reason):
                    binding.load(path)
        for attribute, value in (('__version__', '0.0.0'), ('ABI_VERSION', 2), ('_REQUIRED', 1 << 40)):
            with self.subTest(attribute), mock.patch.object(binding, attribute, value):
                with self.assertRaisesRegex(EngineUnavailable, 'incompatible'):
                    binding.load(binding.LIBRARY)

    def test_the_python_capture_engine_is_refused(self):
        with Client(config(), engine='native') as client, tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(CaptureError):
                client.start_capture(Path(directory) / 'x', engine='python')
            self.assertEqual(os.listdir(directory), [])

    def test_unknown_values_are_named_and_not_zero(self):
        with Client(config(), engine='native') as client:
            client.read_sample()
            o = client.observability()
        self.assertNotIn('frames_tx', o.counters)
        for name in ('counter.frames_tx', 'timing.parser', 'timing.read', 'timing.queue_residence',
                     'last_activity_age_ns', 'rolling_rates'):
            self.assertIn(name, o.availability)
        timing = o.timings['request_classification']
        self.assertGreater(timing.lifetime_count, 0)
        self.assertIsNone(timing.p99_ns)
        self.assertIsNone(client._runtime_snapshot()['queue']['refused'])
        self.assertLess(client._runtime_snapshot()['timing']['exchange']['max_ns'], 10**9)
        full, counters = client._runtime_snapshot(), client._runtime_snapshot(timing=False)
        self.assertEqual((set(counters), counters['timing']), (set(full), None))
        self.assertEqual(set(counters['epochs']['current']), set(full['epochs']['current']))

    def test_the_time_distributions_of_a_recording_are_read_only_on_request(self):
        for engine in ('native', 'python'):
            with self.subTest(engine=engine), tempfile.TemporaryDirectory() as directory, \
                    Client(config(), engine=engine) as client:
                handle = client.start_capture(Path(directory) / 'x')
                client.read_samples(5, timeout=5)
                full, counters = client._runtime_snapshot(), client._runtime_snapshot(timing=False)
                self.assertIsNotNone(full['timing'])
                self.assertIsNotNone(full['capture']['stage_timing'])
                self.assertIsNotNone(full['capture']['wake'])
                self.assertEqual((counters['timing'], counters['capture']['stage_timing'], counters['capture']['wake']),
                                 (None, None, None))
                self.assertEqual(set(counters['capture']), set(full['capture']))
                self.assertGreaterEqual(counters['capture']['progress']['written'], full['capture']['progress']['written'])
                self.assertEqual(handle.stop().state, 'complete')

    def test_capabilities_name_the_engine(self):
        values = Client(config(), engine='native').capabilities().details
        self.assertEqual((values['engine'], values['profiles']), ('native', ('demo', 'fast', 'turbo')))
        self.assertIn('live_capture', values['native_capabilities'])
        self.assertNotIn('engine', Client(config()).capabilities().details)

    def test_queue_age_is_an_age(self):
        with Client(config(rate=100, warmup_rate=100), engine='native') as client:
            time.sleep(.2)
            self.assertTrue(5e7 < client._runtime_snapshot()['queue']['oldest_age_ns'] < 5e9)

    def test_a_forked_child_cannot_use_the_session(self):
        with Client(config(), engine='native') as client:
            client.read_sample()
            child = os.fork()
            if not child:
                code = 1
                try:
                    try:
                        client.read_sample()
                    except InvalidStateError:
                        code = 0
                finally:
                    os._exit(code)
            self.assertEqual(os.waitpid(child, 0)[1], 0)
            client.read_sample()

    def test_an_abandoned_client_ends_its_session(self):
        def threads():
            return sum(Path(f'/proc/self/task/{t}/comm').read_text().startswith('pb-') for t in os.listdir('/proc/self/task'))
        before = threads()
        client = Client(config(), engine='native').open()
        self.assertGreater(threads(), before)
        del client
        gc.collect()
        self.assertEqual(threads(), before)

    def run_child(self, code, interrupt=False):
        # sigaction in the child: a background shell starts processes with SIGINT ignored.
        child = subprocess.Popen([sys.executable, '-c', 'import signal; signal.signal(signal.SIGINT, signal.default_int_handler)\n'
                                  'from pi import *\nimport time, threading\n' + code], cwd=ROOT, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True)
        with child:
            if interrupt:
                self.assertEqual(child.stdout.readline(), 'ready\n')
                time.sleep(.3)
                child.send_signal(signal.SIGINT)
            begin = time.monotonic()
            out, errors = child.communicate(timeout=20)
        return child.returncode, out, errors, time.monotonic() - begin

    def test_ctrl_c_ends_a_waiting_read(self):
        code, out, errors, seconds = self.run_child(
            "c = Client(ClientConfig(backend='simulator', profile='fast', rate=1, warmup_rate=1), engine='native').open()\n"
            "c.read_sample(3); print('ready', flush=True)\n"
            "try:\n    c.read_samples(8, 60, min_count=8)\nexcept KeyboardInterrupt:\n"
            "    print(c.status.state, [s.index for s in c.read_samples(8, 3)][:1]); c.close(); print(c.status.state)\n", True)
        self.assertEqual((code, errors), (0, ''))
        self.assertRegex(out, r'^open \[2\]\nclosed\n$')
        self.assertLess(seconds, 5)

    def test_samples_taken_before_an_interrupt_go_to_the_next_reader(self):
        with Client(config(rate=100, warmup_rate=100), engine='native') as client:
            runtime, reads = client._native._runtime, []
            library = runtime._library

            def read(*arguments):  # Ctrl-C arrives when the native call has just stored a sample.
                reads.append(library.read(*arguments[:4], 1, *arguments[5:]))
                raise KeyboardInterrupt
            runtime._library = mock.Mock(wraps=library, read=read)
            with self.assertRaises(KeyboardInterrupt):
                client.read_samples(8, 5, min_count=8)
            runtime._library = library
            self.assertEqual(reads, [0])
            self.assertEqual([client.read_sample(2).index for _ in range(12)], list(range(1, 13)))

    def test_samples_interrupted_while_they_become_objects_go_to_the_next_reader(self):
        with Client(config(rate=100, warmup_rate=100), engine='native') as client:
            runtime, calls = client._native._runtime, []

            def build(*arguments, real=binding._build_samples):
                calls.append(1)
                if len(calls) == 1:
                    raise KeyboardInterrupt
                return real(*arguments)
            with mock.patch.object(binding, '_build_samples', build), self.assertRaises(KeyboardInterrupt):
                client.read_samples(8, 5, min_count=8)
            self.assertEqual(len(runtime._stored), 8)
            self.assertEqual([client.read_sample(2).index for _ in range(12)], list(range(1, 13)))

    def test_ctrl_c_while_a_capture_starts_leaves_none_running(self):
        def interrupted_call(runtime, capture, start=binding.Runtime.capture_start):
            assert start(runtime, capture) == 0
            raise KeyboardInterrupt

        def interrupted_return(handle, *arguments, make=RuntimeCapture.__init__, **options):
            make(handle, *arguments, **options)
            raise KeyboardInterrupt
        with tempfile.TemporaryDirectory() as directory, Client(config(), engine='native') as client:
            first = client.start_capture(Path(directory) / 'first')
            first.stop()
            for owner, name, call in ((binding.Runtime, 'capture_start', interrupted_call),
                                      (RuntimeCapture, '__init__', interrupted_return)):
                with self.subTest(name):
                    with mock.patch.object(owner, name, call), self.assertRaises(KeyboardInterrupt):
                        client.start_capture(Path(directory) / name)
                    self.assertFalse(client._native._runtime.capture_status().writer_alive)
                    after = client.start_capture(Path(directory) / (name + '-after'))
                    self.assertEqual((after.stop().state, first.status().state), ('complete', 'complete'))

    def test_two_event_consumers_never_time_out_early(self):
        with Client(config(), engine='native') as client:
            events, calls = client.events(), []

            def get(subscription, timeout, real=EventSubscription.get):
                calls.append(timeout)
                if len(calls) == 1:  # The other consumer took the event in between.
                    raise EventTimeout('taken')
                return real(subscription, timeout)
            with mock.patch.object(EventSubscription, 'get', get):
                self.assertEqual(events.get().kind, 'session_starting')
            self.assertEqual(len(calls), 2)

    def test_the_queue_is_never_above_its_high_water(self):
        def slow(runtime, observe=binding.Runtime.observe):
            result = observe(runtime)
            time.sleep(.05)  # Time for the queue to grow.
            return result
        with Client(config(), engine='native', sample_capacity=65536) as client:
            time.sleep(.05)
            with mock.patch.object(binding.Runtime, 'observe', slow):
                queue, values = client._runtime_snapshot()['queue'], client.observability().queue
        self.assertGreater(queue['queued'], 0)
        self.assertLessEqual(queue['queued'], queue['high_water'])
        self.assertLessEqual(values.occupancy, values.high_water)

    def test_a_read_waits_for_its_minimum_although_a_sample_is_queued(self):
        with Client(config(rate=10, warmup_rate=10), engine='native') as client:
            deadline = time.monotonic() + 5
            while not client.metrics().queued and time.monotonic() < deadline:
                time.sleep(.001)
            self.assertEqual(len(client.read_samples(4, 5, min_count=4)), 4)

    def test_samples_left_by_a_session_that_ended_itself_are_discarded_by_close(self):
        make = NativeSession._native_config

        def leaving(session, *arguments):
            result = make(session, *arguments)
            result.synthetic.disconnect_after = 6
            return result
        with mock.patch.object(NativeSession, '_native_config', leaving):
            client = Client(config(), engine='native').open()
        deadline = time.monotonic() + 5
        while client._native._runtime.status().state != binding.TERMINAL and time.monotonic() < deadline:
            time.sleep(.005)
        before = client.metrics()
        client.close()
        m = client.metrics()
        self.assertGreater(before.queued, 0)
        self.assertEqual((m.queued, m.discarded, m.accepted), (0, before.queued, before.queued))

    def test_exit_without_close(self):
        code, out, errors, seconds = self.run_child(
            "c = Client(ClientConfig(backend='simulator', profile='fast'), engine='native').open()\n"
            "threading.Thread(target=lambda: [c.read_sample() for _ in iter(int, 1)], daemon=True).start()\n"
            "time.sleep(.2); print('end')\n")
        self.assertEqual((code, out, errors), (0, 'end\n', ''))
        self.assertLess(seconds, 5)

    def test_a_daemon_reader_is_silent_while_the_process_ends(self):
        code, out, errors, _ = self.run_child(
            "from pi import _runtime_native as binding\n"
            "c = Client(ClientConfig(backend='simulator', profile='fast'), engine='native').open()\n"
            "t = threading.Thread(target=lambda: [c.read_sample() for _ in iter(int, 1)], daemon=True); t.start()\n"
            "time.sleep(.2); binding._end_sessions(); time.sleep(.3); print(t.is_alive())\n"
            "try:\n    [c.read_sample() for _ in iter(int, 1)]\nexcept InvalidStateError:\n    print('ended')\n")
        self.assertEqual((code, out, errors), (0, 'True\nended\n', ''))

    def test_the_cause_is_known_when_the_reads_end(self):
        """The capture may still be on its way to the disk then, so there is no outcome yet."""
        names = {8: 'link_lost', 2: 'cancel'}
        for reason, failed in ((8, True), (2, False)):
            status = mock.Mock(state=binding.FINALIZING, outcome=0, reason=reason, os_error=0)
            runtime = mock.Mock(status=lambda status=status: status, label=lambda _, code: names[code])
            failure = NativeSession._runtime_failure(runtime)
            self.assertEqual(failure is not None, failed)
        self.assertIsInstance(NativeSession._runtime_failure(mock.Mock(
            status=lambda: mock.Mock(outcome=0, reason=8, os_error=5), label=lambda *_: 'link_lost')), ConnectionError)

    def test_failed_start_reports_the_cause(self):
        master, slave = os.openpty()
        try:
            client = Client(ClientConfig(port=os.ttyname(slave), profile='fast', timeout=.05), engine='native')
            begin = time.monotonic()
            with self.assertRaises(ConnectionError):
                client.open(.5)  # The deadline passes during the handshake.
            self.assertLess(time.monotonic() - begin, 5)
            self.assertEqual(client.status.state, 'closed')
            with self.assertRaises(ConnectionError):
                client.open(10)
            self.assertIn('handshake_failed', str(client.failure))
            self.assertEqual(client.observability().health, 'failed')
        finally:
            os.close(master)
            os.close(slave)


@unittest.skipUnless(NATIVE, 'native runtime not built')
class SerialEngineTests(unittest.TestCase):
    """Both engines on the same pseudo-terminal device, tests/native/pty_device."""

    def setUp(self):
        from tests.test_serial_native import Device
        self.Device = Device
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)

    def client(self, device, engine, **values):
        return Client(ClientConfig(**{'port': device.path, 'profile': 'fast', 'boot_wait': 0, **values}), engine=engine,
                      sample_capacity=4096)

    def test_a_noisy_device_looks_the_same_to_both_engines(self):
        seen, written = {}, {}
        for engine in ENGINES:
            with self.Device('--noise-every', 3, '--duplicate-every', 4, '--stale-every', 5, '--fragment', 11,
                             '--skip-sequence-every', 100) as device, self.client(device, engine) as client:
                capture, rows = client.start_capture(self.path / engine), []
                while len(rows) < 600:
                    rows += client.read_samples(600 - len(rows), 5)
                self.assertEqual(capture.stop().state, 'complete')
                o, m = client.observability(), client.metrics()
                self.assertTrue(CaptureReader(self.path / engine).verify().complete)
                captured = records(self.path / engine)
            # The Python engine calls every serial port physical_usb; the runtime looks at the device.
            kind = 'software_fixture' if engine == 'native' else 'physical_usb'
            self.assertEqual({row.payload['source_kind'] for row in captured} | {s.source_kind for s in rows}, {kind})
            self.assertEqual((o.health, o.source_kind, m.reconnects, m.dropped), ('active', kind, 0, 0))
            self.assertGreaterEqual(o.counters['stale_replies'], 120)
            self.assertGreaterEqual(o.counters['sequence_gaps'], 5)
            self.assertGreaterEqual(m.errors, 120)
            self.assertEqual((o.counters['transport_failures'], o.counters['timeouts']), (0, 0))
            # Everything but the clocks, the session's random numbers and the label above.
            own = {'nonce', 'boot_id', 'source_kind', 'latency_us'}
            seen[engine] = [{key: value for key, value in vars(sample).items() if key not in own and
                             not key.endswith(('_ns', '_us'))} for sample in rows]
            stored = ('request_id', 'sequence', 'symbol', 'movement_micro_pct')
            written[engine] = {row.payload['index']: [row.payload[key] for key in stored] for row in captured}
        self.assertEqual(seen['python'], seen['native'])
        both = sorted(written['python'].keys() & written['native'].keys())
        self.assertGreater(len(both), 400)
        self.assertEqual([written['python'][n] for n in both], [written['native'][n] for n in both])

    def test_a_lost_link_ends_the_native_session_with_its_cause(self):
        with self.Device('--hangup-after', 20) as device:
            # Paced, so that the capture has begun long before the device leaves.
            client = self.client(device, 'native', rate=50, warmup_rate=50).open()
            capture = client.start_capture(self.path / 'lost')
            events, rows = client.events(), []
            with self.assertRaises(InvalidStateError):
                while True:
                    rows += client.read_samples(8, 2)
            # Every sample from before the loss is delivered; then the state says why it ended.
            self.assertEqual([s.index for s in rows], list(range(1, 21)))
            self.assertEqual(list(client.samples(1)), [])
            self.assertIsInstance(client.failure, ConnectionError)
            self.assertIn('link_lost', client.status.fatal_error)
            self.assertFalse(client.status.connected)
            o, m = client.observability(), client.metrics()
            self.assertEqual((o.health, o.health_evidence['link'], m.reconnects), ('failed', 'HARDWARE DISCONNECTED', 0))
            self.assertEqual((o.counters['disconnections'], o.counters['transport_failures']), (1, 1))
            with self.assertRaises(InvalidStateError):
                client.start_capture(self.path / 'late')
            self.assertFalse((self.path / 'late').exists())
            self.assertTrue(capture.stop(timeout=30).complete)  # Close would cancel a writer that is not done yet.
            client.close()
            kinds = []
            with contextlib.suppress(EventTimeout, InvalidStateError):
                while True:
                    kinds.append(events.get(0).kind)
        self.assertEqual(kinds.count('transport_failure'), 1)
        self.assertEqual(kinds.count('worker_failure'), 1)
        self.assertEqual(capture.status().state, 'complete')
        self.assertTrue(CaptureReader(self.path / 'lost').verify().integrity_verified)
        self.assertIsInstance(client.failure, ConnectionError)  # Still known after close.

    def test_ports_that_cannot_be_opened(self):
        with self.Device('--board', 3) as device:
            for port, board, text in (('/dev/pb-missing', 1, 'No such file'), ('/dev/null', 1, 'open_failed'),
                                      (device.path, 2, 'handshake_failed')):
                client = Client(ClientConfig(port=port, profile='fast', board_profile=board), engine='native')
                with self.subTest(port=port), self.assertRaises(ConnectionError):
                    client.open(10)
                self.assertIn(text, str(client.failure))
                self.assertEqual((client.status.state, client.observability().health), ('closed', 'failed'))

    def test_one_client_reopens_the_same_device(self):
        with self.Device() as device:
            client = self.client(device, 'native')
            for generation in (1, 2):
                with client:
                    self.assertEqual((client.read_sample(5).index, client.status.generation), (1, generation))


if __name__ == '__main__':
    unittest.main()
