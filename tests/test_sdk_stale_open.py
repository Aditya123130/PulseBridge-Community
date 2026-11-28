"""Old open completions must not acquire ownership of a new generation."""
import threading
import unittest
from unittest.mock import patch
from pi import Client, ClientConfig, ConnectionError
from pi.transport import SerialWorker


class StaleOpenTests(unittest.TestCase):
    def run_interleaving(self, newer_opening=False, old_failure=False,
                         newer_failure=False, old_timeout=False):
        observed, release = threading.Event(), threading.Event()
        second_observed, second_release = threading.Event(), threading.Event()
        outcomes = []
        workers = []
        original_init = SerialWorker.__init__
        class Barrier:
            def __init__(self, event, reached, proceed):
                self.event, self.reached, self.proceed = event, reached, proceed
                self.once = False
            def set(self): self.event.set()
            def clear(self): self.event.clear()
            def is_set(self): return self.event.is_set()
            def wait(self, timeout):
                value = self.event.wait(timeout)
                if value and not self.once:
                    self.once = True
                    self.reached.set()
                    if not self.proceed.wait(10):
                        raise RuntimeError("test readiness barrier timeout")
                    return not (old_failure or old_timeout) if self is workers[0].ready else value
                return value
        def initialize(worker, *args, **kwargs):
            original_init(worker, *args, **kwargs)
            workers.append(worker)
            if len(workers) == 1:
                worker.ready = Barrier(worker.ready, observed, release)
            elif newer_opening:
                worker.ready = Barrier(worker.ready, second_observed, second_release)
        client = Client(ClientConfig(backend="simulator", boot_wait=0))
        def open_old():
            try: outcomes.append(client.open(timeout=5))
            except BaseException as error: outcomes.append(error)
        newer_outcomes = []
        def open_new():
            try: newer_outcomes.append(client.open())
            except BaseException as error: newer_outcomes.append(error)
        first = threading.Thread(target=open_old)
        second = None
        try:
            with patch.object(SerialWorker, "__init__", initialize):
                first.start()
                self.assertTrue(observed.wait(5))
                client.close()
                if newer_opening:
                    second = threading.Thread(target=open_new)
                    second.start()
                    self.assertTrue(second_observed.wait(5))
                else:
                    client.open()
                if old_failure:
                    workers[0].failure = RuntimeError("old worker failed")
                expected_failure = RuntimeError("new worker failure") if newer_failure else None
                if newer_failure:
                    workers[1].failure = expected_failure
                release.set()
                first.join(3)
                self.assertFalse(first.is_alive())
                self.assertEqual(client.status.generation, 2)
                self.assertEqual(client.status.state, "opening" if newer_opening else "open")
                self.assertTrue(client.status.connected)
                self.assertIs(client.failure, expected_failure)
                self.assertEqual(client.status.cleanup_errors, ())
                if newer_opening:
                    second_release.set()
                    second.join(3)
                    self.assertEqual(newer_outcomes, [client])
                self.assertEqual(client.read_sample(2).generation, 2)
                self.assertEqual(len(outcomes), 1)
                self.assertIsInstance(outcomes[0], ConnectionError)
                if old_timeout:
                    self.assertIsNone(outcomes[0].__cause__)
        finally:
            release.set();second_release.set()
            first.join(3)
            if second is not None:second.join(3)
            client.close()

    def test_old_ready_completion_cannot_close_new_open_generation(self):
        self.run_interleaving()

    def test_old_ready_completion_cannot_transition_new_opening_generation(self):
        self.run_interleaving(newer_opening=True)

    def test_old_timeout_and_failure_cannot_replace_new_generation_state(self):
        self.run_interleaving(old_failure=True)

    def test_stale_failure_cannot_overwrite_newer_failure(self):
        self.run_interleaving(old_failure=True, newer_failure=True)

    def test_old_wait_timeout_result_cannot_cancel_new_generation(self):
        # Deterministically deliver a False timed-wait result after replacement.
        # Cancellation/dead-worker takes precedence over the elapsed-time check
        # once generation 1 has been fully closed; no old failure is injected.
        self.run_interleaving(old_timeout=True)
