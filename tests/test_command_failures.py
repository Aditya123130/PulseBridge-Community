"""What the commands report, and what they clean up, when the work behind them fails or is stopped."""
import contextlib
import dataclasses
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from pi import CaptureReader, Client, ShutdownError, research_cli  # noqa: E402
from pi.capture import CaptureHandle  # noqa: E402
from pi.capture_models import CaptureCancelledError, CaptureFormatError  # noqa: E402
from pi.cli import main  # noqa: E402
from pi.research_models import ResearchError  # noqa: E402
from replay_fixtures import capture  # noqa: E402

SIMULATOR = ('--backend', 'simulator', '--samples', '3', '--seconds', '5')


class CommandCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)

    def run_command(self, *arguments):
        out, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(errors):
            code = main([str(argument) for argument in arguments])
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 1)  # One terminal response, whatever happened.
        return code, json.loads(lines[0]), errors.getvalue()

    def failed(self, code, name, *arguments):
        status, response, errors = self.run_command(*arguments)
        self.assertEqual((status, response['ok'], response.get('error')), (code, False, {'code': name}), errors)
        self.assertIn(name, errors)
        self.assertNotIn(str(self.path), errors)
        return response.get('data'), errors


class AcquisitionTests(CommandCase):
    def test_events_carry_their_session_and_a_filter_never_relabels(self):
        code, response, _ = self.run_command('events', *SIMULATOR)
        data = response['data']
        self.assertEqual((code, data['format'], data['filter_session_id']), (0, 'pulsebridge.events', None))
        kinds = [item['kind'] for item in data['items']]
        self.assertIn('transport_opened', kinds)
        self.assertEqual({item['session_id'] for item in data['items']}, {data['session_id']})
        self.assertEqual(data['accounting']['delivered'], len(kinds))
        code, response, _ = self.run_command('events', *SIMULATOR, '--session-id', 'another')
        self.assertEqual((code, response['data']['items'], response['data']['filter_session_id']), (0, [], 'another'))
        self.assertGreater(response['data']['accounting']['delivered'], 0)  # Seen and left out, not lost.

    def test_a_filter_that_is_empty_or_too_long_is_refused(self):
        with mock.patch.object(Client, 'open', side_effect=AssertionError('opened')):
            for value in ('', 'x' * 129):
                self.failed(2, 'invalid_session_filter', 'events', *SIMULATOR, '--session-id', value)

    def test_an_interrupt_that_is_raised_stops_and_keeps_the_partial_capture(self):
        with mock.patch.object(Client, 'read_sample', side_effect=KeyboardInterrupt):
            data, _ = self.failed(130, 'interrupted', 'capture', 'record', *SIMULATOR, '--output', self.path / 'x')
        self.assertFalse(data['writer_alive'])
        self.assertFalse(data['complete'])
        self.assertTrue((self.path / 'x').exists())

    def test_the_first_failure_is_reported_after_the_writer_ended(self):
        handles = []
        start = Client.start_capture

        def noted(client, *arguments, **options):
            handles.append(start(client, *arguments, **options))
            return handles[0]
        with mock.patch.object(Client, 'start_capture', noted), \
                mock.patch.object(Client, 'read_sample', side_effect=OSError('secret path')):
            _, errors = self.failed(5, 'operation_failed', 'capture', 'record', *SIMULATOR, '--output', self.path / 'x')
        self.assertNotIn('secret', errors)
        self.assertFalse(handles[0].status().writer_alive)

    def test_a_slow_writer_and_a_second_interrupt_keep_ownership_until_it_ends(self):
        polls, poll = [], CaptureHandle._poll

        def slow(handle, timeout):
            polls.append(1)
            if len(polls) == 1:
                raise KeyboardInterrupt
            status = poll(handle, timeout)
            if len(polls) == 2:
                return dataclasses.replace(status, writer_alive=True)
            return status
        with mock.patch.object(CaptureHandle, '_poll', slow):
            data, errors = self.failed(130, 'interrupted', 'capture', 'record', *SIMULATOR, '--engine', 'python',
                                       '--output', self.path / 'x')
        self.assertEqual(len(polls), 3)
        self.assertIn('cleanup_pending: capture writer remains owned', errors)
        self.assertFalse(data['writer_alive'])

    def test_a_session_that_closes_late_is_closed_again(self):
        closes, close = [], Client.close

        def late(client, *arguments, **options):
            closes.append(client)
            if len(closes) == 1:
                raise ShutdownError('still active')
            return close(client, *arguments, **options)
        with mock.patch.object(Client, 'close', late):
            _, errors = self.failed(130, 'interrupted', 'metrics', *SIMULATOR)
        self.assertIn('cleanup_pending: acquisition remains owned', errors)
        self.assertEqual(closes[0].status.state, 'closed')

    def test_a_capture_that_reports_an_error_is_not_a_success(self):
        poll = CaptureHandle._poll

        def damaged(handle, timeout):
            return dataclasses.replace(poll(handle, timeout), primary_error='write_error', complete=False)
        with mock.patch.object(CaptureHandle, '_poll', damaged):
            data, _ = self.failed(4, 'capture_incomplete', 'capture', 'record', *SIMULATOR, '--engine', 'python',
                                  '--output', self.path / 'x')
        self.assertEqual(data['primary_error'], 'write_error')

    def test_too_few_samples_are_not_a_success(self):
        data, _ = self.failed(4, 'acquisition_incomplete', 'metrics', '--backend', 'simulator', '--samples', '1000000',
                              '--seconds', '0.3')
        self.assertEqual(data['kind'], 'acquisition')


class ErrorTests(CommandCase):
    def verify(self, code, name, error, **options):
        with mock.patch.object(CaptureReader, 'verify', side_effect=error, **options):
            return self.failed(code, name, 'capture', 'verify', '--input', capture(self.path / 'c'))

    def test_every_kind_of_error_has_its_own_code(self):
        for error, code, name in (
                (CaptureCancelledError('x'), 130, 'interrupted'), (KeyboardInterrupt(), 130, 'interrupted'),
                (CaptureFormatError('x'), 4, 'invalid_or_incomplete_capture'), (ValueError('x'), 2, 'invalid_configuration'),
                (ResearchError('unsupported_thing'), 3, 'unsupported_thing'),
                (ResearchError('cancelled'), 130, 'cancelled'),
                (ResearchError('write_failed'), 5, 'write_failed'), (ResearchError('odd'), 4, 'odd'),
                (OSError('x'), 5, 'operation_failed')):
            with self.subTest(error=repr(error)):
                self.verify(code, name, error)

    def test_an_invalid_acquisition_configuration_opens_nothing(self):
        with mock.patch.object(Client, 'open', side_effect=AssertionError('opened')):
            self.failed(2, 'invalid_configuration', 'metrics', '--backend', 'simulator', '--rate', '-1')

    def test_resources_an_error_still_owns_are_closed_before_the_answer(self):
        answers = [False, KeyboardInterrupt(), True]
        owner = mock.Mock()
        owner.close.side_effect = answers
        _, errors = self.verify(130, 'cleanup_pending', ResearchError('cleanup_pending', owner=owner))
        self.assertEqual(owner.close.call_count, 3)
        self.assertEqual(errors.count('research resources remain owned'), 1)

    def test_a_response_beyond_the_limit_is_replaced_and_never_cut(self):
        with mock.patch.object(research_cli, '_run', return_value={'x': 'y' * (9 * 1024 * 1024)}):
            self.failed(5, 'response_limit', 'capture', 'engines')

    def test_an_experiment_that_did_not_finish_is_not_a_success(self):
        from pi.experiment import execute_experiment

        def unfinished(*arguments, **options):
            data = execute_experiment(*arguments, **options).to_dict()
            data['execution']['complete'] = False
            return mock.Mock(to_dict=lambda: data)
        with mock.patch('pi.experiment.execute_experiment', unfinished):
            data, _ = self.failed(4, 'experiment_incomplete', 'replay', '--input', capture(self.path / 'c'))
        self.assertFalse(data['execution']['complete'])

    def test_an_input_that_is_no_regular_file_is_refused_without_waiting(self):
        os.mkfifo(self.path / 'pipe')
        self.failed(4, 'regular_input_required', 'evidence', 'verify', '--input', self.path / 'pipe')

    def test_a_campaign_that_is_not_supported_runs_nothing(self):
        (self.path / 'campaign').write_text('{"model":"explode","seed":1}')
        with mock.patch('pi.experiment.execute_experiment', side_effect=AssertionError('executed')):
            self.failed(2, 'invalid_campaign', 'fault', '--input', capture(self.path / 'c'), '--campaign',
                        self.path / 'campaign')


class ExperimentTests(CommandCase):
    """execute_experiment ends its session on every way out."""

    def execute(self, **options):
        from pi.experiment import execute_experiment
        return execute_experiment(capture(self.path / 'c'), **options)

    def test_cancelled_before_and_during_the_run(self):
        event = threading.Event()
        event.set()
        with self.assertRaisesRegex(ResearchError, 'cancelled'):
            self.execute(cancel_event=event)
        event = threading.Event()
        from pi.replay import ReplaySession
        start = ReplaySession.start

        def started(session):
            start(session)
            event.set()
        with mock.patch.object(ReplaySession, 'start', started):
            result = self.execute(cancel_event=event).to_dict()
        self.assertFalse(result['execution']['complete'])
        self.assertTrue(result['execution']['cleanup_complete'])
        self.assertEqual(result['output_counts']['delivered'], 0)

    def test_an_expired_deadline_and_a_failing_source(self):
        from pi.replay import ReplaySession, ReplayTimeout
        sessions, prepare = [], ReplaySession.prepare

        def noted(session, **options):
            sessions.append(session)
            return prepare(session, **options)
        with mock.patch.object(ReplaySession, 'prepare', noted):
            with mock.patch.object(ReplaySession, 'read', side_effect=ReplayTimeout('x')), \
                    self.assertRaisesRegex(ResearchError, 'experiment_timeout'):
                self.execute(timeout=.3)
            with mock.patch.object(ReplaySession, 'read', side_effect=OSError('x')), \
                    self.assertRaisesRegex(ResearchError, 'experiment_failed'):
                self.execute()
        self.assertEqual([(s.status().state, s.status().worker_alive) for s in sessions], [('closed', False)] * 2)

    def test_cleanup_that_does_not_end_hands_over_the_owner(self):
        from pi.replay import ReplaySession
        with mock.patch.object(ReplaySession, 'close', side_effect=KeyboardInterrupt):
            with self.assertRaisesRegex(ResearchError, 'cleanup_pending') as caught:
                self.execute()
        self.assertTrue(caught.exception.owner.close(timeout=5))


if __name__ == '__main__':
    unittest.main()
