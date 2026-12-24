import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

from pi.capture import CaptureHandle
import pi.capture as capture
from pi.capture_models import CaptureConfig, CaptureFormatError, ReaderLimits
from pi.capture_format import CaptureReader, encode_line, make_header, recover_capture, ZERO_HASH
from pi.replay import ReplaySession
from pi.replay_source import ReplaySource
from test_capture_lifecycle import BoundaryFile


class CaptureBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'capture'
        self.sid=str(uuid.uuid4())

    def make(self, **kwargs):
        h=CaptureHandle(self.path,session_id=self.sid,generation=1,config=CaptureConfig(**kwargs))
        self.addCleanup(lambda:h.stop(timeout=2,cancel=True))
        return h

    def test_invalid_identity_and_config_allocate_nothing(self):
        for gen in (True,0,-1,1<<64,1.5):
            with self.subTest(gen=gen),self.assertRaises(ValueError):
                CaptureHandle(self.path,session_id=self.sid,generation=gen)
        with self.assertRaises(ValueError):CaptureHandle(self.path,session_id='bad',generation=1)
        with self.assertRaises(TypeError):CaptureHandle(self.path,session_id=self.sid,generation=1,config={})
        self.assertFalse(self.path.exists())

    def test_thread_start_failure_closes_exclusively_created_file(self):
        opened=capture._open_output
        files=[]
        def wrap(p):
            f=opened(p);files.append(f);return f
        with patch.object(capture,'_open_output',wrap),patch.object(threading.Thread,'start',side_effect=RuntimeError('not started')):
            with self.assertRaises(RuntimeError):self.make()
        self.assertTrue(files[0].closed)

    def test_byte_budget_fails_without_false_admission(self):
        h=self.make(max_pending_bytes=1)
        s=h.wait(timeout=2)
        self.assertEqual((s.offered,s.admitted,s.rejected),(1,0,1))
        self.assertEqual(s.primary_error,'byte_limit')
        self.assertEqual(s.pending,0)

    def test_record_budget_rejects_oversize_but_stays_bounded(self):
        h=self.make(max_record_bytes=256)
        s=h.wait(timeout=2)
        self.assertFalse(s.complete)
        self.assertEqual(s.primary_error,'record_limit')
        self.assertLessEqual(self.path.stat().st_size,h.config.max_file_bytes)

    def test_duration_limit_stops_idle_writer(self):
        h=self.make(max_duration_s=.001)
        s=h.wait(timeout=2)
        self.assertEqual(s.primary_error,'duration_limit')
        self.assertEqual(s.pending,0)

    def test_invalid_offer_does_not_serialize_arbitrary_values(self):
        for payload in ({'state':object()},{'state':'x'*4097},{'state':1<<70},{'invalid':None}):
            self.path=Path(self.temp.name)/str(uuid.uuid4())
            h=self.make()
            self.assertFalse(h._offer(1,'lifecycle',payload))
            s=h.stop(timeout=2)
            self.assertEqual(s.primary_error,'invalid_record')

    def test_invalid_timeouts_do_not_cancel_owned_writer(self):
        h=self.make()
        for value in (-1,True,float('nan'),float('inf')):
            with self.subTest(value=value),self.assertRaises(ValueError):h.stop(timeout=value)
        with self.assertRaises(ValueError):h.stop(cancel=1)
        self.assertTrue(h.stop(timeout=2).complete)

    def test_drain_timeout_does_not_erase_later_write_error(self):
        entered,release=threading.Event(),threading.Event()
        opened=capture._open_output
        with patch.object(capture,'_open_output',lambda p:BoundaryFile(opened(p),block='write',fail='write',entered=entered,release=release)):
            h=self.make()
        self.addCleanup(release.set)
        self.assertTrue(entered.wait(2))
        s=h.stop(timeout=.001)
        self.assertEqual(s.shutdown_error,'drain_timeout')
        self.assertTrue(s.writer_alive)
        release.set()
        s=h.wait(timeout=2)
        self.assertEqual(s.primary_error,'write_failed')
        self.assertEqual(s.shutdown_error,'drain_timeout')
        self.assertEqual(s.pending,0)

    def test_reader_rejects_false_types_identity_and_payloads(self):
        cid=str(uuid.uuid4())
        header=make_header(cid,self.sid,1,CaptureConfig())
        row=dict(kind='lifecycle',seq=1,logical_ns=0,capture_id=cid,session_id=self.sid,generation=1,payload={'state':'active'})
        footer=dict(kind='footer',capture_id=cid,session_id=self.sid,generation=1,offered=1,admitted=1,rejected=0,written=1,failed=0,discarded=0,pending=0,complete=True,cancelled=False)
        for index,(where,key,value) in enumerate((
                (0,'version',True),(0,'generation',0),(0,'capture_id','bad'),
                (0,'units',{}),(0,'durable_requested',1),(0,'limits',{}),
                (1,'seq',True),(1,'logical_ns',-1),(1,'kind','unknown'),
                (1,'payload',{}),(1,'generation',True),(1,'session_id',str(uuid.uuid4())),
                (2,'complete',1),(2,'pending',1),(2,'rejected',1),(2,'cancelled',True),
                (2,'offered',0),(2,'admitted',0))):
            with self.subTest(case=index):
                bodies=[header.copy(),row.copy(),footer.copy()];bodies[where][key]=value
                previous=ZERO_HASH;data=b''
                for body in bodies:
                    line,previous=encode_line(body,previous);data+=line
                self.path.write_bytes(data)
                with self.assertRaises(CaptureFormatError):CaptureReader(self.path).verify()

    def test_reader_configuration_and_limits(self):
        with self.assertRaises(ValueError):CaptureReader(self.path,limits={})
        with self.assertRaises(ValueError):CaptureReader(self.path,legacy=1)
        h=self.make();h.stop(timeout=2)
        for limits in (ReaderLimits(max_metadata_bytes=1),ReaderLimits(max_keys=1),ReaderLimits(max_string_bytes=1)):
            with self.subTest(limits=limits),self.assertRaises(CaptureFormatError):CaptureReader(self.path,limits=limits).verify()

    def test_valid_recovery_destination_is_exclusive_and_source_is_unchanged(self):
        h=self.make();h.stop(timeout=2)
        data=self.path.read_bytes()
        self.path.write_bytes(data[:data.rfind(b'\n',0,len(data)-1)+1])
        original=self.path.read_bytes()
        output=Path(self.temp.name)/'recovered'
        result=recover_capture(self.path,output)
        self.assertEqual(output.read_bytes(),original)
        self.assertEqual(self.path.read_bytes(),original)
        self.assertEqual(result.records,1)
        with self.assertRaises(FileExistsError):recover_capture(self.path,output)

    def test_an_unchanged_capture_is_recovered_and_replayed_whatever_its_times(self):
        """A4-F9: Windows gives a path's creation time and an open file's change time as st_ctime."""
        h=self.make();time.sleep(.05);h.stop(timeout=2)
        path_stat=Path.stat
        def creation_time(path,**options):
            info=path_stat(path,**options)
            return SimpleNamespace(**{k:getattr(info,k) for k in dir(info) if k.startswith('st_')}|{'st_ctime_ns':1})
        def both():
            self.assertEqual(recover_capture(self.path).reason,'verified_complete')
            with ReplaySession(ReplaySource(self.path)):pass  # Entering prepares the source.
        both()  # On Windows itself, with its real times.
        with patch('pi.capture_format._WINDOWS',True,create=True),patch.object(Path,'stat',creation_time):both()

    def test_recovery_refuses_a_source_that_changes_while_it_is_read(self):
        scan=CaptureReader._scan
        def appended(path):
            with path.open('ab') as f:f.write(b'x')
        def replaced(path):
            other=path.with_name('other');other.write_bytes(path.read_bytes());os.replace(other,path)
        for windows in {os.name=='nt',True}:
            for change in (appended,replaced):
                with self.subTest(change=change.__name__,windows=windows),patch('pi.capture_format._WINDOWS',windows,create=True):
                    self.path=self.path.with_name(f'{change.__name__}-{windows}')
                    h=self.make();h.stop(timeout=2)
                    def changed(reader,**options):
                        yield from scan(reader,**options)
                        change(self.path)
                    with patch.object(CaptureReader,'_scan',changed),self.assertRaisesRegex(CaptureFormatError,'source changed'):
                        recover_capture(self.path)

    def test_counter_exhaustion_closes_admission_before_overflow(self):
        with patch.object(capture,'_COUNTER_MAX',3,create=True):
            h=self.make()
            self.assertTrue(h._offer(1,'lifecycle',{'state':'active'}))
            self.assertTrue(h._offer(1,'lifecycle',{'state':'active'}))
            self.assertFalse(h._offer(1,'lifecycle',{'state':'active'}))
            s=h.stop(timeout=2)
        self.assertEqual(s.offered,3)
        self.assertEqual(s.offered,s.admitted+s.rejected)
        self.assertEqual(s.admitted,s.written+s.failed+s.discarded+s.pending)
        self.assertEqual(s.primary_error,'counter_limit')


if __name__=='__main__':unittest.main()
