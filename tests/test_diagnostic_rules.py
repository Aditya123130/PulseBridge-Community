"""Readable independent golden scenarios; no implementation-generated oracle."""
import unittest
from pi import DiagnosticConfig, DiagnosticEngine, DiagnosticObservation


def item(values,kind='acquisition',time=10,generation=1,source='device',provenance='simulated'):
    return DiagnosticObservation(kind,source,generation,time,provenance,values)


class DiagnosticRuleTests(unittest.TestCase):
    def active(self,values,**kwargs):
        return [f for f in DiagnosticEngine().evaluate(item(values,**kwargs),now_ns=10).findings if f.state=='active']

    def test_queue_threshold_is_inclusive_exact_integer(self):
        for used,expected in ((89,[]),(90,['queue_pressure']),(100,['queue_pressure'])):
            with self.subTest(used=used):
                self.assertEqual([f.rule_id for f in self.active({'capacity':100,'occupancy':used})],expected)

    def test_zero_capacity_and_missing_are_insufficient(self):
        for values in ({},{'capacity':0,'occupancy':0},{'capacity':100}):
            result=DiagnosticEngine(DiagnosticConfig(rules=('queue_pressure',))).evaluate(item(values),now_ns=10)
            self.assertEqual(result.findings,())
            self.assertEqual(result.skipped,1)

    def test_loss_is_observed_total_not_root_cause(self):
        finding=self.active({'dropped':1,'discarded':2})[0]
        self.assertEqual((finding.rule_id,finding.severity,finding.interpretation),('loss','warning','observed_condition'))
        self.assertEqual(dict(finding.evidence),{'dropped':1,'discarded':2})
        self.assertIn('CPU',finding.limitations)
        self.assertNotIn('root cause',finding.explanation.lower())

    def test_protocol_abnormality_never_claims_electrical_failure(self):
        self.assertEqual([f.rule_id for f in self.active({'decode_failures':1,'integrity_failures':0})],['protocol_abnormality'])
        self.assertEqual(self.active({'decode_failures':0,'integrity_failures':0}),[])

    def test_capture_failure_and_coherent_accounting(self):
        values=dict(offered=3,admitted=2,rejected=1,written=1,failed=1,discarded=0,pending=0,
                    primary_error='writer_failed',shutdown_error=None,cleanup_error=None)
        self.assertEqual([f.rule_id for f in self.active(values,kind='capture')],['capture_failure'])
        values['written']=2
        self.assertEqual([f.rule_id for f in self.active(values,kind='capture')],['capture_failure','capture_accounting'])

    def test_incomplete_capture_does_not_mean_corrupt(self):
        findings=self.active({'integrity_verified':False,'complete':False},kind='capture_integrity')
        self.assertEqual([f.rule_id for f in findings],['integrity_unverified'])
        self.assertIn('not establish corruption',findings[0].limitations)

    def test_replay_false_completion_is_detected(self):
        values=dict(admitted=2,delivered=1,discarded=0,pending=1,eligible=3,not_executed=1,complete=True)
        self.assertEqual([f.rule_id for f in self.active(values,kind='replay',provenance='decoded_replay')],['replay_accounting'])
        values['complete']=False
        self.assertEqual(self.active(values,kind='replay',provenance='decoded_replay'),[])

    def test_replay_cancellation_is_not_success_or_hardware_fault(self):
        found=self.active({'state':'cancelled','complete':False,'primary_error':None,'shutdown_error':None,'cleanup_error':None},kind='replay',provenance='decoded_replay')
        self.assertEqual([(f.rule_id,f.severity) for f in found],[('replay_failure','warning')])

    def test_fault_source_and_output_equations_are_separate(self):
        values=dict(source_eligible=3,source_unvisited=0,source_unmodified=1,source_omitted=1,
                    source_altered=0,source_duplicated=1,eligible=4,not_executed=0,admitted=4,
                    delivered=4,discarded=0,pending=0,complete=True)
        self.assertEqual([f.rule_id for f in self.active(values,kind='fault',provenance='fault_experiment')],['intentional_fault'])
        values['source_unvisited']=1
        self.assertEqual([f.rule_id for f in self.active(values,kind='fault',provenance='fault_experiment')],['replay_accounting','intentional_fault'])

    def test_fault_requires_experimental_provenance(self):
        with self.assertRaises(ValueError): item({},kind='fault',provenance='live')

    def test_staleness_boundary_is_strict_and_evidence_not_resolved(self):
        engine=DiagnosticEngine(DiagnosticConfig(max_age_ns=5,rules=('loss','stale')))
        first=engine.evaluate(item({'dropped':1,'discarded':0}),now_ns=15)
        self.assertEqual([(f.rule_id,f.state) for f in first.findings],[('loss','active')])
        result=engine.evaluate(item({'dropped':1,'discarded':0}),now_ns=16)
        self.assertEqual([(f.rule_id,f.state) for f in result.findings],[('loss','unknown'),('stale','active')])

    def test_extreme_counter_arithmetic(self):
        maximum=(1<<64)-1
        self.assertEqual([f.rule_id for f in self.active({'capacity':maximum,'occupancy':maximum})],['queue_pressure'])

    def test_successful_fault_completion_requires_all_sources_visited(self):
        values=dict(source_eligible=1,source_unvisited=1,source_unmodified=0,source_omitted=0,
                    source_altered=0,source_duplicated=0,eligible=0,not_executed=0,admitted=0,
                    delivered=0,discarded=0,pending=0,complete=True)
        self.assertEqual([f.rule_id for f in self.active(values,kind='fault',provenance='fault_experiment')],['replay_accounting'])

    def test_cleanup_failure_is_not_silent_success(self):
        values=dict(state='completed',complete=False,primary_error=None,shutdown_error=None,cleanup_error='cleanup_failed')
        self.assertEqual([f.rule_id for f in self.active(values,kind='replay',provenance='decoded_replay')],['replay_failure'])

    def test_missing_fault_population_never_claims_valid_accounting(self):
        values=dict(eligible=0,not_executed=0,admitted=0,delivered=0,discarded=0,pending=0,complete=True)
        result=DiagnosticEngine(DiagnosticConfig(rules=('replay_accounting',))).evaluate(item(values,kind='fault',provenance='fault_experiment'),now_ns=10)
        self.assertEqual((result.findings,result.skipped),((),1))

    def test_fault_source_equation_is_checked_before_completion(self):
        values=dict(source_eligible=3,source_unvisited=1,source_unmodified=1,source_omitted=0,
                    source_altered=0,source_duplicated=0,eligible=1,not_executed=0,admitted=1,
                    delivered=1,discarded=0,pending=0,complete=False)
        self.assertEqual([f.rule_id for f in self.active(values,kind='fault',provenance='fault_experiment')],['replay_accounting'])


if __name__=='__main__':unittest.main()
