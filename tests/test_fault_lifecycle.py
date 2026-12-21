from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from pi import (FaultCampaign,FaultSession,ReplaySession,ReplaySource,ReplayConfig,
                ReplayError,ReplayTimeout,Client,ClientConfig)
import pi.faults as faults
import pi.replay as replay
from replay_fixtures import capture


class FaultLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory();self.addCleanup(self.directory.cleanup)
        self.path=capture(Path(self.directory.name)/'source',(1,2,3))

    def session(self,campaign=None,**kwargs):
        s=FaultSession(ReplaySource(self.path),campaign=campaign or FaultCampaign(model='duplicate',seed=0,extra_copies=4),**kwargs)
        self.addCleanup(s.close);return s

    def check(self,t):
        self.assertEqual(t.source_eligible,t.source_unvisited+t.source_unmodified+t.source_omitted+t.source_altered+t.source_duplicated)
        self.assertEqual(t.planned_outputs,t.not_executed+t.admitted)
        self.assertEqual(t.admitted,t.delivered+t.discarded+t.pending)

    def test_step_counts_experimental_outputs_not_source_records(self):
        s=self.session(config=ReplayConfig(max_pending_records=1));s.prepare()
        for index,source in enumerate((1,1,1,1,1,2,2,2,2,2,3,3,3,3,3),1):
            self.assertTrue(s.step(2));event=s.read(2)
            self.assertEqual((event.output_sequence,event.original.seq),(index,source))
            self.check(s.status())
        self.assertFalse(s.step(2));self.assertTrue(s.status().complete)

    def test_cancel_mid_duplicate_retains_source_and_output_populations(self):
        s=self.session(config=ReplayConfig(max_pending_records=1));s.prepare();s.step(2)
        with self.assertRaises(ReplayTimeout):s.step(0)
        before=s.status();self.check(before)
        self.assertEqual((before.source_duplicated,before.source_unvisited,before.admitted),(1,2,1))
        s.cancel();closed=s.close(2);self.check(closed)
        self.assertEqual((closed.delivered,closed.discarded,closed.not_executed),(0,1,14))
        self.assertEqual(closed.duplicates_admitted,0)
        self.assertFalse(closed.complete)

    def test_pause_and_resume_preserve_derived_queue_and_original_file(self):
        original=self.path.read_bytes()
        s=self.session();s.prepare();s.step(2);paused=s.pause()
        self.assertEqual(paused.pending,1)
        self.assertEqual(s.read(2).copy_index,0)
        self.assertEqual(s.status().admitted,1)
        s.resume();rest=[]
        while (e:=s.read(2)) is not None:rest.append(e.output_sequence)
        self.assertEqual(rest,list(range(2,16)))
        self.assertTrue(s.status().complete)
        self.assertEqual(self.path.read_bytes(),original)
        self.assertEqual(s.close(2).state,'closed');self.assertIsNone(s.read(0))
        self.assertEqual(s.status().state,'closed')

    def test_advance_uses_output_horizon_and_omissions_are_explicit(self):
        s=self.session(FaultCampaign(model='omit',seed=1,target_sequences=(1,3)))
        s.prepare();self.assertFalse(s.advance_to(1,2))
        self.assertEqual(s.status().logical_ns,None)
        self.assertEqual(s.status().source_omitted,1)
        self.assertTrue(s.advance_to(2,2));self.assertEqual(s.read(2).original.seq,2)
        self.assertTrue(s.status().exhausted)
        self.assertTrue(s.status().complete)
        self.assertEqual(s.status().source_omitted,2)

    def test_cancel_at_visit_fence_cannot_modify_replacement_owner(self):
        s=self.session()
        entered,release=threading.Event(),threading.Event()
        original=faults.FaultSession._visit_source
        def gate(owner,record,action):
            if owner is s:
                entered.set()
                if not release.wait(2):raise AssertionError('release timeout')
            return original(owner,record,action)
        self.addCleanup(release.set)
        with patch.object(faults.FaultSession,'_visit_source',gate):
            s.prepare();s.start();self.assertTrue(entered.wait(2))
            s.cancel();self.assertNotEqual(s.close(0).state,'closed')
            replacement=self.session();replacement.prepare()
            release.set();s.close(2)
        self.assertEqual(s.status().source_unvisited,3)
        self.assertEqual(s.status().admitted,0)
        replacement.start();count=0
        while replacement.read(2) is not None:count+=1
        self.assertEqual(count,15);self.assertTrue(replacement.status().complete)
        self.assertNotEqual(s.replay_id,replacement.replay_id)

    def test_cancel_preflight_retains_snapshot_until_worker_cleanup(self):
        s=self.session()
        entered,release=threading.Event(),threading.Event()
        original=faults.event_bytes
        def gate(*a):
            entered.set()
            if not release.wait(2):raise AssertionError('release timeout')
            return original(*a)
        self.addCleanup(release.set)
        with patch.object(faults,'event_bytes',gate):
            with self.assertRaises(ReplayTimeout):s.prepare(.01)
            self.assertTrue(entered.wait(2));path=s._prepared.path
            s.cancel();closed=s.close(0)
            self.assertTrue(closed.worker_alive);self.assertTrue(path.exists())
            release.set();s.close(2)
        self.assertFalse(path.exists());self.assertFalse(s.status().complete)
        self.assertIsNone(s.status().source_eligible)

    def test_independent_campaign_and_live_acquisition_remain_active(self):
        first=self.session(FaultCampaign(model='omit',seed=0))
        second=self.session(FaultCampaign(model='alter',seed=0,movement_delta=1))
        first.prepare();second.prepare();first.cancel();first.close(2)
        with Client(ClientConfig(backend='simulator',profile='fast',boot_wait=0)) as live:
            second.start()
            self.assertEqual(second.read(2).payload['movement_micro_pct'],-1249999)
            self.assertIsNotNone(live.read_sample(2))
            while second.read(2) is not None:pass
            self.assertTrue(second.status().complete)
            self.assertIsNotNone(live.read_sample(2))

    def test_ordinary_replay_has_identical_canonical_no_fault_projection(self):
        plain=ReplaySession(ReplaySource(self.path));self.addCleanup(plain.close)
        fault=self.session(FaultCampaign(model='none',seed=0))
        plain.prepare();fault.prepare();plain.start();fault.start()
        for _ in range(3):
            a,b=plain.read(2),fault.read(2)
            self.assertEqual((a.record,a.elapsed_ns),(b.original,b.elapsed_ns))
            self.assertEqual(a.record.payload,b.payload)
        self.assertIsNone(plain.read(2));self.assertIsNone(fault.read(2))

    def test_failed_context_entry_cancels_owned_worker_without_waiting_for_io(self):
        s=self.session()
        entered,release=threading.Event(),threading.Event()
        original=faults.event_bytes;prepare=ReplaySession.prepare
        def blocked(*args):
            entered.set()
            if not release.wait(2):raise AssertionError('release timeout')
            return original(*args)
        def short(owner):return prepare(owner,.01)
        # The deadline passes only once the worker is blocked, however slowly it gets there.
        clock=SimpleNamespace(monotonic=lambda:float(entered.is_set()))
        self.addCleanup(release.set)
        with patch.object(faults,'event_bytes',blocked),patch.object(ReplaySession,'prepare',short):
            with patch.object(replay,'time',clock),self.assertRaises(ReplayTimeout):
                with s:pass
            self.assertTrue(entered.wait(1))
            self.assertTrue(s._cancel.is_set(),'failed __enter__ must not orphan a ready worker')
            self.assertTrue(s.status().worker_alive)
            release.set();closed=s.close(2)
        self.assertEqual(closed.state,'closed')
        self.assertFalse(closed.worker_alive)
        self.assertFalse(s._prepared.path.exists())


if __name__=='__main__':unittest.main()
