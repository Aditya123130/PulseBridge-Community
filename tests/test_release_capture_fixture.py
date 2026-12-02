"""Source qualification must ship the literal golden capture used by its tests."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]


class GoldenFixtureDistribution(unittest.TestCase):
    def test_source_archive_contains_byte_exact_capture_fixture(self):
        spec = importlib.util.spec_from_file_location('release_artifacts', ROOT/'tools/release_artifacts.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        relative = 'tests/fixtures/capture-v1-golden.jsonl'
        original = (ROOT/relative).read_bytes()
        with tempfile.TemporaryDirectory() as directory:
            report = module.build(ROOT, Path(directory)/'source')
            manifest = json.loads(Path(report['manifest']).read_text())
            self.assertIn(relative, manifest)
            self.assertEqual(manifest[relative], hashlib.sha256(original).hexdigest())
            with zipfile.ZipFile(report['archive']) as archive:
                name = 'PulseBridge-Community-'+report['version']+'/'+relative
                self.assertEqual(archive.read(name), original)
                self.assertFalse(any('__pycache__' in n or '/.git/' in n for n in archive.namelist()))


if __name__ == '__main__':
    unittest.main()
