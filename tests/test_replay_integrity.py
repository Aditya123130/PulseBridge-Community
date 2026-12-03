"""Public replay must qualify the entire source, including its hash evidence."""
from pathlib import Path
import tempfile
import unittest
from pi import ReplayError, ReplaySession, ReplaySource

FIXTURE = Path(__file__).parent / 'fixtures/capture-v1-golden.jsonl'


class ReplayIntegrityTests(unittest.TestCase):
    def test_valid_capture_runs_but_one_corrupt_digest_never_exposes_output(self):
        original = FIXTURE.read_bytes()
        with ReplaySession(ReplaySource(FIXTURE)) as valid:
            snapshot = valid._prepared.path
            valid.start()
            self.assertEqual((valid.read(2).record.seq, valid.status().source.generation), (1, 2))
            self.assertIsNone(valid.read(2))
            self.assertTrue(valid.status().complete)
        self.assertFalse(snapshot.exists())
        self.assertFalse(valid.status().worker_alive)

        lines = original.splitlines(keepends=True)
        offset = lines[1].index(b'"sha256":"') + len(b'"sha256":"')
        replacement = b'0' if lines[1][offset:offset + 1] != b'0' else b'1'
        lines[1] = lines[1][:offset] + replacement + lines[1][offset + 1:]
        corrupted = b''.join(lines)
        self.assertEqual(len(corrupted), len(original))
        self.assertEqual(sum(a != b for a, b in zip(original, corrupted)), 1)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'corrupt.jsonl'
            path.write_bytes(corrupted)
            replay = ReplaySession(ReplaySource(path))
            self.addCleanup(replay.close)
            with self.assertRaises(ReplayError):
                replay.prepare(2)
            failed = replay.status()
            self.assertEqual(failed.state, 'failed')
            self.assertIsNone(failed.eligible)
            self.assertEqual((failed.admitted, failed.delivered, failed.pending), (0, 0, 0))
            self.assertFalse(failed.complete)
            with self.assertRaises(ReplayError):
                replay.read(0)
            closed = replay.close(2)
            self.assertEqual(closed.state, 'closed')
            self.assertFalse(closed.worker_alive)
            self.assertFalse(replay._prepared.path.exists())
            self.assertEqual(path.read_bytes(), corrupted)


if __name__ == '__main__':
    unittest.main()
