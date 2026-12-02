import importlib.util
import unittest


class ResearchModelTests(unittest.TestCase):
    def core(self):
        self.assertIsNotNone(importlib.util.find_spec('pi.research_models'), 'strict shared research model missing')
        from pi import research_models
        return research_models

    def test_canonical_known_vector_and_roundtrip(self):
        core = self.core()
        self.assertEqual(core.canonical_json({'z': [True, None], 'a': 'é'}), b'{"a":"\\u00e9","z":[true,null]}')
        self.assertEqual(core.parse_json(b'{"n":18446744073709551617}'), {'n': 18446744073709551617})

    def test_duplicate_nonfinite_utf8_depth_and_byte_bounds(self):
        core = self.core()
        for raw in (b'{"x":1,"x":2}', b'{"x":NaN}', b'"\xff"', b'['*30+b'0'+b']'*30):
            with self.subTest(raw=raw), self.assertRaises(core.ResearchError):
                core.parse_json(raw)
        with self.assertRaises(core.ResearchError):
            core.canonical_json({'large': 'x'*100}, max_bytes=10)
        with self.assertRaises(core.ResearchError):
            core.parse_json(b'{}', max_bytes=1)

    def test_untrusted_objects_and_cycles_never_stringified(self):
        core = self.core()
        class Hostile:
            def __str__(self):
                self.fail('untrusted conversion')
        for value in ({Hostile(): 1}, Hostile(), float('inf'), 1 << 129):
            with self.assertRaises(core.ResearchError):
                core.canonical_json(value)
        cycle = []
        cycle.append(cycle)
        with self.assertRaises(core.ResearchError):
            core.canonical_json(cycle)


if __name__ == '__main__':
    unittest.main()
