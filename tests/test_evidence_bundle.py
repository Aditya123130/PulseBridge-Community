"""Evidence integrity rejection without archive extraction or implicit capture data."""
import copy
import json
import unittest
from pathlib import Path


class EvidenceBundleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pi.experiment import execute_experiment
        cls.result = execute_experiment(Path(__file__).parent / 'fixtures' / 'capture-v1-golden.jsonl')

    def test_repeat_export_exact_and_explicit_untrusted_verification(self):
        from pi.evidence import build_bundle, verify_bundle
        raw = build_bundle([self.result])
        verified = verify_bundle(raw)
        self.assertEqual(raw, build_bundle([self.result]))
        self.assertTrue(verified['integrity_verified'])
        self.assertFalse(verified['authenticated'])
        self.assertEqual(verified['trust'], 'asserted')
        self.assertEqual(verified['results'][0], self.result.to_dict())
        value = json.loads(raw)
        self.assertEqual([entry['name'] for entry in value['entries']], ['results/left.json', 'reproduction.json'])
        self.assertNotIn(b'movement_micro_pct', raw)
        self.assertNotIn(b'/home/', raw)

    def test_entry_corruption_removal_reorder_and_unknown_fields_reject(self):
        from pi.evidence import build_bundle, verify_bundle
        original = json.loads(build_bundle([self.result]))
        cases = []
        value = copy.deepcopy(original)
        value['entries'][0]['content']['execution']['complete'] = False
        cases.append(value)
        value = copy.deepcopy(original)
        value['entries'].reverse()
        cases.append(value)
        value = copy.deepcopy(original)
        value['entries'].pop()
        cases.append(value)
        value = copy.deepcopy(original)
        value['secret'] = 'unexpected'
        cases.append(value)
        value = copy.deepcopy(original)
        value['entries'][0]['name'] = '../source'
        cases.append(value)
        value = copy.deepcopy(original)
        value['entries'].append(copy.deepcopy(value['entries'][0]))
        cases.append(value)
        for value in cases:
            with self.subTest(value=value.keys()), self.assertRaises(ValueError):
                verify_bundle(json.dumps(value).encode())

    def test_unsupported_schema_duplicate_utf8_and_size_reject(self):
        from pi.evidence import verify_bundle
        for raw in (b'{"schema_version":1,"schema_version":1}', b'\xff', b'{}', b'x' * (8 * 1024 * 1024 + 1)):
            with self.assertRaises(ValueError):
                verify_bundle(raw)

    def test_population_and_comparison_requirements(self):
        from pi.evidence import build_bundle
        for values in ([], [self.result] * 3, [self.result.to_dict()]):
            with self.assertRaises(ValueError):
                build_bundle(values)
        with self.assertRaises(ValueError):
            build_bundle([self.result], comparison={})
