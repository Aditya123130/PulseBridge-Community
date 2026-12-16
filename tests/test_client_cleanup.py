"""A closed client must leave no thread or file descriptor behind."""
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest

from pi import Client, ClientConfig


def settled(baseline, limit=2):
    """Return the kernel's thread count once it is back to baseline, or at the limit.

    Thread.join can return shortly before the kernel removes the thread from
    /proc, so one immediate reading can look like a leak when there is none.
    """
    deadline = time.monotonic() + limit
    while True:
        count = len(os.listdir('/proc/self/task'))
        if count <= baseline or time.monotonic() >= deadline:
            return count
        time.sleep(.001)


@unittest.skipUnless(Path('/proc/self/task').is_dir(), 'needs Linux /proc')
class ClientCleanupTests(unittest.TestCase):
    def cycle(self, directory, number):
        client = Client(ClientConfig(backend='simulator', profile='fast', rate=0, warmup_rate=0, boot_wait=0))
        try:
            client.open()
            capture = client.start_capture(Path(directory) / str(number))
            for _ in range(20):
                client.read_sample(5)
            if number % 2:
                self.assertTrue(capture.stop(timeout=5).complete)
        finally:
            client.close()  # Every second cycle closes with the capture still active.
        self.assertEqual(client.status.state, 'closed')
        self.assertFalse(capture.status().writer_alive)

    def test_repeated_sessions_leave_no_thread_or_descriptor(self):
        with tempfile.TemporaryDirectory() as directory:
            self.cycle(directory, 0)  # First use may create process-wide resources.
            threads = settled(threading.active_count())
            alive, files = set(threading.enumerate()), len(os.listdir('/proc/self/fd'))
            for number in range(1, 9):
                self.cycle(directory, number)
            self.assertEqual(set(threading.enumerate()), alive)
            self.assertEqual(settled(threads), threads)
            self.assertEqual(len(os.listdir('/proc/self/fd')), files)

    def test_check_detects_a_real_leak(self):
        baseline = settled(threading.active_count())
        release = threading.Event()
        leaked = threading.Thread(target=release.wait)
        leaked.start()
        try:
            self.assertGreater(settled(baseline, limit=.1), baseline)
        finally:
            release.set()
            leaked.join(5)
        self.assertEqual(settled(baseline), baseline)


if __name__ == '__main__':
    unittest.main()
