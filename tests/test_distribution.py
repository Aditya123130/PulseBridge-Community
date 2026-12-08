"""Version/packaging contract and source-mode CLI."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pi"))


class DistributionTests(unittest.TestCase):
    def test_installed_runtime_default_output_is_user_working_directory(self):
        from unittest.mock import patch
        from app import arguments
        with patch("app.Path.cwd", return_value=Path("/tmp/user-research")):
            self.assertEqual(arguments([]).out, Path("/tmp/user-research/runs"))


    def test_version_source_and_visible_metadata_agree(self):
        from version import __version__
        self.assertEqual(__version__, "8.4.0.dev1")
        for name in ("README.md", "CHANGELOG.md", "CITATION.cff"):
            self.assertIn(__version__, (ROOT / name).read_text())
        self.assertIn("version", (ROOT / "pyproject.toml").read_text())
        self.assertIn(__version__, (ROOT / "firmware/PulseBridgeESP32/version.h").read_text())

    def test_subcommand_help_exposes_real_options(self):
        result = subprocess.run([sys.executable, "-m", "pi.cli", "run", "--help"],
                                cwd=ROOT, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0)
        self.assertIn("--board-profile", result.stdout)

    def test_cli_version_does_not_open_serial(self):
        result = subprocess.run([sys.executable, "-m", "pi.cli", "--version"],
                                cwd=ROOT, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("8.4.0.dev1", result.stdout)

    def test_no_git_executable_still_produces_hashed_measurements(self):
        from unittest.mock import patch
        import software_benchmark
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(software_benchmark.subprocess, "run", side_effect=FileNotFoundError("git")), \
                 patch.object(software_benchmark.platform, "platform", return_value="test platform"):
                result = software_benchmark.run(Path(tmp) / "result.json", samples=100, repeats=1)
            self.assertIsNone(result["source_commit"])
            self.assertIsNone(result["source_dirty"])
            self.assertTrue(result["source_digest"])

    def test_optional_git_status_failure_does_not_abort_measurements(self):
        from unittest.mock import patch
        import software_benchmark
        with tempfile.TemporaryDirectory() as tmp:
            head = subprocess.CompletedProcess([], 0, stdout="a" * 40)
            with patch.object(software_benchmark.subprocess, "run",
                              side_effect=[head, subprocess.TimeoutExpired("git", 2)]), \
                 patch.object(software_benchmark.platform, "platform", return_value="test platform"):
                result = software_benchmark.run(Path(tmp) / "result.json", samples=100, repeats=1)
            self.assertIsNone(result["source_dirty"])
            self.assertTrue(result["source_digest"])

    def test_benchmark_cli_writes_machine_readable_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "results.json"
            result = subprocess.run([sys.executable, "-m", "pi.cli", "benchmark",
                                     "--samples", "100", "--repeats", "1", "--out", str(out)],
                                    cwd=ROOT, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(out.read_text())
            self.assertFalse(data["physical_hardware_tested"])
            self.assertTrue(data["source_digest"])
            git = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--is-inside-work-tree"],
                                 capture_output=True, text=True, timeout=5)
            if git.returncode == 0:
                self.assertIsInstance(data["source_dirty"], bool)
            else:
                self.assertIsNone(data["source_dirty"])
            self.assertEqual(data["measurements"]["binary_parser"]["samples_per_repeat"], 100)
