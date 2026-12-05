"""Exact JSON reservation and bounded work for recurring capture schema keys."""
import json
import random
import unittest
from unittest.mock import patch

import pi.capture as capture
from pi.capture_format import ZERO_HASH, encode_line


class FixedCaptureKeySizingTests(unittest.TestCase):
    def test_fixed_schema_keys_are_not_rescanned_for_each_record(self):
        body = dict(kind='sample', seq=1, logical_ns=42,
                    capture_id='00000000-0000-0000-0000-000000000001',
                    session_id='00000000-0000-0000-0000-000000000002',
                    generation=1, payload=dict(index=1, symbol='EURUSD', nonce=42))
        expected = len(encode_line(body, ZERO_HASH)[0])
        original = capture._string_size
        with patch.object(capture, '_string_size', wraps=original) as size:
            self.assertEqual(capture._record_size(body), expected)
        schema_keys = set(body) | set(body['payload'])
        self.assertFalse(schema_keys.intersection(call.args[0] for call in size.call_args_list),
                         'Recurring fixed schema keys should not require repeated character scans')

    def test_unknown_and_escaped_keys_preserve_exact_reservation(self):
        rng = random.Random(8401)
        keys = ['unknown', 'quote"', 'slash\\', '漢😀', '\x00', '', 'symbol']
        for index, key in enumerate(keys + [rng.choice(keys) + str(number) for number in range(100)]):
            body = dict(kind='sample', seq=index, payload={key: rng.randrange(-2**63, 2**64)})
            with self.subTest(key=key):
                self.assertEqual(capture._record_size(body), len(encode_line(body, ZERO_HASH)[0]))

    def test_key_text_used_as_value_still_uses_value_escaping(self):
        for value in ['kind', 'payload', 'symbol', 'nonce', 'movement_micro_pct', '漢😀']:
            body = dict(kind='lifecycle', payload={'state': value})
            self.assertEqual(capture._record_size(body), len(encode_line(body, ZERO_HASH)[0]))


if __name__ == '__main__':
    unittest.main()
