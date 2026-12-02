from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from pi import FaultCampaign,FaultSession,ReplaySource,ReplayError
import pi.faults as faults
import pi.replay_source as sources
from replay_fixtures import capture


class FaultFailureTests(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory();self.addCleanup(self.directory.cleanup)
        self.path=capture(Path(self.directory.name)/'source',(1,2,3))

    def session(self):
        s=FaultSession(ReplaySource(self.path),campaign=FaultCampaign(model='duplicate',seed=0))
        self.addCleanup(s.close);return s

    def test_snapshot_cleanup_failure_remains_owned_for_later_retry(self):
        s=self.session();entered=threading.Event()
        def fail(prepared):entered.set();raise OSError('remove failed')
        with patch.object(sources._PreparedSource,'close',fail):
            s.prepare();path=s._prepared.path;s.start()
            self.assertTrue(entered.wait(2))
            with self.assertRaises(ReplayError):s.read(2)
            status=s.close(.01)
            self.assertNotEqual(status.state,'closed');self.assertTrue(path.exists())
            self.assertFalse(status.complete)
        self.assertEqual(s.close(2).state,'closed');self.assertFalse(path.exists())

    def test_reader_cleanup_failure_attempts_snapshot_removal_and_retains_retry(self):
        s=self.session();original=sources._PreparedSource.records;readers=[]
        class FailingClose:
            def __init__(self,iterator):self.iterator=iterator;self.fail=True
            def __iter__(self):return self
            def __next__(self):return next(self.iterator)
            def close(self):
                if self.fail:raise OSError('reader close failed')
                self.iterator.close()
        def wrapped(prepared,event):
            result=FailingClose(original(prepared,event));readers.append(result);return result
        with patch.object(sources._PreparedSource,'records',wrapped):
            with self.assertRaises(ReplayError):s.prepare()
            path=s._prepared.path
            result=s.close(.01)
            self.assertNotEqual(result.state,'closed')
            self.assertFalse(path.exists(),'snapshot cleanup must be attempted independently')
        for reader in readers:reader.fail=False
        self.assertEqual(s.close(2).state,'closed')

    def test_execution_reader_error_discards_queued_outputs(self):
        s=self.session();original=faults.transform;failed=threading.Event()
        def fail(records,campaign,event,visit=None,collect=None):
            if visit is not None:
                iterator=original(records,campaign,event,visit,collect)
                try:
                    yield next(iterator)
                    failed.set()
                    raise OSError('execution read failed')
                finally:iterator.close()
            yield from original(records,campaign,event,visit,collect)
        with patch.object(faults,'transform',fail):
            s.prepare();s.start()
            self.assertTrue(failed.wait(2))
            with s._condition:
                self.assertTrue(s._condition.wait_for(lambda:s._primary=='reader_failed',2))
            with self.assertRaises(ReplayError):s.read(2)
            status=s.close(2)
        self.assertEqual(status.primary_error,'reader_failed')
        self.assertFalse(status.complete)
        self.assertEqual(status.admitted,status.delivered+status.discarded+status.pending)
        self.assertEqual((status.admitted,status.discarded,status.pending),(1,1,0))

    def test_fault_owner_rejects_corrupt_integrity_before_derived_output(self):
        raw=self.path.read_bytes();lines=raw.splitlines(keepends=True)
        offset=lines[1].index(b'"sha256":"')+len(b'"sha256":"')
        byte=b'0' if lines[1][offset:offset+1]!=b'0' else b'1'
        lines[1]=lines[1][:offset]+byte+lines[1][offset+1:]
        corrupted=b''.join(lines);self.path.write_bytes(corrupted)
        s=self.session()
        with self.assertRaises(ReplayError):s.prepare()
        self.assertIsNone(s.status().eligible)
        self.assertEqual((s.status().admitted,s.status().delivered),(0,0))
        self.assertFalse(s.status().complete)
        path=s._prepared.path;s.close(2)
        self.assertFalse(path.exists());self.assertEqual(self.path.read_bytes(),corrupted)

    def test_invalid_source_campaign_and_composition_types_reject(self):
        for campaign in (None,{},[],['omit','duplicate']):
            with self.subTest(campaign=campaign),self.assertRaises(TypeError):
                FaultSession(ReplaySource(self.path),campaign=campaign)
        with self.assertRaises(TypeError):FaultSession(self.path,campaign=FaultCampaign())
        values=({'model':'none','extra_copies':2},{'target_sequences':{}},
                {'first_sequence':0},{'max_source_records':1000001},{'max_affected':1000001},
                {'movement_delta':1<<63},{'campaign_id':None},{'seed':1<<64},
                {'probability_ppm':True},{'version':True})
        for value in values:
            with self.subTest(value=value),self.assertRaises(ValueError):FaultCampaign(**value)

    def test_alteration_skips_lifecycle_records_but_records_source_disposition(self):
        import json
        from pi.capture_format import ZERO_HASH,encode_line
        bodies=[json.loads(line)['data'] for line in self.path.read_bytes().splitlines()]
        bodies[1].update(kind='lifecycle',payload={'state':'cancelled'})
        previous=ZERO_HASH
        with self.path.open('wb') as output:
            for body in bodies:
                line,previous=encode_line(body,previous);output.write(line)
        s=FaultSession(ReplaySource(self.path),campaign=FaultCampaign(model='alter',seed=0,movement_delta=1));self.addCleanup(s.close)
        s.prepare();s.start();events=[]
        while (e:=s.read(2)) is not None:events.append(e)
        self.assertEqual(events[0].payload['state'],'cancelled')
        self.assertEqual((s.status().source_unmodified,s.status().source_altered),(1,2))
        self.assertTrue(s.status().complete)

    def test_failed_extra_construction_is_not_counted_as_admitted_duplicate(self):
        original=faults.FaultEvent
        def fail_extra(*args,**kwargs):
            if args[10]>0:raise MemoryError('controlled extra allocation failure')
            return original(*args,**kwargs)
        s=self.session()
        with patch.object(faults,'FaultEvent',fail_extra):
            s.prepare();s.start()
            with s._condition:
                self.assertTrue(s._condition.wait_for(lambda:s._primary=='reader_failed',2))
            status=s.close(2)
        self.assertEqual((status.admitted,status.discarded,status.duplicates_admitted),(1,1,0))
        self.assertFalse(status.complete)

    def test_failed_queue_append_does_not_count_generated_duplicate(self):
        from collections import deque
        class FailingQueue(deque):
            def append(self,value):
                if value[0].copy_index>0:raise MemoryError('controlled queue allocation failure')
                return super().append(value)
        s=self.session();s.prepare()
        with s._condition:s._queue=FailingQueue()
        s.start()
        with s._condition:
            self.assertTrue(s._condition.wait_for(lambda:s._primary=='reader_failed',2))
        status=s.close(2)
        self.assertEqual((status.admitted,status.discarded,status.duplicates_admitted),(1,1,0))
        self.assertFalse(status.complete)


if __name__=='__main__':unittest.main()
