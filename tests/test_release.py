"""Deterministic source artifact completeness and sensitive-file exclusion."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]


class ReleaseTests(unittest.TestCase):
    def test_output_cannot_replace_source_root(self):
        spec = importlib.util.spec_from_file_location("release_artifacts", ROOT / "tools/release_artifacts.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with self.assertRaises(ValueError):
            module.build(ROOT, ROOT)

    def test_repeatable_complete_release_excludes_generated_files(self):
        spec = importlib.util.spec_from_file_location("release_artifacts", ROOT / "tools/release_artifacts.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            first = module.build(ROOT, out / "a")
            second = module.build(ROOT, out / "b")
            self.assertEqual(first["sha256"], second["sha256"])
            with zipfile.ZipFile(first["archive"]) as archive:
                names = archive.namelist()
                self.assertTrue(any(name.endswith("firmware/PulseBridgeESP32/PulseBridgeESP32.ino") for name in names))
                self.assertTrue(any(name.endswith("pi/static/app.js") for name in names))
                self.assertTrue(any(name.endswith("tests/test_protocol_v3.py") for name in names))
                self.assertFalse(any("/.git/" in name or "__pycache__" in name for name in names))
            self.assertTrue((out / "a" / "manifest.json").is_file())
