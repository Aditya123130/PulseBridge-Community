"""The V8.5 A5 verification tools check what they say they check."""
import importlib.util
import os
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def tool(name):
    spec = importlib.util.spec_from_file_location(f'_a5_{name}', ROOT / 'tools' / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PlantedDefectTests(unittest.TestCase):
    def test_every_planted_defect_still_has_exactly_one_site(self):
        checks = tool('capture_engine_checks')
        names = [defect[0] for defect in checks.DEFECTS]
        self.assertEqual(len(names), len(set(names)))
        for name, file, original, defect, _ in checks.DEFECTS:
            with self.subTest(name=name):
                self.assertEqual((ROOT / file).read_text().count(original), 1)
                self.assertNotEqual(original, defect)

    def test_the_configured_compiler_is_used_and_recorded(self):
        # A4-R7: the results named g++ even when another compiler had built the engine.
        checks = tool('capture_engine_checks')
        with patch.dict(os.environ, CXX='clang++ -v'):
            self.assertEqual(checks.compiler(), ['clang++', '-v'])
        with patch.dict(os.environ):
            os.environ.pop('CXX', None)
            self.assertEqual(checks.compiler(), ['g++'])


if __name__ == '__main__':
    unittest.main()
