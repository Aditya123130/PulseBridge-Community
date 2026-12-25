import contextlib
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from pi import ReplaySession, ReplaySource, ReplayConfig
from replay_fixtures import capture


class ReplayDeterminismTests(unittest.TestCase):
    def test_repeated_runs_and_step_mode_match_literal_logical_projection(self):
        expected = [[1,42,0,'event-1',-1250000], [2,42,0,'event-2',-1250000],
                    [3,1000000000000,999999999958,'event-3',-1250000]]
        reference = hashlib.sha256(json.dumps(expected,separators=(',',':')).encode()).hexdigest()
        identities = set()
        with tempfile.TemporaryDirectory() as folder:
            path = capture(Path(folder)/'source')
            for mode in ('run','step','run','step'):
                with ReplaySession(ReplaySource(path)) as s:
                    identities.add(s.replay_id)
                    output=[]
                    if mode=='run': s.start()
                    for _ in range(3):
                        if mode=='step': self.assertTrue(s.step(2))
                        event=s.read(2)
                        output.append([event.record.seq,event.record.logical_ns,event.elapsed_ns,
                                       event.record.payload['symbol'],event.record.payload['movement_micro_pct']])
                    if mode=='step': self.assertFalse(s.step(2))
                    self.assertIsNone(s.read(2))
                    self.assertEqual(output,expected)
                    actual=hashlib.sha256(json.dumps(output,separators=(',',':')).encode()).hexdigest()
                    self.assertEqual(actual,reference)
                    self.assertEqual((s.status().admitted,s.status().delivered,s.status().discarded),(3,3,0))
        self.assertEqual(len(identities),4)

    def test_long_bounded_replay_preserves_all_unique_output(self):
        with tempfile.TemporaryDirectory() as folder:
            path=capture(Path(folder)/'source',tuple(range(2000)))
            config=ReplayConfig(max_pending_records=2,max_pending_bytes=2048)
            with contextlib.closing(ReplaySession(ReplaySource(path),config=config)) as s:
                s.prepare(60)  # Coverage makes this several times slower, and the test is not about the limit.
                s.start()
                for index in range(1,2001):
                    event=s.read(2)
                    self.assertEqual((event.record.seq,event.record.logical_ns,event.elapsed_ns),(index,index-1,index-1))
                self.assertIsNone(s.read(2))
                status=s.status()
                self.assertEqual((status.delivered,status.not_executed,status.discarded,status.pending),(2000,0,0,0))
                self.assertLessEqual(status.high_water_records,2)
                self.assertLessEqual(status.high_water_bytes,2048)
                self.assertTrue(status.complete)


if __name__=='__main__': unittest.main()
