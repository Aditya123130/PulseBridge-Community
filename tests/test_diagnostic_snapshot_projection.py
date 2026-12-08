"""Frozen diagnostic finding projection preserves exact original fingerprints."""
from dataclasses import asdict
import hashlib
import json
import unittest
from unittest.mock import patch

from pi import DiagnosticConfig, DiagnosticEngine, DiagnosticObservation
import pi.diagnostics as diagnostics


class DiagnosticSnapshotProjectionTests(unittest.TestCase):
    def observation(self, **changes):
        data = dict(kind='acquisition', source_id='source"\\', generation=1,
                    timestamp_ns=10, provenance='simulated',
                    values=dict(capacity=100, occupancy=90, dropped=1, discarded=0,
                                decode_failures=1, integrity_failures=0),
                    identities={'session_id': 'quoted"\\identity'}, clock_domain='logical')
        data.update(changes)
        return DiagnosticObservation(**data)

    def expected(self, engine, snapshot):
        data = {'config': engine.config.to_dict(),
                'findings': [asdict(value) for value in snapshot.findings]}
        encoded = json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')
        return hashlib.sha256(encoded).hexdigest()

    def test_snapshot_does_not_deep_copy_already_frozen_findings(self):
        engine = DiagnosticEngine()
        engine.evaluate(self.observation(), now_ns=10)
        with patch.object(diagnostics, 'asdict', wraps=asdict, create=True) as copying:
            result = engine.snapshot()
        self.assertEqual(result.fingerprint, self.expected(engine, result))
        self.assertEqual(copying.call_count, 0, 'Frozen findings need field projection, not recursive copies')

    def test_all_state_transitions_keep_original_canonical_fingerprint(self):
        engine = DiagnosticEngine(DiagnosticConfig(max_age_ns=5, max_findings=16))
        observations = [self.observation(), self.observation(timestamp_ns=20, values={}),
                        self.observation(timestamp_ns=30, values={'capacity':100, 'occupancy':0}),
                        self.observation(generation=2, timestamp_ns=40),
                        self.observation(generation=2, timestamp_ns=50, values={'dropped':0, 'discarded':0})]
        for observation in observations:
            for now in [observation.timestamp_ns, observation.timestamp_ns+6]:
                result = engine.evaluate(observation, now_ns=now)
                self.assertEqual(result.fingerprint, self.expected(engine, result))
        engine.reset()
        result = engine.snapshot()
        self.assertEqual(result.fingerprint, self.expected(engine, result))
        self.assertEqual(result.retained, 0)

    def test_returned_finding_values_remain_detached_and_immutable(self):
        identities = {'session_id':'old'}
        observation = self.observation(identities=identities)
        engine = DiagnosticEngine()
        first = engine.evaluate(observation, now_ns=10)
        saved = asdict(first)
        identities['session_id'] = 'new'
        engine.evaluate(self.observation(generation=2, timestamp_ns=20, identities={'session_id':'old'}), now_ns=20)
        self.assertEqual(asdict(first), saved)
        self.assertIsInstance(first.findings[0].identities, tuple)
        self.assertIsInstance(first.findings[0].evidence, tuple)
        self.assertIsInstance(first.findings[0].threshold, tuple)
