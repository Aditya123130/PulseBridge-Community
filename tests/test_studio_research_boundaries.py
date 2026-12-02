from dataclasses import asdict,replace
import json
import unittest
from pi.research_studio import ResearchState
from pi.research_models import ExperimentResult,ResearchError
from pi import DiagnosticEngine,DiagnosticObservation
from research_reference_fixtures import three_record_result,seal_result


class StudioResearchBoundaries(unittest.TestCase):
    def result(self):return ExperimentResult.from_dict(three_record_result())

    def test_invalid_control_arguments_and_unknown_action_never_select_results(self):
        state=ResearchState();result=self.result();state.results[result.result_id]=result
        for action,args in [('compare',{}),('compare',{'left_id':result.result_id,'right_id':'absent'}),('export_result',{'result_ids':[],'format':'json'}),('export_result',{'result_ids':[result.result_id]*3,'format':'json'}),('export_result',{'result_ids':[result.result_id],'format':'zip'}),('execute',{})]:
            with self.subTest(action=action,args=args),self.assertRaises(ResearchError):state.action(action,args)
        self.assertEqual(len(state.results),1);self.assertIsNone(state.comparison)

    def test_single_json_export_has_no_fabricated_comparison(self):
        import base64
        state=ResearchState();result=self.result();state.results[result.result_id]=result
        artifact=state.action('export_result',{'result_ids':[result.result_id],'format':'json'})['artifact']
        data=json.loads(base64.b64decode(artifact['content']));self.assertEqual(len(data['results']),1);self.assertIsNone(data['comparison'])

    def test_large_valid_result_is_rejected_not_truncated_for_browser(self):
        state=ResearchState();data=three_record_result()
        finding=DiagnosticEngine().evaluate(DiagnosticObservation('acquisition','fixture',1,1,'simulated',dict(capacity=10,occupancy=10)),now_ns=1).findings[0]
        data['diagnostics']['findings']=[asdict(replace(finding,finding_id='finding-'+str(n),explanation='x'*1000,limitations='y'*1000,action='z'*1000)) for n in range(14)]
        data['diagnostics']['accounting']={'retained':14};data['diagnostics']['fingerprint']='a'*64
        data.pop('logical_sha256');data.pop('configuration_sha256')
        result=ExperimentResult.create(**data);self.assertGreater(len(json.dumps(result.to_dict())),40960);state.results[result.result_id]=result
        with self.assertRaises(ResearchError) as error:state.action('export_result',dict(result_ids=[result.result_id],format='json'))
        self.assertEqual(error.exception.code,'artifact_byte_limit');self.assertEqual(len(state.results),1)


if __name__=='__main__':unittest.main()
