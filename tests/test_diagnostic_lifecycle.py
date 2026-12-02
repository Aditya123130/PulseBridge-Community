"""Owner isolation, unknown evidence and bounded finding retention."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import unittest
from pi import DiagnosticConfig, DiagnosticEngine
from test_diagnostic_rules import item


class DiagnosticLifecycleTests(unittest.TestCase):
    def test_repeated_findings_deduplicate_and_fingerprint_is_reproducible(self):
        a=DiagnosticEngine();b=DiagnosticEngine()
        observation=item({'dropped':2,'discarded':0})
        first=a.evaluate(observation,now_ns=10)
        self.assertEqual(first.fingerprint,b.evaluate(observation,now_ns=10).fingerprint)
        repeat=a.evaluate(observation,now_ns=10)
        self.assertEqual(first.findings,repeat.findings)
        self.assertEqual(repeat.generated,1)
        self.assertEqual(repeat.deduplicated,1)

    def test_missing_data_is_unknown_not_resolution(self):
        engine=DiagnosticEngine();engine.evaluate(item({'capacity':10,'occupancy':10}),now_ns=10)
        result=engine.evaluate(item({},time=11),now_ns=11)
        self.assertEqual(result.findings[0].state,'unknown')
        result=engine.evaluate(item({'capacity':10,'occupancy':0},time=12),now_ns=12)
        self.assertEqual(result.findings[0].state,'resolved')
        self.assertEqual(result.resolved,1)

    def test_counter_reset_does_not_false_resolve(self):
        engine=DiagnosticEngine()
        engine.evaluate(item({'dropped':3,'discarded':0}),now_ns=10)
        result=engine.evaluate(item({'dropped':0,'discarded':0},time=11),now_ns=11)
        self.assertEqual([(f.rule_id,f.state) for f in result.findings],[('loss','unknown'),('counter_reset','active')])

    def test_counter_stops_increasing_remains_cumulative_finding(self):
        engine=DiagnosticEngine();engine.evaluate(item({'dropped':3,'discarded':0}),now_ns=10)
        result=engine.evaluate(item({'dropped':3,'discarded':0},time=11),now_ns=11)
        self.assertEqual(result.findings[0].state,'active')
        self.assertEqual(result.generated,1)

    def test_generation_supersedes_does_not_claim_recovery(self):
        engine=DiagnosticEngine();old=engine.evaluate(item({'dropped':1,'discarded':0}),now_ns=10).findings[0]
        result=engine.evaluate(item({'dropped':0,'discarded':0},time=11,generation=2),now_ns=11)
        self.assertEqual(result.findings[0].state,'superseded')
        self.assertEqual(result.resolved,0)
        result=engine.evaluate(item({'dropped':1,'discarded':0},time=12,generation=2),now_ns=12)
        self.assertNotEqual(old.finding_id,result.findings[-1].finding_id)

    def test_out_of_order_equal_conflict_and_old_generation_rejected_atomically(self):
        engine=DiagnosticEngine();observation=item({'dropped':1,'discarded':0})
        engine.evaluate(observation,now_ns=10)
        for invalid in (item({},time=9),item({'dropped':2},time=10),item({},time=11,generation=0)):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):engine.evaluate(invalid,now_ns=11)
        snapshot=engine.snapshot()
        self.assertEqual((snapshot.received,snapshot.accepted,snapshot.rejected),(4,1,3))
        self.assertEqual(snapshot.findings[0].evidence,(('dropped',1),('discarded',0)))

    def test_clock_and_provenance_cannot_change_silently(self):
        engine=DiagnosticEngine();observation=item({});engine.evaluate(observation,now_ns=10)
        for invalid in (replace(observation,clock_domain='logical'),replace(observation,provenance='live')):
            with self.assertRaises(ValueError):engine.evaluate(invalid,now_ns=10)

    def test_source_limit_and_explicit_reset(self):
        engine=DiagnosticEngine(DiagnosticConfig(max_sources=1))
        engine.evaluate(item({'dropped':1,'discarded':0}),now_ns=10)
        with self.assertRaises(ValueError):engine.evaluate(item({},source='other'),now_ns=10)
        engine.reset()
        self.assertEqual(engine.snapshot().findings,())
        self.assertEqual(engine.snapshot().evicted,1)
        engine.evaluate(item({},source='other'),now_ns=10)

    def test_deterministic_fifo_retention_reports_eviction(self):
        engine=DiagnosticEngine(DiagnosticConfig(max_findings=1))
        result=engine.evaluate(item({'dropped':1,'discarded':0,'capacity':1,'occupancy':1}),now_ns=10)
        self.assertEqual([f.rule_id for f in result.findings],['loss'])
        self.assertEqual((result.generated,result.evicted,result.retained),(2,1,1))

    def test_independent_owners_and_concurrent_snapshots(self):
        engine=DiagnosticEngine(DiagnosticConfig(max_sources=16,max_findings=16))
        def work(index):
            result=engine.evaluate(item({'dropped':1,'discarded':0},source=str(index)),now_ns=10)
            self.assertEqual(result.received,result.accepted+result.rejected)
            return engine.snapshot()
        with ThreadPoolExecutor(max_workers=8) as pool:list(pool.map(work,range(16)))
        self.assertEqual((engine.snapshot().retained,engine.snapshot().generated),(16,16))
        other=DiagnosticEngine();self.assertEqual(other.snapshot().received,0)

    def test_invalid_inputs_are_counted_without_partial_evaluation(self):
        engine=DiagnosticEngine()
        for obs,now in ((None,1),(item({}),9),(item({}),True)):
            with self.assertRaises(ValueError):engine.evaluate(obs,now_ns=now)
        self.assertEqual((engine.snapshot().received,engine.snapshot().rejected,engine.snapshot().evaluations),(3,3,0))

    def test_missing_sample_preserves_last_known_counter_baseline(self):
        engine=DiagnosticEngine()
        engine.evaluate(item({'dropped':3,'discarded':0}),now_ns=10)
        engine.evaluate(item({},time=11),now_ns=11)
        result=engine.evaluate(item({'dropped':0,'discarded':0},time=12),now_ns=12)
        self.assertEqual([(f.rule_id,f.state) for f in result.findings],[('loss','unknown'),('counter_reset','active')])

    def test_identical_reset_observation_cannot_false_resolve_on_repeat(self):
        engine=DiagnosticEngine()
        engine.evaluate(item({'dropped':3,'discarded':0}),now_ns=10)
        observation=item({'dropped':0,'discarded':0},time=11)
        first=engine.evaluate(observation,now_ns=11)
        second=engine.evaluate(observation,now_ns=11)
        self.assertEqual(first.findings,second.findings)

    def test_counter_reset_carries_previous_and_current_evidence(self):
        engine=DiagnosticEngine()
        engine.evaluate(item({'dropped':3,'discarded':0}),now_ns=10)
        engine.evaluate(item({},time=11),now_ns=11)
        result=engine.evaluate(item({'dropped':1,'discarded':0},time=12),now_ns=12)
        self.assertEqual(result.findings[-1].evidence,(('dropped.previous',3),('dropped.current',1)))

    def test_clock_domain_is_part_of_public_finding_identity(self):
        observation=item({'dropped':1,'discarded':0})
        first=DiagnosticEngine().evaluate(observation,now_ns=10).findings[0]
        second=DiagnosticEngine().evaluate(replace(observation,clock_domain='logical'),now_ns=10).findings[0]
        self.assertNotEqual(first.finding_id,second.finding_id)
        self.assertEqual((first.clock_domain,second.clock_domain),('host_monotonic','logical'))

    def test_later_provenance_change_is_rejected_without_other_ordering_violation(self):
        engine=DiagnosticEngine();engine.evaluate(item({}),now_ns=10)
        with self.assertRaises(ValueError):engine.evaluate(item({},time=11,provenance='live'),now_ns=11)
        self.assertEqual((engine.snapshot().accepted,engine.snapshot().rejected),(1,1))

    def test_fifo_two_slots_preserves_middle_finding(self):
        engine=DiagnosticEngine(DiagnosticConfig(max_findings=2))
        result=engine.evaluate(item(dict(capacity=1,occupancy=1,dropped=1,discarded=0,decode_failures=1,integrity_failures=0)),now_ns=10)
        self.assertEqual([f.rule_id for f in result.findings],['loss','protocol_abnormality'])

    def test_resolution_carries_fresh_evidence_matching_its_timestamp(self):
        engine=DiagnosticEngine()
        engine.evaluate(item({'capacity':10,'occupancy':10}),now_ns=10)
        resolved=engine.evaluate(item({'capacity':10,'occupancy':0},time=11),now_ns=11).findings[0]
        self.assertEqual((resolved.state,resolved.last_ns),('resolved',11))
        self.assertEqual(resolved.evidence,(('capacity',10),('occupancy',0)))


if __name__=='__main__':unittest.main()
