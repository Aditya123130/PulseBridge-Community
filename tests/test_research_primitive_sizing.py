"""Independent wire/limit oracles for research primitive serialization cost."""
import json
import random
import unittest
from types import MappingProxyType
from unittest.mock import patch

import pi.research_models as models


class CanonicalPrimitiveSizingTests(unittest.TestCase):
    def test_structured_payload_is_serialized_once_after_validation(self):
        value = {'a': [None, False, True, -42, 2**128-1, 1.25, 'plain', '漢😀'],
                 'b': {'quote': '"\\\n'}}
        expected = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True,
                              allow_nan=False).encode('ascii')
        original = models.json.dumps
        with patch.object(models.json, 'dumps', wraps=original) as dumps:
            self.assertEqual(models.canonical_json(value), expected)
        # Floats retain the standard formatter. Other bounded primitives need
        # exact length checks, not construction of a JSONEncoder per primitive.
        self.assertEqual(dumps.call_count, 2, 'Only the float and final complete value need the full serializer')

    def test_every_ascii_escape_unicode_and_numeric_boundary_matches_standard_json(self):
        rng = random.Random(8406)
        values = [None, False, True, 0, -1, -(2**128-1), 2**128-1,
                  -0.0, 1e-300, 1e300, '', '漢😀', '\x7f', 'x'*65536]
        values += [chr(i) for i in range(128)]
        values += [''.join(chr(rng.choice([32, 34, 92, 127, 233, 0x1f600])) for _ in range(20)) for _ in range(50)]
        for value in values:
            expected = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True,
                                  allow_nan=False).encode('ascii')
            with self.subTest(value=repr(value)[:100]):
                self.assertEqual(models.canonical_json(value, max_bytes=len(expected)), expected)
                if len(expected) > 1:
                    with self.assertRaises(models.ResearchError) as error:
                        models.canonical_json(value, max_bytes=len(expected)-1)
                    self.assertEqual(error.exception.code, 'encoded_byte_limit')

    def test_invalid_primitives_preserve_error_codes(self):
        for value, code in [(float('nan'), 'nonfinite_value'), (float('inf'), 'nonfinite_value'),
                            (-float('inf'), 'nonfinite_value'), (2**128, 'integer_limit'),
                            (-2**128, 'integer_limit'), ('\ud800', 'invalid_text'),
                            ('a\udfffz', 'invalid_text'), ('x'*65537, 'invalid_text'),
                            (object(), 'unsupported_value')]:
            with self.subTest(value=repr(value)[:80]), self.assertRaises(models.ResearchError) as error:
                models.canonical_json(value)
            self.assertEqual(error.exception.code, code)

    def test_frozen_mappings_and_tuples_preserve_canonical_bytes(self):
        value = MappingProxyType({'z': (None, True, '漢😀'), 'a': -0.0})
        self.assertEqual(models.canonical_json(value), b'{"a":-0.0,"z":[null,true,"\\u6f22\\ud83d\\ude00"]}')
