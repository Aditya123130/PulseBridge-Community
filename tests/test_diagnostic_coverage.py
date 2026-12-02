"""Phase 5 entry regressions with literal, independent evidence/lifecycle oracles."""
from dataclasses import replace
import unittest

from pi import DiagnosticConfig, DiagnosticEngine, DiagnosticObservation
from pi.capture_models import CaptureSummary
from pi.diagnostic_inputs import observe
from pi.replay_models import ReplayStatus


def observation(values, *, source='a', generation=1, stamp=10):
    return DiagnosticObservation('acquisition', source, generation, stamp, 'simulated', values)


class DiagnosticCoverageTests(unittest.TestCase):
    def test_summary_missing_session_preserves_missing_provenance(self):
        summary = CaptureSummary('capture', None, 1, 0, False, False, True, 0, -1)
        item = observe(summary, timestamp_ns=0, source_id='legacy-owner')
        self.assertEqual((item.source_id, dict(item.identities), item.provenance),
                         ('legacy-owner', {'capture_id': 'capture'}, 'historical'))
        self.assertEqual(dict(item.values), {'complete': False, 'integrity_verified': False})

    def test_summary_missing_identity_rejects_without_override(self):
        summary = CaptureSummary(None, None, 1, 0, False, False, True, 0, -1)
        with self.assertRaisesRegex(ValueError, 'source identity'):
            observe(summary, timestamp_ns=0)
        with self.assertRaisesRegex(ValueError, 'source identity'):
            observe(summary, timestamp_ns=0, source_id='override')
        with self.assertRaisesRegex(ValueError, 'source identity'):
            observe(replace(summary, generation=None), timestamp_ns=0, source_id='owner')

    def test_unprepared_replay_has_no_invented_capture_provenance(self):
        status = ReplayStatus('r', 0, 'new', None, None, 0, 0, 0, None,
                              0, 0, 0, 0, 0, 0, 0, 0, None, None,
                              False, False, False, None, None, None)
        item = observe(status, timestamp_ns=0)
        self.assertEqual((item.kind, item.provenance, dict(item.identities)),
                         ('replay', 'decoded_replay', {}))
        self.assertIsNone(item.values['eligible'])
        result = DiagnosticEngine(DiagnosticConfig(rules=('replay_accounting',))).evaluate(item, now_ns=0)
        self.assertEqual((result.findings, result.skipped, result.accepted), ((), 1, 1))

    def test_invalid_observation_types_and_excess_maps_reject(self):
        base = observation({})
        for changes in ({'kind': []}, {'provenance': []}, {'clock_domain': []},
                        {'values': {str(i): 0 for i in range(7)}},
                        {'identities': {str(i): 'x' for i in range(9)}},
                        {'identities': {1: 'x'}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(base, **changes)
        self.assertEqual(dict(replace(base, identities=None).identities), {})

    def test_import_rejects_non_mapping_and_non_string_field(self):
        for data in ([], {1: 'x'}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                DiagnosticObservation.from_dict(data)
        with self.assertRaises(ValueError):
            DiagnosticConfig.from_dict({1: 'x'})

    def test_repeated_import_deduplicates_and_retains_asserted_origin(self):
        original = DiagnosticObservation('fault', 'f', 1, 10, 'fault_experiment',
                                         {'source_omitted': 1, 'source_altered': 0, 'source_duplicated': 0})
        first = DiagnosticObservation.from_dict(original.to_dict())
        second = DiagnosticObservation.from_dict(first.to_dict())
        engine = DiagnosticEngine(DiagnosticConfig(rules=('intentional_fault',)))
        engine.evaluate(first, now_ns=10)
        result = engine.evaluate(second, now_ns=10)
        self.assertEqual((result.generated, result.deduplicated, result.retained), (1, 1, 1))
        finding = result.findings[0]
        self.assertEqual((finding.provenance, finding.severity), ('imported', 'info'))
        self.assertEqual(finding.identities, (('asserted_provenance', 'fault_experiment'),))
        self.assertEqual(finding.evidence, (('source_omitted', 1), ('source_altered', 0), ('source_duplicated', 0)))

    def test_generation_supersession_is_limited_to_owner_and_unresolved(self):
        engine = DiagnosticEngine(DiagnosticConfig(rules=('queue_pressure', 'loss')))
        engine.evaluate(observation({'capacity': 1, 'occupancy': 1, 'dropped': 1, 'discarded': 0}), now_ns=10)
        engine.evaluate(observation({'capacity': 1, 'occupancy': 0, 'dropped': 1, 'discarded': 0}, stamp=11), now_ns=11)
        engine.evaluate(observation({'dropped': 1, 'discarded': 0}, source='b'), now_ns=11)
        result = engine.evaluate(observation({}, generation=2, stamp=12), now_ns=12)
        self.assertEqual([(f.source_id, f.rule_id, f.state) for f in result.findings],
                         [('a', 'queue_pressure', 'resolved'), ('a', 'loss', 'superseded'), ('b', 'loss', 'active')])
        self.assertEqual((result.resolved, result.generated, result.evicted), (1, 3, 0))

    def test_stale_resolution_uses_fresh_delivery_age(self):
        engine = DiagnosticEngine(DiagnosticConfig(rules=('stale',), max_age_ns=5))
        first = engine.evaluate(observation({}), now_ns=16).findings[0]
        result = engine.evaluate(observation({}, stamp=17), now_ns=17)
        self.assertEqual((result.findings[0].state, result.findings[0].last_ns,
                          result.findings[0].evidence, result.resolved),
                         ('resolved', 17, (('delivery_age_ns', 0),), 1))
        self.assertEqual(result.findings[0].finding_id, first.finding_id)

    def test_reset_resolution_requires_distinct_comparable_observation(self):
        engine = DiagnosticEngine(DiagnosticConfig(rules=('loss', 'counter_reset')))
        engine.evaluate(observation({'dropped': 3, 'discarded': 0}), now_ns=10)
        reset = observation({'dropped': 1, 'discarded': 0}, stamp=11)
        engine.evaluate(reset, now_ns=11)
        repeated = engine.evaluate(reset, now_ns=11)
        self.assertEqual([(f.rule_id, f.state) for f in repeated.findings],
                         [('loss', 'unknown'), ('counter_reset', 'active')])
        result = engine.evaluate(observation({'dropped': 1, 'discarded': 0}, stamp=12), now_ns=12)
        self.assertEqual([(f.rule_id, f.state, f.evidence) for f in result.findings],
                         [('loss', 'active', (('dropped', 1), ('discarded', 0))),
                          ('counter_reset', 'resolved', (('reset_detected', False),))])
        self.assertEqual(result.resolved, 1)

    def test_fifo_update_does_not_refresh_retention_priority(self):
        engine = DiagnosticEngine(DiagnosticConfig(rules=('loss',), max_findings=2))
        engine.evaluate(observation({'dropped': 1, 'discarded': 0}), now_ns=10)
        engine.evaluate(observation({'dropped': 1, 'discarded': 0}, source='b'), now_ns=10)
        engine.evaluate(observation({'dropped': 2, 'discarded': 0}, stamp=11), now_ns=11)
        result = engine.evaluate(observation({'dropped': 1, 'discarded': 0}, source='c'), now_ns=11)
        self.assertEqual([f.source_id for f in result.findings], ['b', 'c'])
        self.assertEqual((result.received, result.generated, result.deduplicated, result.evicted, result.retained), (4, 3, 1, 1, 2))
        engine.reset()
        reset = engine.snapshot()
        self.assertEqual((reset.received, reset.accepted, reset.evicted, reset.retained, reset.sources, reset.high_water_findings), (4, 4, 3, 0, 0, 2))

    def test_backward_now_and_identity_change_reject_without_mutation(self):
        engine = DiagnosticEngine(DiagnosticConfig(rules=('loss',)))
        base = observation({'dropped': 1, 'discarded': 0})
        before = engine.evaluate(base, now_ns=20)
        for invalid, now in ((replace(base, timestamp_ns=11), 19),
                             (replace(base, timestamp_ns=11, identities={'session_id': 'different'}), 21),
                             (replace(base, timestamp_ns=11, clock_domain='logical'), 21)):
            with self.assertRaises(ValueError):
                engine.evaluate(invalid, now_ns=now)
        after = engine.snapshot()
        self.assertEqual((after.received, after.accepted, after.rejected, after.evaluations), (4, 1, 3, 1))
        self.assertEqual((after.findings, after.fingerprint), (before.findings, before.fingerprint))

    def test_public_findings_accept_bool_none_and_printable_text_evidence(self):
        result = DiagnosticEngine().evaluate(observation({'dropped': 1, 'discarded': 0}), now_ns=10)
        finding = replace(result.findings[0], evidence=(('flag', True), ('missing', None), ('state', 'closed')))
        self.assertEqual(finding.evidence, (('flag', True), ('missing', None), ('state', 'closed')))
        with self.assertRaises(ValueError):
            replace(result, findings=object())
        with self.assertRaises(ValueError):
            replace(finding, evidence=((1, 0),))


if __name__ == '__main__':
    unittest.main()
