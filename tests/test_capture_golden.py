"""Literal valid version-one chain; expected bytes are not made by the codec."""
import hashlib
import json
from pathlib import Path
import unittest

from pi.capture_format import CaptureReader, encode_line, ZERO_HASH

FIXTURE = Path(__file__).parent / 'fixtures' / 'capture-v1-golden.jsonl'


class CaptureGoldenTests(unittest.TestCase):
    def test_complete_fixed_identity_unicode_chain_has_exact_bytes(self):
        raw = FIXTURE.read_bytes()
        self.assertEqual(len(raw), 1476)
        self.assertEqual(hashlib.sha256(raw).hexdigest(),
                         '4291b3147ba873f55c098a6591b901e984ec5ff71ebeac6a08a98d851ac21ba5')
        self.assertIn(b'boot-\\u03b1', raw)
        self.assertIn(b'\\u03a9\\u26a1', raw)
        previous = ZERO_HASH
        for expected in raw.splitlines(keepends=True):
            body = json.loads(expected)['data']
            actual, previous = encode_line(body, previous)
            self.assertEqual(actual, expected)
        self.assertEqual(previous, '96841f46bb0501331f71647581d877821785e958b79670b2cb01df240fec4d85')

    def test_literal_valid_capture_verifies_units_identity_and_samples(self):
        reader = CaptureReader(FIXTURE)
        summary = reader.verify()
        self.assertTrue(summary.complete)
        self.assertTrue(summary.integrity_verified)
        self.assertFalse(summary.legacy)
        self.assertEqual((summary.records, summary.last_sequence, summary.generation), (1, 1, 2))
        self.assertEqual(summary.capture_id, '11111111-1111-4111-8111-111111111111')
        self.assertEqual(summary.session_id, '22222222-2222-4222-8222-222222222222')
        record, = reader.records()
        self.assertEqual((record.seq, record.logical_ns, record.kind), (1, 42, 'sample'))
        self.assertEqual(record.payload['symbol'], 'Ω⚡')
        self.assertEqual(record.payload['boot_id'], 'boot-α')
        self.assertEqual(record.payload['movement_micro_pct'], -1250000)
        self.assertEqual(record.payload['latency_ns'], 2345000)
        self.assertEqual(record.payload['nonce'], 4294967295)
        with self.assertRaises(TypeError):
            record.payload['index'] = 0


if __name__ == '__main__':
    unittest.main()
