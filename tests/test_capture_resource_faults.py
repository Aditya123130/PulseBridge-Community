import os
import resource
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

import pi.capture as capture
from pi.capture import CaptureHandle
from pi.capture_models import CaptureConfig, CaptureFormatError
from pi.capture_format import CaptureReader, recover_capture


class CaptureResourceFaultTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'capture'

    def make(self,**kwargs):
        h=CaptureHandle(self.path,session_id=str(uuid.uuid4()),generation=1,config=CaptureConfig(**kwargs))
        self.addCleanup(lambda:h.stop(timeout=2,cancel=True))
        return h

    def test_file_reservation_exhaustion_never_exceeds_file_bound(self):
        h=self.make(max_file_bytes=98304)
        for _ in range(1000):
            if not h._offer(1,'lifecycle',{'state':'active'}):break
        s=h.stop(timeout=2)
        self.assertEqual(s.primary_error,'file_limit')
        self.assertEqual(s.rejected,1)
        self.assertEqual(s.offered,s.admitted+s.rejected)
        self.assertEqual(s.admitted,s.written+s.failed+s.discarded+s.pending)
        self.assertLessEqual(self.path.stat().st_size,98304)

    def test_output_fd_is_closed_when_python_wrapper_allocation_fails(self):
        opened=os.open
        fds=[]
        def opening(*args,**kwargs):
            fd=opened(*args,**kwargs);fds.append(fd);return fd
        # A buffer of 2 GiB where the process may have 1 GiB more: the allocation really fails.
        used=int(Path('/proc/self/statm').read_text().split()[0])*resource.getpagesize()
        limits=resource.getrlimit(resource.RLIMIT_AS)
        self.addCleanup(resource.setrlimit,resource.RLIMIT_AS,limits)
        with patch.object(capture.os,'open',opening),patch.object(capture,'_BUFFER_BYTES',2**31-1):
            resource.setrlimit(resource.RLIMIT_AS,(used+2**30,limits[1]))
            with self.assertRaises(MemoryError):self.make()
        resource.setrlimit(resource.RLIMIT_AS,limits)
        self.assertEqual(len(fds),1)
        with self.assertRaises(OSError):os.fstat(fds[0])

    def test_fifo_input_is_rejected_without_waiting_for_a_writer(self):
        os.mkfifo(self.path)
        with self.assertRaises(CaptureFormatError):CaptureReader(self.path).verify()

    def test_final_input_symlink_is_rejected(self):
        target=Path(self.tmp.name)/'target'
        target.write_text('{}\n')
        self.path.symlink_to(target)
        with self.assertRaises(OSError):CaptureReader(self.path).verify()
        self.assertEqual(target.read_text(),'{}\n')

    def test_recovery_short_write_cannot_report_verified_success(self):
        h=self.make();h.stop(timeout=2)
        data=self.path.read_bytes();self.path.write_bytes(data[:data.rfind(b'\n',0,len(data)-1)+1])
        opened=capture._open_output
        class ShortOutput:
            def __init__(self,p):self.f=opened(p)
            def __enter__(self):return self
            def write(self,data):self.f.write(data[:1]);return 1
            def __exit__(self,*args):self.f.close()
        with patch.object(capture,'_open_output',ShortOutput):
            with self.assertRaises(OSError):recover_capture(self.path,Path(self.tmp.name)/'partial')

    def test_invalid_producer_row_fails_capture_not_caller(self):
        h=self.make()
        self.assertFalse(h._offer_sample({},'custom',1))
        s=h.stop(timeout=2)
        self.assertEqual(s.primary_error,'invalid_record')
        self.assertEqual(s.pending,0)


if __name__=='__main__':unittest.main()
