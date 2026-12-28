"""Studio's own sessions through the broker, the HTTP boundary and the launcher (V8.5 A7)."""
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace
import contextlib
import io
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from pi import CaptureReader, Client, ClientConfig, session_engines, studio
from pi.errors import ConnectionError
from pi.replay_source import ReplaySource
from pi.studio_broker import StudioBroker
from pi.studio_http import make_server
from pi.studio_models import StudioError
from pi.studio_runtime import StudioRuntime
from pi.studio_storage import MAX_ENTRIES, CaptureCatalog
from replay_fixtures import capture

TOKEN = 'operator-' + 'x' * 32


class BrokerCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.number = 0

    def open(self, clock=time.monotonic):
        self.runtime = StudioRuntime(self.root, launch=dict(profile='fast', rate=400), period=.05).start()
        self.broker = StudioBroker(None, self.root, runtime=self.runtime, clock=clock)
        self.addCleanup(self.broker.shutdown, 10)
        self.page = self.broker.open_session()['session_token']
        return self.broker

    def act(self, action, page=None, **arguments):
        self.number += 1
        return self.broker.act(page or self.page, f'r{self.number}', action, arguments)

    def done(self, action, **arguments):
        self.act(action, **arguments)
        deadline = time.monotonic() + 20
        while (view := self.broker.runtime_view(self.page))['command'] is not None:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.01)
        self.assertEqual(view['commands'][-1]['state'], 'accepted', view['commands'][-1])
        return view

    def refused(self, code, call, *arguments, **options):
        with self.assertRaises(StudioError) as caught:
            call(*arguments, **options)
        self.assertEqual(caught.exception.code, code)
        return caught.exception.status


class OwnSessionTests(BrokerCase):
    def test_connect_record_stop_and_open_the_new_recording(self):
        self.open()
        status = self.broker.status(self.page)
        self.assertEqual((status['acquisition'], status['acquisition_error'], status['captures']), (None, 'no_session', []))
        self.assertEqual((status['capabilities']['capture_creation'], status['capabilities']['live_control']), (True, True))
        self.done('connect')
        self.done('record_start')
        time.sleep(.1)
        name = self.done('record_stop')['recording']['name']
        status = self.broker.status(self.page)
        self.assertEqual([item['name'] for item in status['captures']], [name])
        self.assertIsNotNone(status['acquisition'])
        self.assertTrue(status['events']['items'])
        inspected = self.act('inspect', capture_id=status['captures'][0]['id'])['capture_inspection']
        self.assertEqual(inspected['state'], 'complete_verified')
        self.done('disconnect')
        self.assertEqual(self.broker.status(self.page)['acquisition_error'], 'no_session')

    def test_a_new_session_brings_new_events_and_no_old_findings(self):
        self.open()
        self.done('connect')
        self.broker.status(self.page)
        owner = self.broker._sessions[self.page]
        first, events, diagnostics = owner.source, owner.events, owner.live_diagnostics
        self.done('disconnect')
        self.broker.status(self.page)
        self.assertIs(owner.live_diagnostics, diagnostics)
        self.done('connect')
        self.broker.status(self.page)
        self.assertIsNot(owner.source, first)
        self.assertIsNot(owner.events, events)
        self.assertIsNot(owner.live_diagnostics, diagnostics)
        self.assertEqual(owner.events.status().closed, False)
        self.assertEqual(events.status().closed, True)

    @unittest.skipUnless(session_engines()['native'], 'native runtime not built')
    def test_a_device_that_vanishes_is_shown_and_its_recording_stays_readable(self):
        from tests.test_serial_native import Device
        from tests.test_studio_runtime import recorded
        for engine in ('python', 'native'):
            with self.subTest(engine=engine), Device() as device:
                self.runtime = StudioRuntime(self.root, period=.05, launch=dict(
                    backend='serial', port=device.path, engine=engine, profile='fast')).start()
                broker = self.broker = StudioBroker(None, self.root, runtime=self.runtime)
                self.addCleanup(broker.shutdown, 10)
                self.page = broker.open_session()['session_token']
                self.done('connect')
                self.done('record_start')
                deadline = time.monotonic() + 15
                while recorded(broker.runtime_view(self.page)) < 50:
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.01)
                device.__exit__(None, None, None)
                while (view := broker.runtime_view(self.page))['session']['connected'] is not False:
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.01)
                # The Python engine goes on trying; the native engine ends the session. Neither looks healthy.
                expected = dict(python=('open', 'link_lost'), native=('failed', 'acquisition_stopped'))[engine]
                self.assertEqual((view['session']['state'], view['session']['error']), expected)
                self.assertEqual([item['code'] for item in view['problems']], [expected[1]])
                self.done('record_stop')
                self.assertEqual(self.done('disconnect')['session']['state'], 'closed')
                self.assertEqual(broker.runtime_view(self.page)['session']['error'], None)
                name = broker.runtime_view(self.page)['recording']['name']
                self.assertGreaterEqual(len([1 for record in CaptureReader(self.root / name).records()
                                             if record.kind == 'sample']), 40)
                self.assertTrue(CaptureReader(self.root / name).verify().complete)

    def test_a_command_seen_twice_runs_once(self):
        self.open()
        with patch.object(self.runtime, 'submit', wraps=self.runtime.submit) as submit:
            first = self.broker.act(self.page, 'same', 'connect', {})
            self.assertEqual(self.broker.act(self.page, 'same', 'connect', {}), first)
            self.assertEqual(submit.call_count, 1)
            self.refused('request_id_conflict', self.broker.act, self.page, 'same', 'connect', dict(rate=1))

    def test_a_page_without_requests_left_can_still_stop_everything(self):
        self.open()
        self.done('connect')
        self.done('record_start')
        self.broker._sessions[self.page].requests.update(f'old{number}' for number in range(256))
        self.assertEqual(self.refused('request_budget_reopen_session', self.act, 'connect'), 429)
        self.refused('nothing_to_cancel', self.act, 'cancel_command')
        self.done('record_stop')
        self.done('disconnect')

    def test_a_page_that_leaves_does_not_end_the_session(self):
        self.open()
        self.done('connect')
        self.act('logout')
        self.broker.sweep()
        self.refused('session_unavailable', self.broker.runtime_view, self.page)
        self.page = self.broker.open_session()['session_token']
        self.assertEqual(self.broker.runtime_view(self.page)['session']['state'], 'open')

    def test_shutdown_is_incomplete_while_the_session_is(self):
        self.open()
        with patch.object(self.runtime, 'close', return_value=False):
            self.assertTrue(self.broker.shutdown(.2)['incomplete'])
        self.assertFalse(self.broker.shutdown(5)['incomplete'])

    def test_the_other_actions_reach_the_runtime(self):
        self.open()
        self.assertEqual(self.act('connect_options')['defaults']['rate'], 400)
        self.assertEqual(self.refused('no_experiment', self.act, 'experiment_result'), 404)


class PlaybackTests(BrokerCase):
    def setUp(self):
        super().setUp()
        capture(self.root / 'one.jsonl', (42, 42, 3_000_000_000))
        self.now = 100.0
        self.open(lambda: self.now)
        self.run = self.act('prepare', capture_id=self.broker.catalog.items()[0]['id'])['experiment']['id']
        deadline = time.monotonic() + 5
        while self.experiment()['state'] != 'ready':
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.01)

    def experiment(self):
        return self.broker.status(self.page)['experiment']['status']

    def later(self, seconds):
        self.now += seconds
        return self.broker.runtime_view(self.page)['playing']

    def test_the_clock_follows_the_page_and_reads_every_record(self):
        self.assertIsNone(self.later(1))
        self.act('play', experiment_id=self.run, speed=1)
        first = int(self.later(0)['logical_ns'])
        self.assertEqual(int(self.later(.5)['logical_ns']) - first, 500_000_000)
        self.assertEqual(self.experiment()['delivered'], 2)
        while self.later(1) is not None:
            pass
        status = self.experiment()
        self.assertEqual((status['complete'], status['delivered']), (True, status['eligible']))

    def test_a_page_that_was_away_does_not_jump_far(self):
        self.act('play', experiment_id=self.run, speed=4)
        before = self.broker._sessions[self.page].play['target']
        with patch.object(StudioBroker, '_read', return_value=[]):
            self.later(100)
        play = self.broker._sessions[self.page].play
        self.assertEqual(play['target'] - before, 20_000_000_000)
        self.assertFalse(play['behind'])

    def test_a_dense_recording_slows_playback_instead_of_skipping(self):
        self.act('play', experiment_id=self.run, speed=1)
        with patch.object(StudioBroker, '_read', return_value=[None] * 32):
            behind = self.later(1)
            self.assertTrue(behind['behind'])
            self.assertEqual(self.later(1)['logical_ns'], behind['logical_ns'])

    def test_a_dense_end_is_read_to_the_last_record(self):
        """The file can end while more records wait than one request reads."""
        for count in (31, 32, 33, 200, 586):
            with self.subTest(records=count):
                self.act('close', experiment_id=self.run)
                path = capture(self.root / f'dense-{count}.jsonl', tuple(42 + index for index in range(count)))
                self.broker.catalog.refresh()
                item, = (item for item in self.broker.catalog.items() if item['name'] == path.name)
                self.run = self.act('prepare', capture_id=item['id'])['experiment']['id']
                deadline = time.monotonic() + 10
                while self.experiment()['state'] != 'ready':
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.01)
                self.act('play', experiment_id=self.run, speed=16)
                while self.later(1) is not None:
                    self.assertLess(time.monotonic(), deadline)
                status = self.experiment()
                self.assertEqual((status['complete'], status['delivered']), (True, count))

    def test_every_other_control_stops_playback(self):
        self.act('play', experiment_id=self.run, speed=16)
        self.act('step', experiment_id=self.run)
        self.assertIsNone(self.later(1))
        self.act('play', experiment_id=self.run, speed=16)
        self.act('close', experiment_id=self.run)
        self.assertIsNone(self.later(1))

    def test_speed_and_state_are_checked(self):
        for speed in (0, 2, -1, True, '1', None):
            self.assertEqual(self.refused('invalid_speed', self.act, 'play', experiment_id=self.run, speed=speed), 422)
        self.refused('invalid_control_arguments', self.act, 'play', experiment_id=self.run)
        self.act('cancel', experiment_id=self.run)
        self.assertEqual(self.refused('invalid_transition', self.act, 'play', experiment_id=self.run, speed=1), 409)

    def test_a_page_can_look_while_a_replay_is_still_being_prepared(self):
        """A replay learns its source when it is ready. That is no change of the source."""
        for chosen in (None, dict(model='omit', seed=1)):
            with self.subTest(campaign=chosen):
                self.act('close', experiment_id=self.run)
                go_on, real = threading.Event(), ReplaySource._prepare

                def slow(source, *arguments):
                    go_on.wait(20)
                    return real(source, *arguments)

                with patch.object(ReplaySource, '_prepare', slow):
                    answer = self.act('prepare', capture_id=self.broker.catalog.items()[0]['id'], campaign=chosen)
                    self.run = answer['experiment']['id']
                    try:
                        self.assertTrue(answer['pending'])
                        self.assertEqual(self.experiment()['state'], 'preparing')
                    finally:
                        go_on.set()
                    deadline = time.monotonic() + 10
                    while self.experiment()['state'] != 'ready':
                        self.assertLess(time.monotonic(), deadline)
                        time.sleep(.01)
                self.assertEqual(self.broker.status(self.page)['diagnostics']['accounting']['experiment']['rejected'], 0)

    def test_a_replay_that_fails_while_it_plays_stops(self):
        self.act('play', experiment_id=self.run, speed=1)
        self.broker._sessions[self.page].experiment.cancel()
        self.assertIsNone(self.later(1))


class CatalogRefreshTests(BrokerCase):
    def test_new_files_appear_and_a_failure_keeps_the_old_list(self):
        catalog = CaptureCatalog(self.root)
        (self.root / 'a').touch()
        catalog.refresh()
        self.assertEqual([item['name'] for item in catalog.items()], ['a'])
        for number in range(MAX_ENTRIES):
            (self.root / str(number)).touch()
        self.refused('catalog_limit', catalog.refresh)
        self.assertEqual([item['name'] for item in catalog.items()], ['a'])
        with patch('pi.studio_storage.os.scandir', side_effect=OSError('/home/secret')):
            self.assertEqual(self.refused('capture_root_unavailable', catalog.refresh), 503)
        catalog.close()
        self.refused('catalog_closed', catalog.refresh)


class HTTPTests(BrokerCase):
    def setUp(self):
        super().setUp()
        self.open()
        self.server = make_server(self.broker, TOKEN)
        thread = threading.Thread(target=self.server.serve_forever, kwargs=dict(poll_interval=.02))
        thread.start()

        def stop():
            self.server.shutdown()
            thread.join(5)
            self.server.server_close()
        self.addCleanup(stop)

    def ask(self, path, body=None, **changes):
        headers = {'Authorization': 'Bearer ' + TOKEN, 'X-Studio-Session': self.page, 'Origin': self.server.base_url,
                   **changes}
        connection = HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        try:
            if body is None:
                connection.request('GET', '/api/studio/v1/' + path, headers={k: v for k, v in headers.items() if v})
            else:
                connection.request('POST', '/api/studio/v1/' + path, json.dumps(body),
                                   {'Content-Type': 'application/json', **headers})
            response = connection.getresponse()
            answer = json.loads(response.read())
            return response.status, answer.get('data') or answer['error']['code']
        finally:
            connection.close()

    def test_the_snapshot_route_needs_both_secrets_and_a_plain_place(self):
        status, view = self.ask('runtime')
        self.assertEqual((status, view['schema_version'], view['session']['state']), (200, 1, 'disconnected'))
        self.assertEqual(self.ask('runtime?after=0&records=0')[0], 200)
        self.assertEqual(self.ask('runtime?after=0')[0], 200)
        for query, timing in (('', True), ('?after=0', True), ('?after=0&timing=0', False), ('?after=0&records=0&timing=1', True)):
            with patch.object(self.broker, 'runtime_view', wraps=self.broker.runtime_view) as asked:
                self.assertEqual(self.ask('runtime' + query)[0], 200)
            self.assertIs(asked.call_args.kwargs['timing'], timing, query)
        for query in ('?', '?after=', '?after=1&records=', '?after=01', '?after=01&records=0', '?after=-1&records=0', '?records=0&after=0',
                      '?after=1&records=0&x=1', '?after=1000000000000000&records=0', '?offset=0',
                      '?timing=0', '?after=1&timing=', '?after=1&timing=2', '?after=1&timing=0&records=0', '?after=1&timing=0&timing=1'):
            self.assertEqual(self.ask('runtime' + query), (400, 'invalid_query'), query)
        self.assertEqual(self.ask('runtime', Authorization='Bearer wrong'), (401, 'authorization_required'))
        self.assertEqual(self.ask('runtime', **{'X-Studio-Session': ''}), (401, 'session_required'))
        self.assertEqual(self.ask('runtime', **{'X-Studio-Session': 'x' * 43}), (410, 'session_unavailable'))
        self.assertEqual(self.ask('runtime', Origin='http://evil.example'), (403, 'origin_rejected'))
        self.assertEqual(self.ask('runtime', Host='evil.example'), (403, 'host_rejected'))

    def test_control_works_over_http_and_refuses_what_is_not_listed(self):
        def act(action, **arguments):
            self.number += 1
            return self.ask('action', dict(request_id=str(self.number), action=action, arguments=arguments))
        self.assertEqual(act('connect', backend='serial', port='../../etc/passwd'), (422, 'port_not_listed'))
        self.assertEqual(act('shell', command='x'), (400, 'invalid_schema'))
        self.assertEqual(act('record_start'), (409, 'session_not_open'))
        status, answer = act('connect', engine='python')
        self.assertEqual((status, answer['pending']), (200, True))
        deadline = time.monotonic() + 10
        while self.ask('runtime')[1]['session']['state'] != 'open' and time.monotonic() < deadline:
            time.sleep(.02)
        view = self.ask('runtime?after=0&records=0')[1]
        self.assertEqual((view['session']['state'], view['mode']), ('open', 'simulation'))
        self.assertIsInstance(view['taken_ns'], str)
        while not (view := self.ask('runtime')[1])['records'] and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertGreater(len(view['records']), 0)
        view = self.ask('runtime?after=0')[1]  # No place in the records: this page wants none.
        self.assertEqual(view['records'], [])
        self.assertGreater(view['records_total'], 0)

    def test_a_program_that_shows_its_own_client_offers_no_control(self):
        with Client(ClientConfig(backend='simulator', boot_wait=0)) as client:
            broker = StudioBroker(client, self.root)
            page = broker.open_session()['session_token']
            self.assertFalse(broker.status(page)['capabilities']['live_control'])
            self.refused('session_owned_elsewhere', broker.act, page, 'x', 'disconnect', {})
            view = broker.runtime_view(page)
            self.assertEqual((view['controllable'], view['session']['state'], view['playing']), (False, 'open', None))
            self.assertFalse(broker.shutdown()['incomplete'])
            self.assertEqual(client.status.state, 'open')


class LauncherTests(unittest.TestCase):
    def launch(self, *arguments, serve=KeyboardInterrupt):
        with tempfile.TemporaryDirectory() as root, patch('pi.studio.getpass.getpass', return_value='a' * 43), \
                patch('pi.studio.StudioServer.serve_forever', side_effect=serve, autospec=True), \
                contextlib.redirect_stdout(io.StringIO()) as output, contextlib.redirect_stderr(io.StringIO()) as errors:
            code = studio.main(['--capture-root', root, '--port', '0', *arguments])
        return code, output.getvalue(), errors.getvalue()

    def observed(self, *arguments):
        found = []

        def serve(server):
            runtime = server.broker.runtime
            view = runtime.view()
            found.append(SimpleNamespace(state=view['session']['state'], engine=view['session']['engine'],
                                         options=view['session']['options'], runtime=runtime))
            raise KeyboardInterrupt
        code, _, errors = self.launch(*arguments, serve=serve)
        self.assertEqual((code, errors), (0, ''))
        return found[0]

    def test_the_default_start_is_unchanged_and_ends_the_session(self):
        started = self.observed()
        self.assertEqual((started.state, started.engine), ('open', 'python'))
        self.assertEqual(started.options, ClientConfig(backend='simulator', boot_wait=0).as_dict())
        self.assertEqual(started.runtime.view()['session']['state'], 'closed')

    @unittest.skipUnless(hasattr(os, 'setsid'), 'needs a process group of its own')
    def test_an_interrupt_in_a_real_process_completes_the_recording(self):
        for engine in ('python', 'native') if session_engines()['native'] else ('python',):
            with self.subTest(engine=engine), tempfile.TemporaryDirectory() as root, subprocess.Popen(
                    [sys.executable, '-m', 'pi.studio', '--capture-root', root, '--port', '0', '--engine', engine],
                    cwd=Path(studio.__file__).parents[1], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, text=True, start_new_session=True, env=dict(os.environ, PYTHONUNBUFFERED='1'),
                    preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL)  # A test run in the background passes on an ignored one.
            ) as process:
                watchdog = threading.Timer(45, process.kill)  # Without it, a failure below would wait for the process forever.
                watchdog.start()
                self.addCleanup(watchdog.cancel)
                process.stdin.write(TOKEN + '\n')
                process.stdin.flush()
                port = int(re.search(r'127\.0\.0\.1:([0-9]+)', process.stdout.readline())[1])

                def ask(path, body=None, **headers):
                    connection = HTTPConnection('127.0.0.1', port, timeout=10)
                    try:
                        connection.request('GET' if body is None else 'POST', '/api/studio/v1/' + path,
                                           None if body is None else json.dumps(body), {
                                               'Authorization': 'Bearer ' + TOKEN, 'Content-Type': 'application/json',
                                               'Origin': f'http://127.0.0.1:{port}', **headers})
                        return json.loads(connection.getresponse().read())['data']
                    finally:
                        connection.close()
                page = {'X-Studio-Session': ask('session', {})['session_token']}
                deadline = time.monotonic() + 20

                def until(done):
                    while not done(view := ask('runtime', **page)):
                        self.assertLess(time.monotonic(), deadline, view)
                        time.sleep(.05)
                until(lambda view: view['session']['state'] == 'open')
                ask('action', dict(request_id='1', action='record_start', arguments={}), **page)
                until(lambda view: ((view['recording'] or {}).get('detail') or {}).get('progress', {}).get('written', 0) > 5)
                process.send_signal(signal.SIGINT)
                self.assertEqual(process.wait(20), 0)
                self.assertNotIn('Traceback', process.stderr.read())
                files = list(Path(root).iterdir())
                self.assertEqual(len(files), 1)
                self.assertTrue(CaptureReader(files[0]).verify().complete)

    def test_it_can_start_without_a_session(self):
        with patch.object(Client, 'open', side_effect=AssertionError('opened')):
            self.assertEqual(self.observed('--no-connect').state, 'disconnected')

    @unittest.skipUnless(session_engines()['native'], 'the native runtime is not installed')
    def test_the_native_engine_starts_when_asked(self):
        started = self.observed('--engine', 'native', '--rate', '200')
        self.assertEqual((started.state, started.engine, started.options['rate'], started.options['profile']),
                         ('open', 'native', 200, 'fast'))

    def test_a_refused_or_failed_start_is_exit_code_2_without_a_traceback(self):
        with patch('pi.studio_runtime.session_engines', return_value=dict(native_unavailable='not_installed')):
            self.assertEqual(self.launch('--engine', 'native')[0], 2)
        self.assertEqual(self.launch('--rate', '5000')[0], 2)
        with patch.object(Client, 'open', side_effect=ConnectionError('/dev/secret')):
            code, _, errors = self.launch()
        self.assertEqual(code, 2)
        self.assertNotIn('secret', errors)


if __name__ == '__main__':
    unittest.main()
