"""Permanent regressions for independent review findings on real SDK workers."""
import threading
import unittest
from unittest.mock import patch

from pi import Client, ClientConfig, ConnectionError
from pi.errors import InvalidStateError
from pi.transport import SerialWorker


class ReviewRegressions(unittest.TestCase):
    def client(self, **kwargs):
        client = Client(ClientConfig(backend="simulator", boot_wait=0), **kwargs)
        self.addCleanup(client.close)
        return client

    def test_close_idle_client_closes_and_wakes_subscription(self):
        client = self.client()
        subscriber = client.events()
        client.close()
        with self.assertRaises(InvalidStateError):
            subscriber.get(timeout=0)
        self.assertTrue(subscriber.status().closed)

    def test_ready_release_follows_connection_publication(self):
        client = self.client()
        original = SerialWorker.__init__
        at_signal = []
        def initialize(worker, *args, **kwargs):
            original(worker, *args, **kwargs)
            signal = worker.ready.set
            def ready():
                at_signal.append(client.observability())
                signal()
            worker.ready.set = ready
        with patch.object(SerialWorker, "__init__", initialize), client:
            self.assertEqual(at_signal[0].counters["connections"], 1)

    def test_output_worker_failure_is_visible_without_exception_text(self):
        client = self.client()
        release = threading.Event()
        self.addCleanup(release.set)
        def fail(worker):
            if not release.wait(5):
                raise RuntimeError("barrier expired")
            raise RuntimeError("private output error")
        with patch.object(SerialWorker, "_consume_output", fail):
            client.open()
            subscriber = client.events()
            release.set()
            client.close()
        events = []
        while True:
            try:
                events.append(subscriber.get(timeout=1))
            except InvalidStateError:
                break
        self.assertIn("worker_failure", [e.kind for e in events])
        self.assertIn("session_stopping", [e.kind for e in events])
        self.assertNotIn("private output", repr(events))

    def test_failed_factory_is_observed_and_no_resources_are_fabricated(self):
        def fail():
            raise OSError("private path")
        client = self.client(transport_factory=fail)
        with self.assertRaises(ConnectionError):
            client.open(timeout=.1)
        snapshot = client.observability()
        self.assertEqual(snapshot.counters["connection_attempts"], 1)
        self.assertEqual(snapshot.counters["transport_failures"], 1)
        self.assertEqual(snapshot.counters["connections"], 0)
        self.assertEqual(snapshot.metrics.accepted, 0)

    def test_source_provenance_before_factory_finishes_is_not_physical(self):
        from pi.adapters import SimulatorTransport
        entered, release = threading.Event(), threading.Event()
        def factory():
            entered.set()
            if not release.wait(5):
                raise RuntimeError("barrier expired")
            return SimulatorTransport()
        client = self.client(transport_factory=factory)
        failures = []
        def run():
            try:
                client.open()
            except BaseException as exc:
                failures.append(exc)
        opener = threading.Thread(target=run)
        opener.start()
        try:
            self.assertTrue(entered.wait(2))
            snapshot = client.observability()
            self.assertEqual(snapshot.source_kind, "custom")
            self.assertEqual(snapshot.lifecycle, "opening")
        finally:
            release.set()
            opener.join(5)
        self.assertFalse(opener.is_alive())
        self.assertEqual(failures, [])


    def test_identity_valid_frame_is_counted_before_analysis_can_fail(self):
        from pi.engine import Analyzer
        c = self.client()
        entered, release = threading.Event(), threading.Event()
        def blocked(*args):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("barrier expired")
            raise ValueError("controlled analysis failure")
        with patch.object(Analyzer, "process", blocked):
            c.open()
            try:
                self.assertTrue(entered.wait(2))
                self.assertEqual(c.observability().counters["frames_valid"], 1)
            finally:
                release.set()
                c.close()

    def test_fatal_startup_is_visible_after_rollback(self):
        def fail():
            raise RuntimeError("controlled fatal startup")
        c = self.client(transport_factory=fail)
        with self.assertRaises(ConnectionError):
            c.open(timeout=.5)
        s = c.observability()
        self.assertEqual(s.lifecycle, "closed")
        self.assertEqual(s.health, "failed")

    def test_real_factory_secret_does_not_escape_to_events(self):
        entered, release = threading.Event(), threading.Event()
        def fail():
            entered.set()
            if not release.wait(5):
                raise RuntimeError("barrier expired")
            raise OSError("TOKEN=private-sentinel /private/path")
        c = self.client(transport_factory=fail)
        failures = []
        def run():
            try:
                c.open(timeout=.5)
            except ConnectionError as error:
                failures.append(error)
        t = threading.Thread(target=run)
        t.start()
        try:
            self.assertTrue(entered.wait(2))
            subscriber = c.events()
            release.set()
            t.join(3)
            self.assertFalse(t.is_alive())
            self.assertEqual(len(failures), 1)
            events = []
            while True:
                try:
                    events.append(subscriber.get(timeout=0))
                except InvalidStateError:
                    break
            self.assertIn("transport_failure", [e.kind for e in events])
            self.assertNotIn("private-sentinel", repr(events))
            self.assertNotIn("/private/path", repr(events))
        finally:
            release.set()
            t.join(3)
