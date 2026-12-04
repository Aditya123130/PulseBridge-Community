"""Replay queue byte budgets must not compute unused integrity digests."""
import hashlib
import json
import random
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from pi import CaptureRecord
import pi.capture_format as codec
from pi.replay_source import record_bytes


class ReplayByteSizingTests(unittest.TestCase):
    def test_queue_size_calculation_does_not_hash_the_record(self):
        record = CaptureRecord(1, 42, 'lifecycle', {'state': 'active'},
                               '00000000-0000-0000-0000-000000000001',
                               '00000000-0000-0000-0000-000000000002', 1)
        expected = self.reference(record)
        with patch.object(hashlib, 'sha256', wraps=hashlib.sha256) as digest:
            self.assertEqual(record_bytes(record), expected)
        self.assertEqual(digest.call_count, 0, 'Queue accounting needs exact byte length, not a discarded hash')

    @staticmethod
    def reference(record):
        body = dict(kind=record.kind, seq=record.seq, logical_ns=record.logical_ns,
                    capture_id=record.capture_id, session_id=record.session_id,
                    generation=record.generation, payload=dict(record.payload))
        canonical = json.dumps(body, sort_keys=True, separators=(',', ':'),
                               ensure_ascii=True, allow_nan=False).encode('utf-8')
        digest = hashlib.sha256(codec.ZERO_HASH.encode('ascii') + b'\n' + canonical).hexdigest()
        return len(json.dumps(dict(data=body, sha256=digest), sort_keys=True,
                              separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('utf-8')) + 1

    def test_lengths_match_encoded_envelopes_for_unicode_and_integer_boundaries(self):
        rng = random.Random(8404)
        values = ['', 'quote"\\', '\x00\n', '漢😀', -(1 << 63), (1 << 64)-1,
                  None, False]
        for index, value in enumerate(values + [rng.randrange(-2**63, 2**64) for _ in range(30)]):
            record = CaptureRecord(index+1, index, 'sample', {'value': value}, None, None, None)
            self.assertEqual(record_bytes(record), self.reference(record))

    def test_nested_frozen_mappings_preserve_existing_rejection(self):
        record = CaptureRecord(1, 0, 'sample', {'value': {'nested': 1}}, None, None, None)
        with self.assertRaises(TypeError):
            record_bytes(record)

    def test_nonfinite_values_still_fail_before_budget_accounting(self):
        for value in [float('nan'), float('inf'), -float('inf')]:
            record = SimpleNamespace(kind='sample', seq=1, logical_ns=0, capture_id=None,
                                     session_id=None, generation=None, payload={'value': value})
            with self.subTest(value=value), self.assertRaises(ValueError):
                record_bytes(record)
