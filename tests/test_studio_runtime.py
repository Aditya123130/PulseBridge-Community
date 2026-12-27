"""Studio session control, bounded snapshots and exploratory comparisons (V8.5 A7)."""
from pathlib import Path
from types import SimpleNamespace
import json
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from pi import CaptureConfig, CaptureReader, Client, ClientConfig, session_engines
from pi import studio_experiment, studio_runtime
from pi.errors import ConnectionError, InvalidStateError, SampleTimeout, ShutdownError
from pi.sdk_models import Sample
from pi.studio_models import StudioError
from pi.studio_runtime import StudioRuntime, _Command

NATIVE = session_engines()['native']
FAST = dict(profile='fast', rate=400)


def sample(index, latency=100.0):
    return Sample(index, index, index, 'AB', 'SYM', .5, 'SYNTHETIC', 'software_fixture', latency, 1, 2, 3, 9, 1)


def reading(samples=0, *, session='one', epoch=1, native=False, **changes):
    counters = dict(requests=samples, samples=samples)
    current = dict(epoch=epoch, **counters) if native else dict(epoch=epoch, counters=dict(counters, crc_errors=0))
    return dict(dict(session_id=session, generation=1, phase='open', failure=None, connected=True, data_plane='python',
                     last_sample_age_ns=None if native else 5, queue=dict(queued=1, dropped=2),
                     epochs=dict(epochs=epoch, current=current), timing=None, capture=None), **changes)


class FakeCapture:
    engine = 'python'

    def __init__(self, config):
        self.config = config.for_engine('python')
        self.outcome = dict(offered=3, written=3, rejected=0, failed=0, state='complete', complete=True, synced=False, writer_alive=False, primary_error=None,
                            shutdown_error=None, cleanup_error=None)

    def stop(self, timeout):
        return SimpleNamespace(**self.outcome)

    def progress(self):
        return dict(written=3)

    def stage_timing(self):
        return None

    wake_counters = progress


def recorded(view):
    """Records the recording took. The session total also counts those that came before it started."""
    return ((view['recording'].get('detail') or {}).get('progress') or {}).get('admitted') or 0


class FakeClient:
    """A client whose every answer the test decides."""

    def __init__(self, config=None, *, engine='python'):
        self.config, self.engine = config or ClientConfig(backend='simulator'), engine
        self.status = SimpleNamespace(state='closed')
        self.raw, self.rows, self.closes = reading(), [], 0
        self.open_error = self.close_error = self.read_error = self.capture = None
        self.gate, self.entered = None, threading.Event()
        self.timing_reads = []

    def open(self, timeout):
        self.entered.set()
        if self.gate is not None:
            self.gate.wait(10)
        if self.open_error:
            raise self.open_error
        self.status.state = 'open'

    def close(self, timeout):
        self.closes += 1
        if self.gate is not None:
            self.gate.set()
        if self.close_error:
            raise self.close_error
        self.status.state = 'closed'

    def _runtime_snapshot(self, timing=True):
        self.timing_reads.append(timing)
        if isinstance(self.raw, Exception):
            raise self.raw
        if timing:
            return self.raw
        capture = self.raw.get('capture')
        return {**self.raw, 'timing': None, 'capture': capture and {**capture, 'stage_timing': None}}

    def read_samples(self, count, timeout):
        if self.read_error:
            raise self.read_error
        rows, self.rows = self.rows[:count], self.rows[count:]
        if not rows:
            raise SampleTimeout('none')
        return rows

    def start_capture(self, path, *, config, engine):
        if isinstance(self.capture, Exception):
            raise self.capture
        self.capture = FakeCapture(config)
        return self.capture


class RuntimeCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def runtime(self, *clients, period=60, **options):
        """A started runtime; with clients, each connect takes the next one."""
        waiting = list(clients)

        def factory(config, engine):
            client = waiting.pop(0)
            client.config, client.engine = config, engine
            return client
        if clients:
            options['client_factory'] = factory
        runtime = StudioRuntime(self.root, launch=dict(FAST), period=period, **options).start()
        self.addCleanup(runtime.close, 10)
        return runtime

    def finish(self, runtime, seconds=20):
        deadline = time.monotonic() + seconds
        while runtime.view()['command'] is not None:
            self.assertLess(time.monotonic(), deadline, 'the command did not end')
            time.sleep(.005)
        return runtime.view()['commands'][-1]

    def run_command(self, runtime, action, **values):
        answer = runtime.submit(action, action, values)
        self.assertEqual((answer['pending'], answer['command']['state']), (True, 'pending'))
        command = self.finish(runtime)
        return command['error'] or command['state']

    def refused(self, code, call, *arguments):
        with self.assertRaises(StudioError) as caught:
            call(*arguments)
        self.assertEqual(caught.exception.code, code)
        return caught.exception.status


class SessionControlTests(RuntimeCase):
    def test_nothing_is_invented_before_the_first_session(self):
        view = StudioRuntime(self.root).view()
        self.assertEqual((view['mode'], view['session']['state'], view['session']['engine']), ('none', 'disconnected', None))
        self.assertEqual(view['telemetry'], dict(unavailable=dict(all='no_session')))
        self.assertIsNone(view['recording'])
        self.assertIsNone(view['history'][-1]['rate'])
        self.assertIsNone(view['history'][-1]['samples'])

    def test_a_whole_session_on_each_engine_records_what_it_reports(self):
        for engine in ('python', 'native') if NATIVE else ('python',):
            with self.subTest(engine=engine):
                listed = []
                runtime = self.runtime(period=.05, on_recording=lambda: listed.append(1))
                self.assertEqual(self.run_command(runtime, 'connect', engine=engine), 'accepted')
                self.assertEqual(self.run_command(runtime, 'record_start', engine='python' if engine == 'python'
                                                  else 'auto', fsync=True), 'accepted')
                deadline = time.monotonic() + 10
                view = runtime.view()  # A rate needs two readings.
                while (recorded(view) < 40 or not view['history'][-1]['rate']) and time.monotonic() < deadline:
                    time.sleep(.02)
                    view = runtime.view()
                self.assertEqual((view['mode'], view['session']['state'], view['session']['engine']),
                                 ('simulation', 'open', engine))
                self.assertEqual((view['recording']['state'], view['recording']['engine']), ('recording', engine))
                self.assertGreater(view['history'][-1]['rate'], 0)
                self.assertEqual(self.run_command(runtime, 'record_stop'), 'accepted')
                recording = runtime.view()['recording']
                self.assertEqual((recording['state'], recording['complete'], recording['synced'], listed),
                                 ('complete', True, True, [1]))
                summary = CaptureReader(self.root / recording['name']).verify()
                progress = recording['detail']['progress']
                self.assertEqual((summary.records, progress['durable']), (progress['written'], progress['written']))
                self.assertEqual((progress['offered'], progress['failed'], progress['discarded']), (progress['written'], 0, 0))
                self.assertGreaterEqual(summary.records, 40)
                self.assertEqual(self.run_command(runtime, 'disconnect'), 'accepted')
                self.assertEqual((runtime.view()['mode'], runtime.view()['session']['state']), ('none', 'closed'))

    def test_one_command_at_a_time_and_a_blocked_one_blocks_no_page(self):
        client = FakeClient()
        client.gate = threading.Event()
        runtime = self.runtime(client, FakeClient())
        runtime.submit('first', 'connect', {})
        self.assertTrue(client.entered.wait(5))
        started = time.monotonic()
        view = runtime.view()
        self.assertLess(time.monotonic() - started, 1)
        self.assertEqual((view['session']['state'], view['command']['request_id']), ('connecting', 'first'))
        self.assertEqual(self.refused('session_already_open', runtime.submit, 'second', 'connect', {}), 409)
        self.assertEqual(self.refused('session_not_open', runtime.submit, 'second', 'record_start', {}), 409)
        client.gate.set()
        self.assertEqual(self.finish(runtime)['state'], 'accepted')

    def test_a_request_that_waited_for_another_connect_opens_no_second_session(self):
        first, second = FakeClient(), FakeClient()
        runtime = self.runtime(first, second)
        real, checked, go_on = runtime._require, threading.Event(), threading.Event()

        def late(states):  # This page passes the first check, then the other page connects.
            real(states)
            if threading.current_thread() is page:
                checked.set()
                go_on.wait(10)
        page = threading.Thread(target=lambda: runtime.submit('late', 'connect', {}))
        with patch.object(runtime, '_require', late):
            page.start()
            self.assertTrue(checked.wait(5))
            self.assertEqual(self.run_command(runtime, 'connect'), 'accepted')
            go_on.set()
            page.join(10)
            self.assertEqual(self.finish(runtime)['error'], 'session_already_open')
        self.assertEqual(sorted(client.status.state for client in (first, second)), ['closed', 'open'])

    def test_connect_can_be_cancelled_and_then_repeated(self):
        client = FakeClient()
        client.gate = threading.Event()
        runtime = self.runtime(client, FakeClient())
        self.assertEqual(self.refused('nothing_to_cancel', runtime.cancel, {}), 409)
        runtime.submit('first', 'connect', {})
        self.assertTrue(client.entered.wait(5))
        runtime.cancel({})
        self.assertEqual(self.finish(runtime)['error'], 'cancelled')
        view = runtime.view()
        self.assertEqual((view['session']['state'], view['session']['cancelled'], view['mode']), ('failed', True, 'none'))
        self.assertEqual(client.status.state, 'closed')
        self.assertEqual(self.run_command(runtime, 'connect'), 'accepted')

    def test_failures_are_words_without_paths_or_ports(self):
        cases = ((ConnectionError('/dev/secret'), 'connection_failed'), (InvalidStateError('x'), 'invalid_state'),
                 (OSError('/home/secret'), 'file_error'), (RuntimeError('secret'), 'internal_error'))
        for failure, code in cases:
            client = FakeClient()
            client.open_error = failure
            runtime = self.runtime(client)
            self.assertEqual(self.run_command(runtime, 'connect'), code)
            view = runtime.view()
            self.assertEqual((view['session']['state'], view['session']['error']), ('failed', code))
            self.assertEqual((view['problems'][-1]['area'], view['problems'][-1]['code']), ('connect', code))
            self.assertNotIn('secret', json.dumps(view))

    def test_a_failed_clean_up_forbids_a_new_session_until_it_succeeds(self):
        client = FakeClient()
        client.open_error, client.close_error = ConnectionError('no'), ShutdownError('worker alive')
        runtime = self.runtime(client, FakeClient())
        self.assertEqual(self.run_command(runtime, 'connect'), 'connection_failed')
        self.assertEqual(runtime.view()['session']['state'], 'cleanup_incomplete')
        self.refused('session_already_open', runtime.submit, 'x', 'connect', {})
        client.status.state = 'closing'
        self.assertEqual(self.run_command(runtime, 'disconnect'), 'cleanup_incomplete')
        self.assertFalse(runtime.close(5))
        client.close_error = None
        self.assertTrue(runtime.close(5))
        self.assertEqual(client.status.state, 'closed')

    def test_a_request_is_checked_before_anything_is_opened(self):
        runtime = self.runtime()
        with patch.object(Client, 'open', side_effect=AssertionError('opened')):
            for values, code in ((dict(other=1), 'unknown_arguments'), (dict(engine='hybrid'), 'invalid_engine'),
                                 (dict(engine=1), 'invalid_engine'), (dict(engine=None), 'invalid_engine'),
                                 (dict(backend='tcp'), 'invalid_backend'),
                                 (dict(backend='serial', port='/etc/passwd'), 'port_not_listed'),
                                 (dict(port=['auto']), 'port_not_listed'), (dict(rate=2001), 'invalid_configuration'),
                                 (dict(rate='100'), 'invalid_configuration'), (dict(rate=True), 'invalid_configuration'),
                                 (dict(rate=float('nan')), 'invalid_configuration'),
                                 (dict(profile='warp'), 'invalid_configuration'), (dict(profile=[]), 'invalid_configuration'),
                                 (dict(timeout=9), 'invalid_configuration'), ([], 'unknown_arguments')):
                with self.subTest(values=values):
                    self.refused(code, runtime.submit, 'x', 'connect', values)
        self.assertEqual(runtime.view()['commands'], [])

    def test_an_engine_is_used_as_asked_or_refused(self):
        runtime = self.runtime()
        with patch.object(studio_runtime, 'session_engines', return_value=dict(native_unavailable='not_installed')):
            self.assertEqual(self.refused('native_engine_unavailable', runtime.submit, 'x', 'connect',
                                          dict(engine='native')), 409)
        with patch.object(studio_experiment, 'session_engines', return_value=dict(native_unavailable='not_installed')):
            self.refused('native_engine_unavailable', runtime.submit, 'x', 'experiment_run', dict(preset='engines'))
        self.assertEqual(runtime.view()['session']['state'], 'disconnected')

    @unittest.skipUnless(NATIVE, 'the native runtime is not installed')
    def test_the_native_engine_gets_one_rate_and_no_text_protocol(self):
        runtime = StudioRuntime(self.root, launch=dict(engine='native', profile='demo', rate=None))
        config = runtime.configuration({}).config
        self.assertEqual(config.rate, config.warmup_rate)
        self.refused('invalid_configuration', runtime.configuration, dict(profile='compat'))
        config = StudioRuntime(self.root, launch=dict(profile='compat', rate=None)).configuration({}).config
        self.assertEqual(config, ClientConfig(backend='simulator', boot_wait=0))

    def test_only_listed_ports_are_offered_and_accepted(self):
        runtime = StudioRuntime(self.root, launch=dict(backend='serial', port='/dev/given', profile='fast'))
        with patch.object(Client, 'devices', return_value=(SimpleNamespace(port='/dev/found'),)):
            options = runtime.options({})
            self.assertEqual(options['ports'], ['auto', '/dev/found', '/dev/given'])
            self.assertEqual(options['engines']['native'], NATIVE)
            for port in options['ports']:
                self.assertEqual(runtime.configuration(dict(port=port)).config.port, port)
            self.refused('port_not_listed', runtime.configuration, dict(port='/dev/other'))
        with patch.object(Client, 'devices', side_effect=OSError('no')):
            self.assertEqual(runtime.options({})['ports'], ['auto', '/dev/given'])
        self.refused('unknown_arguments', runtime.options, dict(path='/'))

    def test_a_client_of_another_program_is_only_watched(self):
        client = FakeClient()
        client.status.state, client.rows = 'open', [sample(1)]
        runtime = StudioRuntime(client=client)
        for action in studio_runtime.COMMAND_ACTIONS:
            self.assertEqual(self.refused('session_owned_elsewhere', runtime.submit, 'x', action, {}), 409)
        view = runtime.view()
        self.assertEqual((view['controllable'], view['session']['state'], view['records_total']), (False, 'open', 0))
        self.assertEqual(view['session']['options'], client.config.as_dict())
        self.assertEqual(len(client.rows), 1)
        self.assertTrue(runtime.close())
        self.assertEqual((client.closes, client.status.state), (0, 'open'))

    def test_a_closed_runtime_accepts_nothing_and_never_starts_again(self):
        runtime = self.runtime(FakeClient(), FakeClient())
        self.refused('runtime_already_started', runtime.start)
        self.run_command(runtime, 'connect')
        self.assertTrue(runtime.close(5))
        self.assertTrue(runtime.close(5))
        self.assertEqual(runtime.view()['session']['state'], 'closed')
        self.refused('runtime_closed', runtime.submit, 'x', 'connect', {})
        self.refused('runtime_already_started', runtime.start)

    def test_closing_stops_a_connect_in_progress(self):
        client = FakeClient()
        client.gate = threading.Event()
        runtime = self.runtime(client)
        runtime.submit('x', 'connect', {})
        self.assertTrue(client.entered.wait(5))
        self.assertTrue(runtime.close(5))
        self.assertEqual((client.status.state, runtime.view()['commands'][-1]['error']), ('closed', 'cancelled'))

    def test_a_command_that_does_not_end_is_reported_as_not_closed(self):
        client = FakeClient()
        client.gate, client.close_error = SimpleNamespace(wait=threading.Event().wait, set=lambda: None), None
        release = threading.Event()
        client.gate.wait = lambda seconds: release.wait(10)
        runtime = self.runtime(client)
        runtime.submit('x', 'connect', {})
        self.assertTrue(client.entered.wait(5))
        self.assertFalse(runtime.close(.05))
        release.set()
        self.assertTrue(runtime.close(5))


class RecordingTests(RuntimeCase):
    def connected(self):
        client = FakeClient()
        runtime = self.runtime(client)
        self.run_command(runtime, 'connect')
        return client, runtime

    def test_options_are_checked_and_no_name_or_path_is_accepted(self):
        _, runtime = self.connected()
        for values, code in ((dict(name='x'), 'unknown_arguments'), (dict(path='/tmp/x'), 'unknown_arguments'),
                             (dict(engine='c'), 'invalid_engine'), (dict(policy='fast'), 'invalid_policy'),
                             (dict(limit_mib=0), 'invalid_limit_mib'), (dict(limit_mib=257), 'invalid_limit_mib'),
                             (dict(limit_mib=True), 'invalid_limit_mib'), (dict(fsync=1), 'invalid_recording_options'),
                             (dict(batch_records=0), 'invalid_recording_options')):
            with self.subTest(values=values):
                self.refused(code, runtime.submit, 'x', 'record_start', values)
        self.assertEqual(self.refused('no_recording', runtime.submit, 'x', 'record_stop', {}), 409)
        without = StudioRuntime(client_factory=lambda config, engine: FakeClient())
        self.refused('recording_unavailable', without.submit, 'x', 'record_start', {})

    def test_the_options_reach_the_recording_and_the_answer_says_what_is_used(self):
        client, runtime = self.connected()
        self.assertEqual(self.run_command(runtime, 'record_start', policy='immediate', fsync=True, limit_mib=2), 'accepted')
        self.assertEqual((client.capture.config.wake_policy, client.capture.config.fsync, client.capture.config.max_file_bytes),
                         ('immediate', True, 2 << 20))
        recording = runtime.view()['recording']
        self.assertEqual((recording['policy'], recording['durability']), ('immediate', 'synced when stopped'))
        self.assertRegex(recording['name'], r'^studio-\d{8}-\d{6}-[0-9a-f]{8}\.jsonl$')
        self.assertNotIn(str(self.root), json.dumps(runtime.view()))
        self.refused('recording_active', runtime.submit, 'x', 'record_start', {})

    def test_a_start_failure_leaves_the_session_open(self):
        client, runtime = self.connected()
        client.capture = OSError('/home/secret full')
        self.assertEqual(self.run_command(runtime, 'record_start'), 'file_error')
        view = runtime.view()
        self.assertEqual((view['session']['state'], view['recording']['state'], view['recording']['error']),
                         ('open', 'failed', 'file_error'))
        client.capture = None
        self.assertEqual(self.run_command(runtime, 'record_start'), 'accepted')

    def test_a_writer_failure_is_shown_while_it_records_and_when_it_stops(self):
        client, runtime = self.connected()
        self.run_command(runtime, 'record_start')
        client.raw = reading(4, capture=dict(state='failed', primary_error='write_failed', progress=dict(pending=0)))
        runtime.sample()
        runtime.sample()
        view = runtime.view()
        self.assertEqual((view['recording']['state'], view['recording']['error'], view['session']['state']),
                         ('failed', 'recording_failed', 'open'))
        self.assertEqual([item['area'] for item in view['problems']], ['recording'])
        client.capture.outcome.update(state='failed', complete=False, primary_error='write_failed')
        self.assertEqual(self.run_command(runtime, 'record_stop'), 'recording_failed')
        recording = runtime.view()['recording']
        self.assertEqual((recording['final'], recording['complete'], recording['error']), (True, False, 'write_failed'))

    def test_a_writer_that_does_not_end_stays_owned(self):
        client, runtime = self.connected()
        self.run_command(runtime, 'record_start')
        client.capture.outcome['writer_alive'] = True
        self.assertEqual(self.run_command(runtime, 'record_stop'), 'writer_still_running')
        self.assertEqual(self.run_command(runtime, 'disconnect'), 'writer_still_running')
        self.assertEqual(runtime.view()['session']['state'], 'cleanup_incomplete')
        client.capture.outcome['writer_alive'] = False
        self.assertEqual(self.run_command(runtime, 'disconnect'), 'accepted')
        self.assertEqual(runtime.view()['recording']['state'], 'complete')

    def test_a_full_capture_list_does_not_fail_the_recording(self):
        def full():
            raise StudioError('catalog_limit')
        client = FakeClient()
        runtime = self.runtime(client, on_recording=full)
        self.run_command(runtime, 'connect')
        self.run_command(runtime, 'record_start')
        self.assertEqual(self.run_command(runtime, 'record_stop'), 'accepted')
        self.assertEqual(runtime.view()['problems'][-1]['code'], 'catalog_limit')

    def test_closing_studio_completes_the_recording(self):
        runtime = self.runtime()
        self.run_command(runtime, 'connect')
        self.run_command(runtime, 'record_start')
        deadline = time.monotonic() + 10
        while not recorded(runtime.view()) and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertTrue(runtime.close(10))
        name = runtime.view()['recording']['name']
        self.assertGreater(CaptureReader(self.root / name).verify().records, 0)

    def test_only_connects_and_experiments_can_be_cancelled(self):
        client, runtime = self.connected()
        entered, release = threading.Event(), threading.Event()

        def slow(path, *, config, engine):
            entered.set()
            release.wait(10)
            return FakeCapture(config)
        client.start_capture = slow
        runtime.submit('x', 'record_start', {})
        self.assertTrue(entered.wait(5))
        self.assertEqual(self.refused('runtime_busy', runtime.submit, 'y', 'disconnect', {}), 409)
        self.assertEqual(self.refused('not_cancellable', runtime.cancel, {}), 409)
        release.set()
        self.assertEqual(self.finish(runtime)['state'], 'accepted')


class SnapshotTests(RuntimeCase):
    def watched(self):
        client = FakeClient()
        runtime = self.runtime(client, period=60)
        self.run_command(runtime, 'connect')
        return client, runtime

    def test_the_median_of_an_even_and_an_odd_number_of_records(self):
        client, runtime = self.watched()
        for latencies, median, highest in (((40., 10., 30., 20.), 25., 40.), ((30., 10., 20.), 20., 30.), ((7.,), 7., 7.), ((), None, None)):
            client.rows = [sample(index, latency) for index, latency in enumerate(latencies, 1)]
            runtime.sample()
            values = runtime._points[-1].values
            self.assertEqual((values['latency_median_us'], values['latency_max_us']), (median, highest))

    def test_records_are_bounded_and_every_missed_one_is_counted(self):
        client, runtime = self.watched()
        client.rows = [sample(index) for index in range(1, 1001)]
        start = runtime.view()['records_total']
        for _ in range(8):
            runtime.sample()
        view = runtime.view(0, 10)
        self.assertEqual((view['records_total'] - start, len(runtime._records)), (1000, studio_runtime.RECORDS))
        self.assertEqual(len(view['records']), studio_runtime.RECORDS_PAGE)
        self.assertEqual(view['records'][-1]['number'], view['records_total'])
        self.assertEqual(view['records_lost'], 1000 - 10 - 100)
        self.assertEqual(runtime.view(0, 990)['records_lost'], 0)
        self.assertEqual([row['number'] for row in runtime.view(0, 995)['records']], [996, 997, 998, 999, 1000])
        self.assertEqual(runtime.view(0, 1000)['records'], [])
        self.assertEqual(runtime.view(0, 5000)['records_lost'], 0)
        # A page without a table asks for no records. That is no loss, and the total goes on.
        without = runtime.view(0, None)
        self.assertEqual((without['records'], without['records_lost'], without['records_total']),
                         ([], 0, runtime.view()['records_total']))
        with self.assertRaisesRegex(StudioError, 'invalid_cursor'):
            runtime.view(None, 0)

    def test_a_slow_page_loses_history_and_another_page_does_not(self):
        client, runtime = self.watched()
        runtime.sample()
        first = runtime.view()['sequence']
        for number in range(studio_runtime.HISTORY + 5):
            client.raw = reading(number)
            runtime.sample()
            fast = runtime.view(runtime.view()['sequence'] - 1)
            self.assertEqual((len(fast['history']), fast['history_lost']), (1, 0))
        slow = runtime.view(first)
        self.assertEqual((slow['history_lost'], len(slow['history']), slow['history_more']),
                         (5, studio_runtime.HISTORY_PAGE, True))
        self.assertEqual(len(runtime._points), studio_runtime.HISTORY)
        after = slow['history'][-1]['number']
        self.assertEqual(runtime.view(after)['history'][0]['number'], after + 1)

    def test_readings_are_rare_while_no_page_looks_and_the_first_look_gets_a_new_one(self):
        runtime = self.runtime(FakeClient(), period=.05)
        self.run_command(runtime, 'connect')
        time.sleep(studio_runtime.IDLE_AFTER * .05 + .3)  # Nobody asks: the sampler slows down.
        before = runtime._number
        time.sleep(1)
        self.assertIn(runtime._number - before, range(2, 7))  # 20 at the full pace.
        with runtime._reading:  # Stuck in a reading: the page gets an old answer, and at once.
            time.sleep(.3)
            started = time.monotonic()
            self.assertTrue(runtime.view()['stale'])
            self.assertLess(time.monotonic() - started, .2)
        time.sleep(.12)
        self.assertLess(runtime.view()['age_ns'], 50_000_000)
        before = runtime._number
        for _ in range(20):
            runtime.view()
            time.sleep(.05)
        self.assertGreater(runtime._number - before, 10)

    def test_a_page_takes_a_reading_itself_only_when_the_sampler_is_late(self):
        now = [10_000_000_000]
        runtime = StudioRuntime(client=FakeClient(), clock=lambda: now[0], period=1)
        runtime._threads = [SimpleNamespace(is_alive=lambda: True)]
        runtime.view()  # This page shows the time distributions, so every reading has them.
        runtime.sample()
        now[0] += 1_900_000_000
        self.assertEqual(runtime.view()['age_ns'], 1_900_000_000)
        self.assertEqual(runtime._asked_ns, now[0])  # This keeps the sampler at its full pace.
        now[0] += 100_000_000
        self.assertEqual(runtime.view()['age_ns'], 0)

    def test_a_rate_never_spans_two_sessions_epochs_or_a_counter_that_went_back(self):
        now = [1_000_000_000]
        client = FakeClient()
        runtime = StudioRuntime(client=client, clock=lambda: now[0])
        rates = []
        for raw in (reading(10), reading(110), reading(5, epoch=2), reading(55, epoch=2), reading(50, epoch=2),
                    reading(70, session='two'), reading(80, session='two', native=True), RuntimeError('no'), reading(90)):
            client.raw = raw
            runtime.sample()
            rates.append(runtime.view()['history'][-1]['rate'])
            now[0] += 2_000_000_000
        self.assertEqual(rates, [None, 50.0, None, 25.0, None, None, 5.0, None, None])

    def test_missing_values_are_missing_with_a_reason(self):
        client, runtime = self.watched()
        client.raw = reading(7, native=True)
        runtime.sample()
        telemetry = runtime.view()['telemetry']
        self.assertEqual(telemetry['counters'], dict(requests=7, samples=7))
        self.assertIsNone(telemetry['last_sample_age_ns'])
        self.assertEqual(telemetry['unavailable'], dict(error_counters='not_reported_by_engine', timing='not_measured',
                                                        last_sample_age_ns='not_reported_by_engine'))
        client.raw = reading(0, last_sample_age_ns=None)
        runtime.sample()
        self.assertEqual(runtime.view()['telemetry']['unavailable']['last_sample_age_ns'], 'no_sample_yet')
        client.raw = RuntimeError('secret')
        runtime.sample()
        view = runtime.view()
        self.assertEqual(view['telemetry'], dict(unavailable=dict(all='snapshot_failed')))
        self.assertEqual((view['history'][-1]['samples'], view['history'][-1]['queued']), (None, None))

    def test_acquisition_that_stops_by_itself_is_a_failed_session_reported_once(self):
        client, runtime = self.watched()
        client.raw, client.read_error = reading(7, failure='OSError'), InvalidStateError('over')
        runtime.sample()
        runtime.sample()
        view = runtime.view()
        self.assertEqual((view['session']['state'], view['session']['error']), ('failed', 'acquisition_stopped'))
        self.assertEqual([item['code'] for item in view['problems']], ['acquisition_stopped'])
        client.read_error = RuntimeError('secret')
        runtime.sample()
        self.assertEqual(runtime.view()['problems'][-1]['area'], 'records')

    def test_a_new_session_never_shows_the_reading_of_the_one_before(self):
        first, second = FakeClient(), FakeClient()
        first.raw = reading(700, failure='ConnectionError', connected=False)
        second.raw = reading(3, session='two')
        runtime = self.runtime(first, second)  # No reading by itself during this test.
        self.assertEqual(self.run_command(runtime, 'connect'), 'accepted')
        runtime.sample()
        self.assertEqual(runtime.view()['session']['state'], 'failed')
        self.assertEqual(self.run_command(runtime, 'disconnect'), 'accepted')
        self.assertEqual(self.run_command(runtime, 'connect'), 'accepted')
        view = runtime.view()
        self.assertEqual((view['session']['state'], view['session']['error'], view['session']['session_id']),
                         ('open', None, None))
        self.assertEqual(view['telemetry'], dict(unavailable=dict(all='not_sampled')))
        self.assertIsNotNone(view['resources'])
        runtime.sample()
        self.assertEqual(runtime.view()['telemetry']['counters']['samples'], 3)

    def test_a_link_that_is_lost_and_comes_back_is_shown_and_noted_once(self):
        client = FakeClient()
        runtime = self.runtime(client)
        self.assertEqual(self.run_command(runtime, 'connect'), 'accepted')
        client.raw = reading(5, connected=False)
        runtime.sample()
        runtime.sample()
        view = runtime.view()
        self.assertEqual((view['session']['state'], view['session']['error']), ('open', 'link_lost'))
        self.assertEqual([item['code'] for item in view['problems']], ['link_lost'])
        client.raw = reading(6)
        runtime.sample()
        self.assertIsNone(runtime.view()['session']['error'])
        client.raw = reading(6, phase='opening', connected=False)  # Not connected yet is not lost.
        runtime.sample()
        self.assertIsNone(runtime.view()['session']['error'])

    def test_age_says_when_a_reading_is_stale(self):
        now = [10_000_000_000]
        runtime = StudioRuntime(client=FakeClient(), clock=lambda: now[0], period=1)
        runtime._threads = [SimpleNamespace(is_alive=lambda: True)]
        with runtime._reading:
            views = []
            page = threading.Thread(target=lambda: views.append(runtime.view()), daemon=True)
            page.start()
            page.join(5)
            self.assertFalse(page.is_alive(), 'the page waits for a reading that is stuck')
            self.assertTrue(views[0]['stale'])
        runtime.sample()
        runtime._reading.acquire()  # The sampler is stuck inside a reading.
        self.addCleanup(runtime._reading.release)
        for seconds, stale in ((3, False), (1, True)):
            now[0] += seconds * 1_000_000_000
            self.assertEqual(runtime.view()['stale'], stale)
        self.assertEqual(runtime.view()['age_ns'], 4_000_000_000)

    def test_a_view_is_detached_and_its_place_is_checked(self):
        _, runtime = self.watched()
        runtime.view()['problems'].append('changed')
        runtime.view()['session']['state'] = 'changed'
        self.assertEqual((runtime.view()['problems'], runtime.view()['session']['state']), ([], 'open'))
        for place in (-1, 1 << 53, True, '1', None):
            self.refused('invalid_cursor', runtime.view, place)
            if place is not None:  # None asks for no records.
                self.refused('invalid_cursor', runtime.view, 0, place)

    def test_logs_of_commands_and_problems_stay_bounded(self):
        clients = [FakeClient() for _ in range(70)]
        for client in clients:
            client.open_error = ConnectionError('no')
        runtime = self.runtime(*clients)
        for _ in clients:
            self.run_command(runtime, 'connect')
        view = runtime.view()
        self.assertEqual((len(view['commands']), len(view['problems']), view['problems_total']), (16, 64, 70))

    def test_empty_histogram_buckets_are_not_sent(self):
        client, runtime = self.watched()
        stage = dict(count=2, buckets=[0, 0, 2] + [0] * 62)
        client.capture = None
        self.run_command(runtime, 'record_start')
        client.raw = reading(4, capture=dict(state='recording', primary_error=None, progress=dict(pending=0),
                                             stage_timing=dict(enabled=True, stages=dict(write=stage))))
        runtime.sample()
        self.assertEqual(runtime.view()['recording']['detail']['stage_timing']['stages']['write'],
                         dict(count=2, buckets=[[2, 2]]))
        self.assertEqual(len(stage['buckets']), 65)

    def test_time_distributions_are_read_only_while_a_page_shows_them(self):
        now = [10_000_000_000]
        stage = dict(count=2, buckets=[0, 0, 2])
        client = FakeClient()
        client.raw = reading(4, timing=dict(every=1, stages=dict(host=stage)),
                             capture=dict(state='recording', primary_error=None, progress=dict(pending=3),
                                          stage_timing=dict(enabled=True, sync_ns=7, stages=dict(write=stage))))
        runtime = StudioRuntime(client=client, clock=lambda: now[0], period=1)
        runtime._threads = [SimpleNamespace(is_alive=lambda: True)]
        runtime._session.capture, runtime._session.recording = object(), dict(final=False)
        runtime.sample()
        without = runtime.view(timing=False)
        self.assertEqual((without['telemetry']['timing'], without['telemetry']['unavailable']['timing']),
                         (None, 'not_requested'))
        self.assertEqual((without['telemetry']['counters']['samples'], without['recording']['detail']['progress'],
                          without['recording']['detail']['stage_timing']), (4, dict(pending=3), None))
        # The first page that shows them gets a new reading at once, and the others still get none.
        full = runtime.view()
        self.assertEqual((full['sequence'], full['telemetry']['timing']['stages']['host']), (2, stage))
        self.assertNotIn('timing', full['telemetry']['unavailable'])
        self.assertEqual(full['recording']['detail']['stage_timing']['stages']['write']['buckets'], [[2, 2]])
        self.assertEqual(runtime.view()['sequence'], 2)
        without = runtime.view(timing=False)
        self.assertEqual((without['telemetry']['timing'], without['recording']['detail']['stage_timing']),
                         (None, dict(enabled=True, sync_ns=7, stages={})))
        now[0] += 3_000_000_000
        runtime.sample()
        now[0] += 1
        runtime.sample()
        self.assertEqual(client.timing_reads, [False, True, True, False])
        # What a finished recording measured is kept, whoever looks.
        runtime._session.capture = None
        runtime._session.recording = dict(final=True, detail=dict(stage_timing=dict(sync_ns=7, stages=dict(write=stage))))
        self.assertEqual(runtime.view(timing=False)['recording']['detail']['stage_timing'], dict(sync_ns=7, stages={}))
        self.assertEqual(runtime.view()['recording']['detail']['stage_timing']['stages'], dict(write=stage))
        client.raw = reading(5, timing=None)
        runtime.sample()
        self.assertEqual(runtime.view()['telemetry']['unavailable']['timing'], 'not_measured')

    def test_memory_is_unavailable_where_the_system_does_not_tell(self):
        with patch('os.open', side_effect=OSError('no')):
            cpu, resident = studio_runtime.process_resources()
        self.assertGreater(cpu, 0)
        self.assertIsNone(resident)

    @unittest.skipUnless(Path('/proc/self/fd').is_dir(), 'only Linux lists the open files')
    def test_reading_the_memory_leaves_no_file_open(self):
        closed = []
        with patch('os.close', side_effect=lambda number, close=os.close: (closed.append(number), close(number))):
            self.assertGreater(studio_runtime.process_resources()[1], 0)
        self.assertEqual(len(closed), 1)


class ExperimentTests(RuntimeCase):
    def test_pairs_run_both_arms_and_only_ratios_inside_a_pair_are_reported(self):
        runtime = self.runtime()
        self.refused('no_experiment', runtime.experiment_result, {})
        self.assertEqual(self.run_command(runtime, 'experiment_run', pairs=3, seconds=.5, rate=400,
                                          engine='native' if NATIVE else 'python'), 'accepted')
        result = runtime.experiment_result({})
        self.assertEqual((result['state'], len(result['runs']), result['kind']), ('complete', 6, 'exploratory'))
        for pair in range(1, 4):
            runs = [run for run in result['runs'] if run['pair'] == pair]
            self.assertEqual((sorted(run['arm'] for run in runs), [run['position'] for run in runs]), ([0, 1], [1, 2]))
            plain, recorded = sorted(runs, key=lambda run: run['arm'])
            self.assertIsNone(plain['recording'])
            self.assertEqual((recorded['recording']['written'], recorded['recording']['complete']),
                             (recorded['recording']['offered'], True))
            self.assertAlmostEqual(result['summary']['cpu_us_per_record']['ratios'][pair - 1],
                                   recorded['cpu_us_per_record'] / plain['cpu_us_per_record'], 3)
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertNotRegex(json.dumps(result).lower(), r'"(pass|fail|verdict|accepted)"')
        self.assertEqual(runtime.view()['experiment'], dict(preset='recording', state='complete', runs_done=6, runs_planned=6))

    def test_an_experiment_can_be_cancelled_and_keeps_its_finished_runs(self):
        runtime = self.runtime()
        runtime.submit('x', 'experiment_run', dict(pairs=20, seconds=.5, rate=400))
        deadline = time.monotonic() + 10
        while runtime.view()['experiment']['runs_done'] < 1 and time.monotonic() < deadline:
            time.sleep(.01)
        started = time.monotonic()
        runtime.cancel({})
        self.assertEqual(self.finish(runtime)['error'], 'cancelled')
        self.assertLess(time.monotonic() - started, 3)
        result = runtime.experiment_result({})
        self.assertEqual(result['state'], 'cancelled')
        self.assertLess(len(result['runs']), 40)

    def test_a_cancel_that_comes_as_the_experiment_ends_does_nothing(self):
        runtime = self.runtime()
        command = _Command('late', 'experiment_run', None, ())  # The control thread has just let go of it.
        runtime._interrupt(command)
        self.assertTrue(command.cancelled)

    def test_a_failed_run_ends_the_experiment_and_gives_no_ratio(self):
        for change in (dict(open_error=ConnectionError('no')), dict(close_error=ShutdownError('no'))):
            client = FakeClient()
            for name, value in change.items():
                setattr(client, name, value)
            runtime = self.runtime(client)
            self.assertEqual(self.run_command(runtime, 'experiment_run'), 'experiment_run_failed')
            result = runtime.experiment_result({})
            self.assertEqual((result['state'], len(result['runs'])), ('failed', 1))
            self.assertIsNotNone(result['runs'][0]['error'])
            self.assertEqual({item['median_ratio'] for item in result['summary'].values()}, {None})

    def test_an_unexpected_error_is_never_a_complete_experiment(self):
        def broken(config, engine):
            raise RuntimeError('no')
        runtime = self.runtime(client_factory=broken)
        self.assertEqual(self.run_command(runtime, 'experiment_run'), 'internal_error')
        self.assertEqual(runtime.view()['experiment']['state'], 'failed')
        waiting = studio_experiment.Experiment({}, broken)
        waiting.abandon()
        self.assertEqual(waiting.progress()['state'], 'failed')

    def test_options_are_bounded(self):
        for values, code in ((dict(pairs=2), 'invalid_pairs'), (dict(pairs=21), 'invalid_pairs'),
                             (dict(pairs=3.0), 'invalid_pairs'), (dict(seconds=4), 'invalid_seconds'),
                             (dict(seconds=float('inf')), 'invalid_seconds'), (dict(rate=-1), 'invalid_rate'),
                             (dict(rate='1'), 'invalid_rate'), (dict(preset='all'), 'invalid_preset'),
                             (dict(engine='auto'), 'invalid_preset'), (dict(file='x'), 'unknown_arguments')):
            with self.subTest(values=values):
                self.refused(code, studio_experiment.Experiment, values, FakeClient)

    def test_a_percentile_needs_enough_samples(self):
        self.assertIsNone(studio_experiment._percentile(list(range(99)), .99, 100))
        self.assertEqual(studio_experiment._percentile(list(range(1, 101)), .99, 100), 99)

    def test_no_experiment_while_a_session_is_open(self):
        runtime = self.runtime(FakeClient())
        self.run_command(runtime, 'connect')
        self.refused('session_already_open', runtime.submit, 'x', 'experiment_run', {})
        self.assertIsNone(runtime.view()['experiment'])


if __name__ == '__main__':
    unittest.main()
