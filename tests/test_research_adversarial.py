"""Adversarial validation must reject self-inconsistent research evidence."""
from collections.abc import Mapping
from pathlib import Path
import tempfile
import unittest
from pi.research_models import ExperimentResult, ResearchError, canonical_json
from research_reference_fixtures import three_record_result, seal_result


class ResearchAdversarialTests(unittest.TestCase):
    def reject(self,data):
        with self.assertRaises(ResearchError):ExperimentResult.from_dict(seal_result(data))

    def test_completed_cancelled_state_rejects(self):
        data=three_record_result();data['execution']['state']='cancelled';self.reject(data)

    def test_provenance_record_count_must_match_source_population(self):
        data=three_record_result();data['source']['records']=4;self.reject(data)

    def test_protocol_number_requires_exact_integer_type(self):
        data=three_record_result();data['source']['protocol_version']=3.0;self.reject(data)

    def test_cyclic_python_input_fails_structured_before_copy(self):
        data={};data['cycle']=data
        with self.assertRaises(ResearchError):ExperimentResult.from_dict(data)

    def test_custom_mapping_is_not_executed_by_canonicalizer(self):
        class Hostile(Mapping):
            def __iter__(self):raise AssertionError('mapping callback executed')
            def __len__(self):raise AssertionError('mapping callback executed')
            def __getitem__(self,key):raise AssertionError('mapping callback executed')
        with self.assertRaises(ResearchError):canonical_json(Hostile())

    def test_retained_findings_count_cannot_misrepresent_empty_evidence(self):
        data=three_record_result();data['diagnostics']['accounting']['retained']=3;self.reject(data)

    def test_fault_configuration_preserves_execution_limits(self):
        from pi import FaultSession, FaultCampaign, ReplaySource, ReplayConfig
        from pi.experiment import ResultCollector
        from replay_fixtures import capture
        with tempfile.TemporaryDirectory() as d:
            source=capture(Path(d)/'capture',(1,2,3));campaign=FaultCampaign()
            results=[]
            for pending in (2,4):
                config=ReplayConfig(max_pending_records=pending)
                run=FaultSession(ReplaySource(source),campaign=campaign,config=config);collector=ResultCollector(campaign,config=config)
                try:
                    run.prepare();run.start()
                    while (event:=run.read(2)) is not None:collector.add(event)
                    status=run.status()
                finally:self.assertEqual(run.close().state,'closed')
                results.append(collector.finish(status,cleanup_complete=True))
            self.assertEqual(results[0].to_dict()['configuration']['parameters']['replay_config']['max_pending_records'],2)
            self.assertNotEqual(results[0].to_dict()['configuration_sha256'],results[1].to_dict()['configuration_sha256'])


if __name__=='__main__':unittest.main()
