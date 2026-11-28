"""Run developer examples from an installed wheel outside the checkout."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class InstalledSDKTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="pulsebridge-installed-sdk-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.directory = Path(cls.temp.name)
        cls.execution = cls.directory / "execution"
        cls.execution.mkdir()
        cls.env = os.environ.copy()
        cls.env.pop("PYTHONPATH", None)
        build = subprocess.run([sys.executable, "-m", "build", "--wheel",
                                "--outdir", str(cls.directory / "dist")],
                               cwd=ROOT, env=cls.env, capture_output=True, text=True)
        if build.returncode:
            raise AssertionError(build.stdout + build.stderr)
        wheel = next((cls.directory / "dist").glob("*.whl"))
        install = subprocess.run([sys.executable, "-m", "pip", "install", "--no-deps",
                                  "--no-compile", "--target", str(cls.execution), str(wheel)],
                                 cwd=cls.directory, env=cls.env, capture_output=True, text=True)
        if install.returncode:
            raise AssertionError(install.stdout + install.stderr)

    def run_example(self, name, *args):
        source = ROOT / "examples" / name
        self.assertTrue(source.is_file(), str(source))
        script = self.execution / name
        shutil.copyfile(source, script)
        result = subprocess.run([sys.executable, str(script), *args], cwd=self.execution,
                                env=self.env, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def test_public_imports_resolve_to_installed_wheel(self):
        result = subprocess.run([sys.executable, "-c",
                                 "import pulsebridge; print(pulsebridge.__file__)"],
                                cwd=self.execution, env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(Path(result.stdout.strip()).is_relative_to(self.execution))

    def test_simulated_acquisition_example(self):
        result = self.run_example("simulated_acquisition.py", "--samples", "2")
        report = json.loads(result.stdout)
        self.assertEqual(len(report["samples"]), 2)
        self.assertEqual(report["samples"][0]["source_kind"], "software_fixture")
        self.assertGreaterEqual(report["metrics"]["accepted"], 2)

    def test_device_discovery_example(self):
        report = json.loads(self.run_example("device_discovery.py").stdout)
        self.assertIsInstance(report, list)

    def test_physical_setup_help_requires_no_hardware(self):
        result = self.run_example("serial_acquisition.py", "--help")
        self.assertIn("--port", result.stdout)

    def test_custom_transport_example_without_file_descriptor(self):
        report = json.loads(self.run_example("custom_transport.py").stdout)
        self.assertEqual(report["sample"]["source_kind"], "custom")
        self.assertEqual(report["sample"]["boot_id"], "00000042")
        self.assertTrue(report["closed"])
