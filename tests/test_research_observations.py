"""Independent actual-observation and cancellation ownership checks."""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from pi import Client,ClientConfig,FaultCampaign,ReplaySession,ReplaySource,ReplayConfig
from pi.experiment import execute_experiment,result_from_observation,ResultCollector
from pi.comparison import compare_results
from pi.research_models import ResearchError
from replay_fixtures import capture


class ResearchObservationTests(unittest.TestCase):
    def test_actual_acquisition_adapter_preserves_unknown_and_named_timing(self):
        with Client(ClientConfig(backend='simulator',boot_wait=0)) as client:
            client.read_sample(2);snapshot=client.observability();result=result_from_observation(snapshot,workload_id='fixed-simulator').to_dict()
            self.assertEqual(result['source']['device_provenance'],'simulated')
            self.assertEqual(result['measurements']['delivered']['value'],snapshot.metrics.delivered)
            self.assertIsNone(result['source_counts']['omitted'])
            self.assertTrue(any(name.startswith('timing_') for name in result['measurements']))
            self.assertEqual(compare_results(result_from_observation(snapshot),result_from_observation(snapshot))['classification'],'descriptive')

    def test_closed_capture_adapter_never_claims_observed_replay_outputs(self):
        from pi import CaptureReader
        with tempfile.TemporaryDirectory() as d:
            path=capture(Path(d)/'a',(1,2));result=result_from_observation(CaptureReader(path).verify()).to_dict()
            self.assertEqual(result['source_counts']['eligible'],2)
            self.assertIsNone(result['output_counts']['delivered'])
            self.assertFalse(result['output']['complete'])

    def test_pre_cancel_never_creates_an_unowned_worker(self):
        with tempfile.TemporaryDirectory() as d:
            source=capture(Path(d)/'capture',(1,));event=threading.Event();event.set()
            with self.assertRaises(ResearchError) as error:execute_experiment(source,cancel_event=event)
            self.assertEqual(error.exception.code,'cancelled');self.assertIsNone(error.exception.owner)

    def test_output_collector_rejects_cross_run_and_duplicate_output(self):
        with tempfile.TemporaryDirectory() as d:
            source=capture(Path(d)/'capture',(1,2));runs=[ReplaySession(ReplaySource(source)) for _ in range(2)]
            try:
                for run in runs:run.prepare();run.start()
                one,two=[run.read(2) for run in runs];collector=ResultCollector();collector.add(one)
                with self.assertRaises(ResearchError):collector.add(two)
                with self.assertRaises(ResearchError):collector.add(one)
            finally:
                for run in runs:self.assertEqual(run.close().state,'closed')

    def test_pending_cleanup_error_keeps_retryable_owner(self):
        with tempfile.TemporaryDirectory() as d:
            source=capture(Path(d)/'capture',(1,2));real_close=ReplaySession.close
            def blocked_once(run,timeout=5):
                if not getattr(run,'_probe_close',False):
                    run._probe_close=True
                    from dataclasses import replace
                    return replace(run.status(),state='completed',worker_alive=True)
                return real_close(run,timeout=timeout)
            with patch.object(ReplaySession,'close',blocked_once):
                with self.assertRaises(ResearchError) as error:execute_experiment(source)
                self.assertEqual(error.exception.code,'cleanup_pending')
                self.assertTrue(error.exception.owner.close(timeout=2))


if __name__=='__main__':unittest.main()
