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


class DevelopmentVersionTests(unittest.TestCase):
    def _module(self):
        spec = importlib.util.spec_from_file_location("release_version_checks", ROOT / "tools/release_artifacts.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_stable_and_development_source_versions(self):
        module = self._module()
        for version in ("8.3.0", "8.4.0.dev1"):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "source"
                for name in module.REQUIRED:
                    path = root / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text("fixture")
                (root / "pi/version.py").write_text('__version__ = "' + version + '"\n')
                report = module.build(root, Path(tmp) / "output")
                self.assertEqual(report["version"], version)
                self.assertEqual(Path(report["archive"]).name, "PulseBridge-Community-" + version + ".zip")

    def test_invalid_or_missing_source_version_creates_no_output(self):
        module = self._module()
        for value in ('__version__ = "8.4.0.dev"', '__version__ = "../outside"', '__version__ = ""', '# missing version'):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "source"
                (root / "pi").mkdir(parents=True)
                (root / "pi/version.py").write_text(value + "\n")
                out = Path(tmp) / "output"
                with self.assertRaisesRegex(ValueError, "Unsupported software version"):
                    module.build(root, out)
                self.assertFalse(out.exists())
