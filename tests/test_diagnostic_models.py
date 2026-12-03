"""Strict evidence boundaries, detached values and source attribution."""
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
import tempfile
import unittest

from pi import DiagnosticConfig, DiagnosticObservation, DiagnosticEngine
from pi.diagnostic_inputs import observe
from pi import FaultCampaign, FaultSession, ReplaySession, ReplaySource
from replay_fixtures import capture


class DiagnosticModelTests(unittest.TestCase):
    def test_configuration_boundaries(self):
        self.assertEqual(DiagnosticConfig().queue_pressure_ppm, 900000)
        for args in ({'max_findings': 0}, {'max_sources': 65}, {'max_age_ns': -1},
                     {'queue_pressure_ppm': True}, {'queue_pressure_ppm': 1000001},
                     {'version': 2}, {'rules': ('eval(x)',)}, {'rules': ('loss', 'loss')}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                DiagnosticConfig(**args)

    def test_config_mapping_strict_and_detached(self):
        values = {'rules': ['loss']}
        config = DiagnosticConfig.from_dict(values)
        values['rules'].clear()
        self.assertEqual(config.rules, ('loss',))
        exported = config.to_dict(); exported['rules'].clear()
        self.assertEqual(config.rules, ('loss',))
        with self.assertRaises(ValueError): DiagnosticConfig.from_dict({'script': 'x'})

    def test_observation_detaches_caller_evidence(self):
        values = {'dropped': 1, 'discarded': 0}
        value = DiagnosticObservation('acquisition', 'device', 1, 10, 'simulated', values)
        values['dropped'] = 2
        self.assertEqual(value.values['dropped'], 1)
        with self.assertRaises(TypeError): value.values['dropped'] = 3
        with self.assertRaises(FrozenInstanceError): value.generation = 2

    def test_observation_rejects_untrusted_shapes(self):
        original = DiagnosticObservation('acquisition', 'device', 1, 10, 'live', {})
        for args in ({'kind': 'script'}, {'source_id': 'x'*129}, {'generation': True},
                     {'timestamp_ns': -1}, {'provenance': 'physical_validated'},
                     {'values': {'script': 3}}, {'values': {'dropped': True}},
                     {'values': {'dropped': 1 << 64}}, {'values': {'dropped': -1}},
                     {'values': {'dropped': float('nan')}}, {'values': []},
                     {'clock_domain': 'wall'}, {'identities': {'token': 'secret'}},
                     {'identities': {'session_id': 'x'*129}}):
            with self.subTest(args=args), self.assertRaises(ValueError): replace(original, **args)

    def test_missing_is_distinct_from_zero(self):
        self.assertIsNone(DiagnosticObservation('acquisition','d',1,0,'live',{'dropped':None}).values['dropped'])
        with self.assertRaises(ValueError):
            DiagnosticObservation('acquisition','d',1,0,'live',{'primary_error':'bad'})

    def test_imported_observations_cannot_claim_live_evidence(self):
        value=DiagnosticObservation('acquisition','d',1,0,'live',{'dropped':0})
        restored=DiagnosticObservation.from_dict(value.to_dict())
        self.assertEqual(restored.provenance,'imported')
        self.assertEqual(restored.identities['asserted_provenance'],'live')
        for args in ({'extra':1},{'values':{'expression':'x'}},{'version':2}):
            with self.subTest(args=args),self.assertRaises(ValueError):
                DiagnosticObservation.from_dict({**value.to_dict(),**args})

    def test_actual_fault_status_preserves_separate_populations(self):
        with tempfile.TemporaryDirectory() as folder:
            path=capture(Path(folder)/'source',(1,2,3))
            with FaultSession(ReplaySource(path),campaign=FaultCampaign(model='duplicate',extra_copies=2)) as run:
                run.start()
                while run.read(2) is not None: pass
                item=observe(run.status(),timestamp_ns=20)
            self.assertEqual((item.kind,item.provenance),('fault','fault_experiment'))
            self.assertEqual(item.values['source_eligible'],3)
            self.assertEqual(item.values['eligible'],9)
            self.assertIn('campaign_id',item.identities)
            self.assertIn('source_sha256',item.identities)
            findings=DiagnosticEngine().evaluate(item,now_ns=20).findings
            self.assertEqual([f.rule_id for f in findings if f.state=='active'],['intentional_fault'])

    def test_actual_replay_status_is_not_live(self):
        with tempfile.TemporaryDirectory() as folder:
            path=capture(Path(folder)/'source',(1,))
            with ReplaySession(ReplaySource(path)) as run:
                run.start();run.read(2);run.read(2)
                item=observe(run.status(),timestamp_ns=12)
            self.assertEqual((item.kind,item.provenance),('replay','decoded_replay'))
            self.assertEqual(item.values['complete'],True)
            with self.assertRaises(ValueError):observe(run.status())

    def test_normalizer_rejects_unsupported_objects(self):
        with self.assertRaises(ValueError):observe(object(),timestamp_ns=0)

    def test_actual_simulator_snapshot_is_never_labeled_live(self):
        from pi import Client, ClientConfig
        with Client(ClientConfig(backend='simulator')) as client:
            snapshot=client.observability()
            self.assertEqual(observe(snapshot).provenance,'simulated')

    def test_incomplete_import_is_a_validation_error(self):
        with self.assertRaises(ValueError):DiagnosticObservation.from_dict({})

    def test_reimport_preserves_original_asserted_experimental_attribution(self):
        original=DiagnosticObservation('fault','f',1,0,'fault_experiment',{'source_omitted':1})
        first=DiagnosticObservation.from_dict(original.to_dict())
        second=DiagnosticObservation.from_dict(first.to_dict())
        self.assertEqual(second.provenance,'imported')
        self.assertEqual(second.identities['asserted_provenance'],'fault_experiment')

    def test_additional_input_boundaries_and_optional_unknowns(self):
        base=DiagnosticObservation('capture','c',0,0,'historical',{})
        for args in ({'values':{'complete':0}},{'values':{'primary_error':'\n'}},
                     {'identities':[]},{'identities':{'session_id':''}},
                     {'source_id':[]},{'values':{'pending':[]}}):
            with self.subTest(args=args),self.assertRaises(ValueError):replace(base,**args)
        with self.assertRaises(ValueError):DiagnosticConfig.from_dict([])
        with self.assertRaises(ValueError):DiagnosticEngine({})
        data=base.to_dict();data['identities']=[]
        with self.assertRaises(ValueError):DiagnosticObservation.from_dict(data)
        data=base.to_dict();del data['kind']
        with self.assertRaises(ValueError):DiagnosticObservation.from_dict(data)

    def test_capture_writer_status_adapter_on_real_capture(self):
        from pi import Client, ClientConfig
        with tempfile.TemporaryDirectory() as folder,Client(ClientConfig(backend='simulator',boot_wait=0)) as client:
            handle=client.start_capture(Path(folder)/'actual')
            client.read_sample(2)
            status=handle.stop(timeout=2)
            item=observe(status,timestamp_ns=10)
            self.assertEqual((item.kind,item.source_id),('capture',status.capture_id))
            self.assertEqual(item.values['written'],status.written)
            self.assertEqual(DiagnosticEngine().evaluate(item,now_ns=10).findings,())
            with self.assertRaises(ValueError):observe(status,timestamp_ns=10,provenance='live')

    def test_public_output_constructors_detach_mutable_sequences(self):
        result=DiagnosticEngine().evaluate(DiagnosticObservation('acquisition','d',1,0,'simulated',{'dropped':1,'discarded':0}),now_ns=0)
        evidence=[['dropped',1]];identities=[['session_id','original']];threshold=[['limit',1]]
        finding=replace(result.findings[0],evidence=evidence,identities=identities,threshold=threshold)
        evidence[0][1]=2;identities[0][1]='changed';threshold.clear()
        self.assertEqual(finding.evidence,(('dropped',1),))
        self.assertEqual(finding.identities,(('session_id','original'),))
        self.assertEqual(finding.threshold,(('limit',1),))
        findings=[finding];snapshot=replace(result,findings=findings);findings.clear()
        self.assertEqual(snapshot.findings,(finding,))

    def test_public_outputs_reject_mutable_or_invalid_scalar_values(self):
        result=DiagnosticEngine().evaluate(DiagnosticObservation('acquisition','d',1,0,'simulated',{'dropped':1,'discarded':0}),now_ns=0)
        finding=result.findings[0]
        for args in ({'evidence':[['x',[]]]},{'threshold':[['x',True]]},{'identities':[['x',1]]},
                     {'state':[]},{'generation':True},{'evidence':[['x']]},{'evidence':'x'},
                     {'evidence':[['x',1]]*65}):
            with self.subTest(args=args),self.assertRaises(ValueError):replace(finding,**args)
        for args in ({'findings':[object()]},{'findings':[finding]*1025},{'received':True},{'received':-1}):
            with self.subTest(args=args),self.assertRaises(ValueError):replace(result,**args)


if __name__=='__main__':unittest.main()
