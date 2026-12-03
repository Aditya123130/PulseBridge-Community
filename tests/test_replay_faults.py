from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from pi import ReplayConfig, ReplaySession, ReplaySource, ReplayError, ReplayTimeout, ReaderLimits
from pi.capture_models import CaptureCancelledError
import pi.replay as engine
import pi.replay_source as sources
from replay_fixtures import capture


class ReplayFaultTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory(); self.addCleanup(self.folder.cleanup)
        self.path=capture(Path(self.folder.name)/'source',(1,2,3))

    def session(self,**kwargs):
        s=ReplaySession(ReplaySource(self.path),**kwargs); self.addCleanup(s.close); return s

    def test_reader_error_and_unexpected_cancel_are_explicit_failures(self):
        for exception in (OSError('read error'),CaptureCancelledError('unexpected cancel')):
            s=self.session()
            class Broken:
                def __next__(self): raise exception
                def close(self): pass
            with patch.object(sources._PreparedSource,'records',return_value=Broken()):
                s.prepare(); s.start()
                with self.assertRaises(ReplayError): s.read(2)
                status=s.close(2)
                self.assertEqual(status.primary_error,'reader_failed')
                self.assertFalse(status.complete)

    def test_worker_start_failure_has_no_snapshot_and_close_remains_safe(self):
        s=self.session()
        with patch.object(threading.Thread,'start',side_effect=RuntimeError('no threads')):
            with self.assertRaises(RuntimeError): s.prepare()
        self.assertEqual(s.status().primary_error,'worker_start_failed')
        self.assertEqual(s.close(2).state,'closed')

    def test_cleanup_retry_start_failure_keeps_failed_resource_owned(self):
        s=self.session()
        with patch.object(sources._PreparedSource,'close',side_effect=OSError('remove denied')):
            s.prepare(); s.start()
            with self.assertRaises(ReplayError):
                while s.read(2) is not None: pass
            with patch.object(threading.Thread,'start',side_effect=RuntimeError('no threads')):
                status=s.close(2)
                self.assertNotEqual(status.state,'closed')
                self.assertEqual(status.shutdown_error,'cleanup_timeout')
        self.assertEqual(s.close(2).state,'closed')

    def test_byte_backpressure_includes_all_pending_source_line_bytes(self):
        # Fixture lines are >400 bytes each; 700 admits at most one, although
        # the independent record-count budget would admit all three.
        s=self.session(config=ReplayConfig(max_pending_records=10,max_pending_bytes=700))
        s.prepare(); s.start()
        for index in range(1,4): self.assertEqual(s.read(2).record.seq,index)
        self.assertIsNone(s.read(2))
        status=s.status()
        self.assertEqual(status.high_water_records,1)
        self.assertLessEqual(status.high_water_bytes,700)

    def test_source_replacement_during_copy_rejects_before_output(self):
        s=self.session()
        original=sources._identity
        calls=[]
        def changed(info):
            value=original(info); calls.append(True)
            return value if len(calls)<3 else value[:-1]+(value[-1]+1,)
        with patch.object(sources,'_identity',changed):
            with self.assertRaises(ReplayError): s.prepare()
        self.assertEqual(s.status().admitted,0)

    def test_short_snapshot_write_is_not_verified_success(self):
        s=self.session()
        original=Path.open
        class Short:
            def __init__(self,file): self.file=file
            def __enter__(self): return self
            def __exit__(self,*a): self.file.close()
            def write(self,data): return 0
        def open_path(path,*a,**kw):
            result=original(path,*a,**kw)
            return Short(result) if a and a[0]=='xb' else result
        with patch.object(Path,'open',open_path):
            with self.assertRaises(ReplayError): s.prepare()
        self.assertEqual(s.status().state,'failed')

    def test_cancel_during_snapshot_copy_does_not_expose_partial_provenance(self):
        s=self.session()
        original=sources._open_input
        class Cancelling:
            def __init__(self,file): self.file=file
            def __enter__(self): return self
            def __exit__(self,*a): self.file.close()
            def fileno(self): return self.file.fileno()
            def read(self,size):
                result=self.file.read(size); s.cancel(); return result
        with patch.object(sources,'_open_input',lambda p:Cancelling(original(p))):
            with self.assertRaises(ReplayError): s.prepare()
        self.assertIsNone(s.status().source)
        self.assertEqual(s.status().state,'cancelled')

    def test_file_growth_after_stat_exceeds_copy_budget(self):
        limit=self.path.stat().st_size
        s=self.session(config=ReplayConfig(reader_limits=ReaderLimits(max_file_bytes=limit)))
        original=sources._open_input
        class Growing:
            def __init__(self,file): self.file=file; self.extra=True
            def __enter__(self): return self
            def __exit__(self,*a): self.file.close()
            def fileno(self): return self.file.fileno()
            def read(self,size):
                result=self.file.read(size)
                if not result and self.extra:
                    self.extra=False; return b'x'
                return result
        with patch.object(sources,'_open_input',lambda p:Growing(original(p))):
            with self.assertRaises(ReplayError): s.prepare()
        self.assertEqual(s.status().admitted,0)

    def test_zero_wait_invalid_timeouts_and_no_output_are_distinct(self):
        s=self.session(); s.prepare()
        with self.assertRaises(ReplayTimeout): s.read(0)
        for value in (True,-1,float('inf'),float('nan'),'bad'):
            for method in (s.read,s.close,s.step,s.prepare):
                with self.subTest(method=method,value=value),self.assertRaises(ValueError): method(value)
        s.cancel(); self.assertIsNone(s.read(2)); s.close(2)
        self.assertIsNone(s.read(0))

    def test_simultaneous_close_does_not_duplicate_cleanup_or_delivery(self):
        s=self.session(); s.prepare(); s.step(2)
        results=[]
        threads=[threading.Thread(target=lambda:results.append(s.close(2))) for _ in range(4)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(3); self.assertFalse(thread.is_alive())
        self.assertEqual(len(results),4)
        self.assertEqual(s.status().state,'closed')
        self.assertEqual((s.status().admitted,s.status().discarded,s.status().pending),(1,1,0))


if __name__=='__main__': unittest.main()
