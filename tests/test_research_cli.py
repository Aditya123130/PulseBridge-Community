"""Unified commands exercise real SDK populations and safe imported evidence."""
from concurrent.futures import ThreadPoolExecutor
import contextlib
import io
import itertools
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from pi import capture_engines, recover_capture  # noqa: E402
from pi.cli import main  # noqa: E402
from replay_fixtures import capture  # noqa: E402


class ResearchCLITests(unittest.TestCase):
    def invoke(self, *args):
        output, error = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
            try:
                code = main(list(args))
            except SystemExit as exc:
                code = exc.code
        return code, output.getvalue(), error.getvalue()

    def report(self, *args):
        code, output, error = self.invoke(*args)
        self.assertEqual(code, 0, error + output)
        value = json.loads(output)
        self.assertTrue(value['ok'])
        self.assertEqual(error, '')
        return value['data']

    def test_replay_delivers_actual_three_records_and_saves_valid_result(self):
        with tempfile.TemporaryDirectory() as d:
            source = capture(Path(d) / 'source')
            destination = Path(d) / 'result.json'
            result = self.report('replay', '--input', str(source), '--output', str(destination))
            self.assertEqual(result['output_counts']['delivered'], 3)
            self.assertEqual(result['output']['observed'], 3)
            self.assertTrue(result['execution']['complete'])
            self.assertEqual(json.loads(destination.read_bytes()), result)

    def test_fault_omission_has_separate_source_and_output_counts(self):
        with tempfile.TemporaryDirectory() as d:
            source = capture(Path(d) / 'source')
            campaign = Path(d) / 'campaign.json'
            campaign.write_text('{"model":"omit","seed":42}')
            result = self.report('fault', '--input', str(source), '--campaign', str(campaign))
            self.assertEqual(result['source_counts']['omitted'], 3)
            self.assertEqual(result['output_counts']['delivered'], 0)
            self.assertTrue(result['execution']['complete'])

    def test_capture_verification_and_selected_export_preserve_original(self):
        with tempfile.TemporaryDirectory() as d:
            source = capture(Path(d) / 'source')
            original = source.read_bytes()
            self.report('capture', 'verify', '--input', str(source))
            receipt = self.report('capture', 'export', '--input', str(source), '--output', str(Path(d) / 'selected.json'), '--first', '2', '--last', '2')
            self.assertTrue(receipt['complete'])
            self.assertEqual(source.read_bytes(), original)

    def test_inspect_and_recover_do_not_mislabel_a_prefix_as_complete(self):
        with tempfile.TemporaryDirectory() as d:
            source = capture(Path(d) / 'source')
            original = source.read_bytes()
            inspected = self.report('capture', 'inspect', '--input', str(source))
            self.assertEqual(inspected['records'], 3)
            self.assertEqual(inspected['duration_ns'], 999999999958)
            recovered = Path(d) / 'recovered'
            report = self.report('capture', 'recover', '--input', str(source), '--output', str(recovered))
            self.assertFalse(report['complete'])
            self.assertNotIn(d, json.dumps(report))
            code, _, _ = self.invoke('capture', 'verify', '--input', str(recovered))
            self.assertEqual(code, 4)
            code, output, error = self.invoke('capture', 'export', '--input', str(source), '--output', str(source))
            self.assertNotEqual(code, 0)
            self.assertFalse(json.loads(output)['ok'])
            self.assertNotIn(d, error)
            self.assertEqual(source.read_bytes(), original)

    def test_invalid_and_incomplete_inputs_do_not_report_success(self):
        with tempfile.TemporaryDirectory() as d:
            incomplete = capture(Path(d) / 'incomplete', complete=False)
            bad = Path(d) / 'bad'
            bad.write_text('untrusted data')
            for source in (bad, incomplete):
                code, output, error = self.invoke('capture', 'verify', '--input', str(source))
                self.assertEqual(code, 4, error + output)
                self.assertFalse(json.loads(output)['ok'])
                self.assertNotIn(d, error)
                self.assertNotIn('Traceback', error)

    def test_bundle_roundtrip_and_comparison_use_saved_actual_results(self):
        with tempfile.TemporaryDirectory() as d:
            source = capture(Path(d) / 'source')
            result = Path(d) / 'result.json'
            self.report('replay', '--input', str(source), '--output', str(result))
            comparison = self.report('compare', '--left', str(result), '--right', str(result))
            self.assertEqual(comparison['classification'], 'controlled')
            bundle = Path(d) / 'bundle.json'
            self.assertTrue(self.report('evidence', 'export', '--input', str(result), '--output', str(bundle))['complete'])
            self.assertTrue(self.report('evidence', 'verify', '--input', str(bundle))['integrity_verified'])
            bundle.write_bytes(bundle.read_bytes().replace(b'"schema_version":1', b'"schema_version":9', 1))
            code, output, _ = self.invoke('evidence', 'verify', '--input', str(bundle))
            self.assertNotEqual(code, 0)
            self.assertFalse(json.loads(output)['ok'])

    def test_foreground_capture_uses_simulated_sdk_and_closes_writer(self):
        with tempfile.TemporaryDirectory() as d:
            destination = Path(d) / 'capture'
            result = self.report('capture', 'record', '--backend', 'simulator', '--samples', '2', '--seconds', '3', '--output', str(destination))
            self.assertTrue(result['complete'])
            self.assertFalse(result['writer_alive'])
            self.report('capture', 'verify', '--input', str(destination))

    def test_metrics_and_diagnostics_are_real_observations(self):
        result = self.report('metrics', '--backend', 'simulator', '--samples', '2', '--seconds', '3')
        self.assertEqual(result['kind'], 'acquisition')
        self.assertEqual(result['source']['device_provenance'], 'simulated')
        with tempfile.TemporaryDirectory() as d:
            source = capture(Path(d) / 'source')
            path = Path(d) / 'result'
            self.report('replay', '--input', str(source), '--output', str(path))
            diagnosis = self.report('diagnostics', 'analyze', '--result', '--input', str(path))
            self.assertIn('diagnostics', diagnosis)
            self.assertEqual(diagnosis['evaluation'], 'retained_historical_findings')
            executed = self.report('diagnostics', 'analyze', '--input', str(source))
            self.assertEqual(executed['evaluation'], 'executed_capture')
            self.assertIn('findings', executed['diagnostics'])

    def test_bad_numeric_bounds_and_archive_format_reject_before_writing(self):
        for args in [('capture', 'record', '--samples', '0', '--output', 'unused'), ('replay', '--input', 'unused', '--timeout', 'nan')]:
            code, output, _ = self.invoke(*args)
            self.assertEqual(code, 2, output)
        code, output, _ = self.invoke('capture', 'export', '--input', 'unused', '--output', 'unused', '--format', 'zip')
        self.assertEqual(code, 3, output)

    def test_unrelated_flags_reject_instead_of_silently_ignoring(self):
        code, output, _ = self.invoke('capture', 'verify', '--input', 'unused', '--campaign', 'unused')
        self.assertEqual(code, 2, output)

    def test_sigint_capture_reports_cancelled_and_keeps_cleanup_owned(self):
        with tempfile.TemporaryDirectory() as d:
            destination = Path(d) / 'capture'
            command = [sys.executable, '-B', '-m', 'pi.cli', 'capture', 'record',
                       '--backend', 'simulator', '--samples', '1000000', '--seconds', '30',
                       '--output', str(destination)]
            process = subprocess.Popen(command, cwd=Path(__file__).parents[1], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    if destination.exists() and destination.stat().st_size > 1024:
                        break
                    if process.poll() is not None:
                        self.fail('capture exited before acquisition: ' + str(process.communicate()))
                    time.sleep(.01)
                self.assertTrue(destination.exists())
                os.kill(process.pid, signal.SIGINT)
                output, error = process.communicate(timeout=10)
                self.assertEqual(process.returncode, 130, error + output)
                terminal = json.loads(output)
                self.assertFalse(terminal['ok'])
                self.assertEqual(terminal['error']['code'], 'interrupted')
                self.assertFalse(terminal['data']['writer_alive'])
                self.assertFalse(terminal['data']['complete'])
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()

    def interrupted_at(self, method, signals, seconds='30'):
        """Send Ctrl-C to this process inside one SDK call, as if it arrived while a lock is held."""
        from pi import Client
        original, sent, reached = getattr(Client, method), [], []

        def interrupted(client, *args, **options):
            if not sent:  # Only the first call, so that a defect fails instead of repeating without end.
                sent.append(method)
                for _ in range(signals):
                    signal.raise_signal(signal.SIGINT)
                reached.append(method)  # Not reached if an interrupt is raised inside the call.
            return original(client, *args, **options)
        before = signal.signal(signal.SIGINT, signal.default_int_handler)
        try:
            with tempfile.TemporaryDirectory() as d, patch.object(Client, method, interrupted):
                code, output, _ = self.invoke('capture', 'record', '--backend', 'simulator', '--samples', '1000000',
                                              '--seconds', seconds, '--output', str(Path(d) / 'capture'))
                self.assertEqual((Path(d) / 'capture').exists(), method != 'open')
            self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)
        finally:
            signal.signal(signal.SIGINT, before)
        self.assertEqual((code, json.loads(output)['error']['code']), (130, 'interrupted'), output)
        return reached

    def test_the_first_interrupt_is_not_raised_inside_the_sdk(self):
        for method in ('open', 'start_capture', 'read_sample'):
            with self.subTest(method):
                self.assertEqual(self.interrupted_at(method, 1), [method])

    def test_repeated_interrupts_are_not_raised_inside_the_sdk(self):
        for method, seconds in (('open', '30'), ('start_capture', '30'), ('read_sample', '30'), ('close', '.2')):
            with self.subTest(method):
                self.assertEqual(self.interrupted_at(method, 3, seconds), [method])

    def forced(self, setup, *options):
        """Run one recording in a new process, with setup executed first; no hang and no leftover thread."""
        script = 'import faulthandler, os, signal, sys, threading\n' \
                 'signal.signal(signal.SIGINT, signal.default_int_handler)\n' \
                 'from pi import research_cli, session\n' + setup + '\n' \
                 'code = research_cli.main("capture", sys.argv[1:])\n' \
                 'print("left", [t.name for t in threading.enumerate() if t is not threading.main_thread()])\n' \
                 'raise SystemExit(code)\n'
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'capture'
            try:
                done = subprocess.run([sys.executable, '-B', '-c', script, 'record', '--backend', 'simulator', '--seconds',
                                       '30', '--output', str(path), *options], cwd=Path(__file__).parents[1],
                                      capture_output=True, text=True, timeout=20)
            except subprocess.TimeoutExpired:
                self.fail('the interrupted recording hangs')
            self.assertEqual(done.returncode, 130, repr(options) + done.stdout + done.stderr)
            terminal, left = done.stdout.splitlines()
            self.assertEqual((json.loads(terminal)['error']['code'], left), ('interrupted', 'left []'))
            if path.exists():
                recovered = recover_capture(path, Path(d) / 'recovered')
                status = json.loads(terminal)['data']
                self.assertEqual((status['writer_alive'], status['complete']), (False, False))
                self.assertEqual(recovered.records, status['written'])

    def test_an_interrupt_after_the_acquisition_is_reported(self):
        from pi import experiment
        original = experiment.result_from_observation

        def late(observation):
            signal.raise_signal(signal.SIGINT)
            return original(observation)
        before = signal.signal(signal.SIGINT, signal.default_int_handler)
        try:
            with tempfile.TemporaryDirectory() as d, patch.object(experiment, 'result_from_observation', late):
                path = Path(d) / 'result'
                code, output, _ = self.invoke('metrics', '--backend', 'simulator', '--samples', '2', '--seconds', '3',
                                              '--output', str(path))
                self.assertFalse(path.exists())
        finally:
            signal.signal(signal.SIGINT, before)
        terminal = json.loads(output)
        self.assertEqual((code, terminal['error']['code'], terminal['data']['kind']), (130, 'interrupted', 'acquisition'))

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'needs a named pipe')
    def test_an_interrupt_ends_a_configuration_that_never_arrives(self):
        with tempfile.TemporaryDirectory() as d:
            fifo, path = Path(d) / 'config', Path(d) / 'capture'
            os.mkfifo(fifo)
            process = subprocess.Popen([
                sys.executable, '-B', '-c', 'import signal, sys; signal.signal(signal.SIGINT, signal.default_int_handler)\n'
                'from pi.research_cli import main; raise SystemExit(main("capture", sys.argv[1:]))', 'record', '--backend',
                'simulator', '--config', str(fifo), '--output', str(path)], cwd=ROOT, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True)
            writer = None
            try:
                limit = time.monotonic() + 15
                while writer is None:
                    try:
                        writer = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)  # Succeeds once the command reads.
                    except OSError:
                        self.assertLess(time.monotonic(), limit)
                        time.sleep(.01)
                time.sleep(.2)
                process.send_signal(signal.SIGINT)
                output, error = process.communicate(timeout=10)
                self.assertEqual((process.returncode, json.loads(output)['error']['code']), (130, 'interrupted'), error)
                self.assertFalse(path.exists())
            finally:
                if writer is not None:
                    os.close(writer)
                process.kill()
                process.communicate()

    def test_an_interrupt_inside_the_handler_of_another_does_not_hang(self):
        # Another Ctrl-C arrives at each line of the code that the first handler runs.
        self.forced('''
seen = 0
codes = (threading.Event.set.__code__, research_cli._StopRequest.set.__code__)
def lines(frame, event, argument):
    global seen
    if frame.f_code in codes and event == 'line':
        seen += 1
        signal.raise_signal(signal.SIGINT)
    return lines
real = session.Client.read_sample
def read(self, *a, **k):
    if not seen:
        sys.settrace(lines)
        signal.raise_signal(signal.SIGINT)
        sys.settrace(None)
        assert seen, 'no second interrupt was sent'
    return real(self, *a, **k)
session.Client.read_sample = read''')

    def test_repeated_interrupts_while_an_sdk_lock_is_taken_do_not_hang(self):
        # Both arrive after the client's lock is taken and before its with block is entered: while the client
        # opens, records and closes.
        engines = ['python'] + ['native'] * bool(capture_engines()['native'])
        def check(case):
            engine, number = case
            self.forced(f'''
class Lock:
    def __init__(self, inner):
        self.inner, self.entered = inner, 0
    def __getattr__(self, name):
        return getattr(self.inner, name)
    def __enter__(self):
        self.inner.__enter__()
        if threading.current_thread() is threading.main_thread():
            self.entered += 1
            if self.entered == {number}:
                signal.raise_signal(signal.SIGINT)
                signal.raise_signal(signal.SIGINT)
    def __exit__(self, *error):
        return self.inner.__exit__(*error)
real = session.Client.__init__
def init(self, *a, **k):
    real(self, *a, **k)
    self._lock = Lock(self._lock)
session.Client.__init__ = init''', '--engine', engine)
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(check, itertools.product(engines, (1, 4, 9, 14, 20))))

    def test_duplicate_result_keys_and_existing_output_are_not_success(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / 'bad'
            bad.write_text('{"schema_version":1,"schema_version":1}')
            code, output, _ = self.invoke('compare', '--left', str(bad), '--right', str(bad))
            self.assertEqual(code, 4, output)
            source = capture(Path(d) / 'source')
            destination = Path(d) / 'exists'
            destination.write_bytes(b'preserved')
            code, _, _ = self.invoke('replay', '--input', str(source), '--output', str(destination))
            self.assertNotEqual(code, 0)
            self.assertEqual(destination.read_bytes(), b'preserved')
