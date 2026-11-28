"""Bounded raw recording and independently checked full-run statistics."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pi"))


class RecordingTests(unittest.TestCase):
    def test_full_run_statistics_use_all_samples(self):
        from measurements import summarize
        result = summarize([1, 2, 3, 100])
        self.assertEqual(result["n"], 4)
        self.assertEqual(result["avg"], 26.5)
        self.assertEqual(result["p50"], 2.5)
        self.assertAlmostEqual(result["p99"], 97.09)

    def test_nonfinite_samples_fail_closed(self):
        from measurements import summarize
        for values in ([float("nan")], [float("inf")], [-1], [True]):
            with self.subTest(values=values), self.assertRaises(ValueError):
                summarize(values)

    def test_trace_drains_and_close_is_idempotent(self):
        from recording import TraceRecorder
        with tempfile.TemporaryDirectory() as tmp:
            recorder = TraceRecorder(Path(tmp) / "trace.jsonl")
            for i in range(20):
                self.assertTrue(recorder.add({"index": i}))
            recorder.close()
            recorder.close()
            self.assertFalse(recorder.add({"index": 99}))
            rows = [json.loads(line) for line in recorder.path.read_text().splitlines()]
            self.assertEqual([r["index"] for r in rows], list(range(20)))
            self.assertEqual(recorder.telemetry()["written"], 20)
            self.assertEqual(recorder.telemetry()["pending"], 0)

    def test_trace_disk_failure_is_explicit_and_bounded(self):
        from recording import TraceRecorder
        with tempfile.TemporaryDirectory() as tmp:
            recorder = TraceRecorder(Path(tmp) / "trace.jsonl", capacity=2)
            with patch.object(recorder, "_write", side_effect=OSError("disk full")):
                recorder.add({"index": 1})
                recorder.close()
            self.assertIn("disk full", recorder.telemetry()["error"])
            self.assertEqual(recorder.telemetry()["dropped"], 1)

    def test_oversized_record_is_rejected_without_unbounded_queue_storage(self):
        from recording import TraceRecorder
        with tempfile.TemporaryDirectory() as tmp:
            recorder = TraceRecorder(Path(tmp) / "trace.jsonl")
            try:
                self.assertFalse(recorder.add({"value": "x" * 9000}))
                self.assertEqual(recorder.telemetry()["dropped"], 1)
            finally:
                recorder.close()

    def test_trace_saturation_counts_rejection(self):
        from recording import TraceRecorder
        with tempfile.TemporaryDirectory() as tmp:
            # Gate the writer deterministically, not by sleeping.
            import threading
            gate, entered = threading.Event(), threading.Event()
            recorder = TraceRecorder(Path(tmp) / "trace.jsonl", capacity=1)
            original = recorder._write
            def blocked(row):
                entered.set()
                gate.wait(2)
                original(row)
            try:
                with patch.object(recorder, "_write", side_effect=blocked):
                    self.assertTrue(recorder.add({"index": 1}))
                    self.assertTrue(entered.wait(1))
                    self.assertTrue(recorder.add({"index": 2}))
                    self.assertFalse(recorder.add({"index": 3}))
                    gate.set()
                    recorder.close()
                self.assertEqual(recorder.telemetry()["dropped"], 1)
            finally:
                gate.set()
                recorder.close()


if __name__ == "__main__":
    unittest.main()
