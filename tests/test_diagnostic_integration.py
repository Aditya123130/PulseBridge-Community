"""Real capture/replay/fault public-path diagnostic evidence, software only."""
from contextlib import redirect_stdout
from dataclasses import replace
import io
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from pi import (DiagnosticEngine,DiagnosticObservation,FaultCampaign,FaultSession,
                ReplaySource,ReplayConfig,CaptureReader,CaptureSummary)
from pi.diagnostic_inputs import observe
from replay_fixtures import capture


class DiagnosticIntegrationTests(unittest.TestCase):
    def test_real_fault_campaign_ground_truth_table(self):
        with tempfile.TemporaryDirectory() as folder:
            path=capture(Path(folder)/'source',(1,2,3))
            original=path.read_bytes()
            for model,expected,delivered in (('none',[],3),('omit',['intentional_fault'],0),
                                            ('duplicate',['intentional_fault'],6),('alter',['intentional_fault'],3)):
                with self.subTest(model=model),FaultSession(ReplaySource(path),campaign=FaultCampaign(model=model,movement_delta=1 if model=='alter' else 0)) as run:
                    run.start();outputs=[]
                    while (event:=run.read(2)) is not None:outputs.append(event)
                    self.assertEqual(len(outputs),delivered)
                    status=run.status();self.assertTrue(status.complete)
                    result=DiagnosticEngine().evaluate(observe(status,timestamp_ns=100),now_ns=100)
                    self.assertEqual([f.rule_id for f in result.findings if f.state=='active'],expected)
                    self.assertTrue(all(f.provenance=='fault_experiment' for f in result.findings))
                    self.assertEqual(dict(observe(status,timestamp_ns=100).identities)['capture_id'],status.source.capture_id)
            self.assertEqual(path.read_bytes(),original)

    def test_pressure_cancelled_fault_has_honest_distinct_findings(self):
        with tempfile.TemporaryDirectory() as folder:
            path=capture(Path(folder)/'source',(1,2,3))
            with FaultSession(ReplaySource(path),campaign=FaultCampaign(model='duplicate'),config=ReplayConfig(max_pending_records=1)) as run:
                run.step();run.cancel();run.close()
                result=DiagnosticEngine().evaluate(observe(run.status(),timestamp_ns=10),now_ns=10)
            self.assertIn('replay_failure',[f.rule_id for f in result.findings])
            self.assertNotIn('replay_accounting',[f.rule_id for f in result.findings])

    def test_capture_reader_summary_is_verified_not_corruption(self):
        with tempfile.TemporaryDirectory() as folder:
            path=capture(Path(folder)/'source',(1,))
            summary=CaptureReader(path).verify()
            result=DiagnosticEngine().evaluate(observe(summary,timestamp_ns=10),now_ns=10)
            self.assertEqual(result.findings,())
            incomplete=replace(summary,complete=False)
            self.assertEqual(DiagnosticEngine().evaluate(observe(incomplete,timestamp_ns=10),now_ns=10).findings,())

    def test_legacy_summary_requires_known_identity(self):
        summary=CaptureSummary(None,None,None,0,False,False,True,0,0)
        with self.assertRaises(ValueError):observe(summary,timestamp_ns=10)

    def test_plain_acquisition_cannot_detect_unobserved_payload_alteration(self):
        observation=DiagnosticObservation('acquisition','sample',1,0,'simulated',
             dict(capacity=10,occupancy=0,dropped=0,discarded=0,decode_failures=0,integrity_failures=0))
        self.assertEqual(DiagnosticEngine().evaluate(observation,now_ns=0).findings,())

    def test_example_runs_and_emits_explanation(self):
        result=subprocess.run([sys.executable,'-m','pi.diagnostic_example'],capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('queue_pressure',result.stdout)
        self.assertIn('simulated',result.stdout)
        self.assertIn('root_cause_confirmed=False',result.stdout)

    def test_example_main_and_module_entry(self):
        from pi.diagnostic_example import main
        with redirect_stdout(io.StringIO()) as output:self.assertEqual(main(),0)
        self.assertIn('queue_pressure',output.getvalue())
        with patch.object(sys,'argv',['diagnostics']),redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as result:runpy.run_module('pi.diagnostic_example',run_name='__main__')
        self.assertEqual(result.exception.code,0)


if __name__=='__main__':unittest.main()
