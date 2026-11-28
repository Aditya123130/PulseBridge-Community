"""Hardware experiment report behavior with explicitly mocked child summaries."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from pi import benchmark


class BenchmarkReporting(unittest.TestCase):
    def options(self, directory):
        return ["--board-profile", "1", "--repeats", "1", "--seconds", "1",
                "--profiles", "compat", "fast", "--output-modes", "off", "--out", directory]

    def test_qualified_runs_and_separate_profile_statistics(self):
        with tempfile.TemporaryDirectory() as directory:
            def child(command, **kwargs):
                target = Path(command[command.index("--out") + 1])
                target.mkdir()
                value = 20 if command[command.index("--profile") + 1] == "fast" else 30
                summary = dict(eligible=True, physical_measurements_present=False,
                               throughput=100., stages={"latency_us": dict(p50=value, p95=value+1, p99=value+2)})
                (target / "summary.json").write_text(json.dumps(summary))
                return subprocess.CompletedProcess(command, 0)
            with patch.object(benchmark.subprocess, "run", side_effect=child), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(benchmark.main(self.options(directory)), 0)
            report = json.loads(next(Path(directory).glob("benchmark_*/comparison.json")).read_text())
            self.assertEqual(len(report["runs"]), 2)
            self.assertFalse(report["physical_measurements_present"])
            self.assertEqual(report["groups"]["fast/off"]["p50_us"]["median"], 20)
            self.assertEqual(report["groups"]["compat/off"]["p50_us"]["median"], 30)

    def test_timeout_and_missing_summary_are_retained_as_failures(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(benchmark.subprocess, "run", side_effect=subprocess.TimeoutExpired("mock child", 1)), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(benchmark.main(self.options(directory)), 1)
            report = json.loads(next(Path(directory).glob("benchmark_*/comparison.json")).read_text())
            self.assertEqual([row["returncode"] for row in report["runs"]], [124, 124])
            self.assertTrue(all(not row["result"]["eligible"] for row in report["runs"]))
            self.assertTrue(all(group["qualified_runs"] == 0 for group in report["groups"].values()))

    def test_interrupt_preserves_partial_report(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(benchmark.subprocess, "run", side_effect=KeyboardInterrupt), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(benchmark.main(self.options(directory)), 1)
            report = json.loads(next(Path(directory).glob("benchmark_*/comparison.json")).read_text())
            self.assertTrue(report["interrupted"])

    def test_invalid_schedule_is_rejected(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stopped:
            benchmark.main(["--board-profile", "1", "--repeats", "31"])
        self.assertEqual(stopped.exception.code, 2)

    def test_statistics_empty_single_and_repeated_population(self):
        self.assertIsNone(benchmark.run_statistics([]))
        self.assertIsNone(benchmark.run_statistics([1])["mean_ci95"])
        result = benchmark.run_statistics([1., 2., 3.])
        self.assertEqual(result["median"], 2.)
        self.assertLessEqual(result["mean_ci95"][0], result["mean_ci95"][1])
