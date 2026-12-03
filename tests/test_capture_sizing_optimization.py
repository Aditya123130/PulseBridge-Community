"""Exact reservation equivalence and a deterministic producer-cost guard."""
import json
import random
import unittest
from unittest.mock import patch

import pi.capture as capture


class CaptureSizingOptimizationTests(unittest.TestCase):
    def test_plain_ascii_sizing_avoids_per_character_python_conversion(self):
        # Profiled hot path: UUIDs, keys and ordinary symbols. This is an
        # operation-count regression, not a brittle elapsed-time assertion.
        with patch.object(capture, 'ord', wraps=ord, create=True) as conversion:
            self.assertEqual(capture._string_size('ordinary-ascii-' * 200), 3002)
        self.assertEqual(conversion.call_count, 0)

    def test_sizing_matches_json_for_escaping_unicode_and_seeded_inputs(self):
        rng = random.Random(832)
        values = ['', 'plain', 'quote"', 'slash\\', '\x00\b\f\n\r\t\x1f\x7f',
                  'é漢😀', '\ud800', 'x' * 4096]
        values += [chr(code) for code in range(128)]
        values += [''.join(chr(rng.randrange(0x110000)) for _ in range(32))
                   for _ in range(100)]
        for value in values:
            with self.subTest(value=repr(value)):
                expected = len(json.dumps(value, ensure_ascii=True).encode('ascii'))
                self.assertEqual(capture._string_size(value), expected)


if __name__ == '__main__':
    unittest.main()
