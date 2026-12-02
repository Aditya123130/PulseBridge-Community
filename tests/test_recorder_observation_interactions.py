"""Exercise legacy recorder diagnostics alongside the unchanged observation SDK."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from pi import Client, ClientConfig, InvalidStateError
from pi.recording import TraceRecorder


class RecorderObservationInteractions(unittest.TestCase):
    def config(self):
        return ClientConfig(backend="simulator", profile="fast", boot_wait=0)

    def test_observer_loss_does_not_change_selected_recorder_dispositions(self):
        with tempfile.TemporaryDirectory() as folder:
            recorder=TraceRecorder(Path(folder)/"trace.jsonl")
            try:
                with Client(self.config()) as client:
                    subscriber=client.events(capacity=1)
                    self.assertGreater(subscriber.status().dropped,0)
                    for _ in range(12):
                        sample=client.read_sample(2)
                        self.assertTrue(recorder.add({"index":sample.index,"generation":sample.generation}))
                    recorder.close()
                    self.assertEqual(recorder.telemetry()["written"],12)
                    self.assertEqual(recorder.telemetry()["dropped"],0)
                    self.assertFalse(recorder.telemetry()["writer_alive"])
                    self.assertGreaterEqual(client.read_sample(2).index,13)
                    subscriber.close()
            finally:
                recorder.close()

    def test_failed_recorder_cleanup_does_not_poison_live_observations(self):
        with tempfile.TemporaryDirectory() as folder:
            recorder=TraceRecorder(Path(folder)/"trace.jsonl")
            stream=recorder._file
            entered,release=threading.Event(),threading.Event()
            class Broken:
                def write(self,data):raise OSError("independent recorder disk failure")
                def close(self):
                    entered.set()
                    if not release.wait(10):raise RuntimeError("cleanup barrier expired")
                    stream.close()
            recorder._file=Broken()
            try:
                with Client(self.config()) as client:
                    sample=client.read_sample(2)
                    self.assertTrue(recorder.add({"index":sample.index}))
                    recorder._done.set()
                    self.assertTrue(entered.wait(2))
                    with patch.object(recorder._thread,"join",return_value=None):
                        recorder.close()
                    telemetry=recorder.telemetry()
                    self.assertEqual(telemetry["error"],"independent recorder disk failure")
                    self.assertIn("cleanup",telemetry["shutdown_error"])
                    self.assertEqual(telemetry["pending"],0)
                    self.assertGreater(client.read_sample(2).index,sample.index)
                    observed=client.observability()
                    self.assertEqual(observed.health,"active")
                    self.assertEqual(observed.counters["transport_failures"],0)
                    self.assertIsNone(client.failure)
                    # Bad event metadata must not escape its bounded schema or
                    # interfere with independent recorder/error ownership.
                    with self.assertRaises(ValueError):
                        client._observations.event("session_active",details=(("count",),))
                    self.assertGreater(client.read_sample(2).index,sample.index)
            finally:
                release.set();recorder.close()
            self.assertTrue(stream.closed)
            self.assertFalse(recorder.telemetry()["writer_alive"])

    def test_restart_keeps_recorded_generation_tags_and_observers_separate(self):
        with tempfile.TemporaryDirectory() as folder:
            recorder=TraceRecorder(Path(folder)/"trace.jsonl")
            client=Client(self.config())
            try:
                client.open()
                first=client.observability()
                old=client.events(capacity=16)
                for _ in range(3):
                    sample=client.read_sample(2)
                    self.assertTrue(recorder.add({"generation":sample.generation,"index":sample.index}))
                client.close();client.open()
                second=client.observability()
                self.assertNotEqual(first.session_id,second.session_id)
                self.assertEqual((first.generation,second.generation),(1,2))
                while old.status().pending:
                    self.assertEqual(old.get(timeout=0).generation,1)
                with self.assertRaises(InvalidStateError):old.get(timeout=0)
                for _ in range(3):
                    sample=client.read_sample(2)
                    self.assertTrue(recorder.add({"generation":sample.generation,"index":sample.index}))
            finally:
                client.close();recorder.close()
            rows=[json.loads(line) for line in recorder.path.read_text().splitlines()]
            self.assertEqual([row["generation"] for row in rows],[1,1,1,2,2,2])
            telemetry=recorder.telemetry()
            self.assertEqual((telemetry["written"],telemetry["dropped"],telemetry["pending"]),(6,0,0))
