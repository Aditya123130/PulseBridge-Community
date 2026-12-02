"""Literal golden source and independent logical ordering expectations."""
from pathlib import Path
import tempfile
import threading
import unittest

from pi import ReplayConfig, ReplaySession, ReplaySource, ReplayError

FIXTURE = Path(__file__).parent / 'fixtures/capture-v1-golden.jsonl'


class ReplayContractTests(unittest.TestCase):
    def session(self, **kwargs):
        session = ReplaySession(ReplaySource(FIXTURE), **kwargs)
        self.addCleanup(session.close)
        return session

    def test_complete_golden_replay_has_exact_record_and_integer_clock(self):
        session = self.session()
        ready = session.prepare()
        self.assertEqual(ready.state, 'ready')
        self.assertEqual(ready.eligible, 1)
        self.assertEqual(ready.source.capture_id, '11111111-1111-4111-8111-111111111111')
        self.assertEqual(ready.source.generation, 2)
        self.assertEqual(ready.source.sha256, '4291b3147ba873f55c098a6591b901e984ec5ff71ebeac6a08a98d851ac21ba5')
        session.start()
        event = session.read(2)
        self.assertEqual((event.record.seq, event.record.logical_ns, event.elapsed_ns), (1, 42, 0))
        self.assertEqual(event.record.payload['symbol'], 'Ω⚡')
        self.assertEqual(event.record.payload['movement_micro_pct'], -1250000)
        self.assertIsNone(session.read(2))
        final = session.status()
        self.assertEqual((final.state, final.delivered, final.pending, final.not_executed), ('completed', 1, 0, 0))
        self.assertTrue(final.complete)
        self.assertEqual(final.logical_ns, 42)
        with self.assertRaises(TypeError):
            event.record.payload['symbol'] = 'changed'

    def test_step_advances_one_record_without_starting_continuous_run(self):
        session = self.session()
        session.prepare()
        self.assertTrue(session.step(2))
        value = session.read(2)
        self.assertEqual(value.record.seq, 1)
        self.assertFalse(session.step(2))
        self.assertTrue(session.status().complete)

    def test_corrupt_final_line_never_allows_partial_verified_output(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'bad'
            path.write_bytes(FIXTURE.read_bytes() + b'junk\n')
            session = ReplaySession(ReplaySource(path))
            self.addCleanup(session.close)
            with self.assertRaises(ReplayError):
                session.prepare()
            self.assertEqual(session.status().state, 'failed')
            self.assertEqual(session.status().delivered, 0)

    def test_cancel_before_preparation_is_terminal_and_close_is_idempotent(self):
        session = self.session()
        session.cancel()
        self.assertEqual(session.status().state, 'cancelled')
        with self.assertRaises(ReplayError):
            session.prepare()
        session.close(); session.close()
        self.assertEqual(session.status().state, 'closed')

    def test_invalid_configuration_and_controls_fail_without_advancing(self):
        for kwargs in ({'max_pending_records': 0}, {'max_records': True},
                       {'max_pending_bytes': -1}, {'max_logical_ns': 1 << 64}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                ReplayConfig(**kwargs)
        session = self.session()
        with self.assertRaises(ReplayError):
            session.start()
        session.prepare()
        for bad in (-1, True, float('nan')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                session.read(bad)
        self.assertIsNone(session.status().logical_ns)

    def test_independent_replay_owners_do_not_share_queues_or_identity(self):
        left, right = self.session(), self.session()
        left.prepare(); right.prepare()
        left.cancel()
        right.start()
        self.assertEqual(right.read(2).record.seq, 1)
        self.assertIsNone(right.read(2))
        self.assertNotEqual(left.status().replay_id, right.status().replay_id)
        self.assertTrue(right.status().complete)


if __name__ == '__main__':
    unittest.main()
