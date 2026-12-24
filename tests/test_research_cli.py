"""Unified commands exercise real SDK populations and safe imported evidence."""
import contextlib
import io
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

from pi.cli import main
from replay_fixtures import capture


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

    def interrupted_at(self, method, signals):
        """Send Ctrl-C to this process inside one SDK call, as if it arrived while a lock is held."""
        from pi import Client
        original, reached = getattr(Client, method), []

        def interrupted(client, *args, **options):
            for _ in range(signals):
                signal.raise_signal(signal.SIGINT)
            reached.append(method)  # Not reached when the interrupt is raised inside the call.
            return original(client, *args, **options)
        before = signal.signal(signal.SIGINT, signal.default_int_handler)
        try:
            with tempfile.TemporaryDirectory() as d, patch.object(Client, method, interrupted):
                code, output, _ = self.invoke('capture', 'record', '--backend', 'simulator', '--samples', '1000000',
                                              '--seconds', '30', '--output', str(Path(d) / 'capture'))
            self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)
        finally:
            signal.signal(signal.SIGINT, before)
        self.assertEqual((code, json.loads(output)['error']['code']), (130, 'interrupted'), output)
        return reached

    def test_the_first_interrupt_is_not_raised_inside_the_sdk(self):
        for method in ('open', 'start_capture', 'read_sample'):
            with self.subTest(method):
                self.assertEqual(self.interrupted_at(method, 1), [method])

    def test_a_second_interrupt_is_raised(self):
        self.assertEqual(self.interrupted_at('start_capture', 2), [])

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
