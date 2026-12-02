from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

import pi.capture as capture
from pi.capture_models import CaptureConfig
from pi.capture_format import encode_line,ZERO_HASH
from test_capture_lifecycle import BoundaryFile


class CaptureAdmissionWorkTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'capture'

    def test_admission_does_not_encode_json_or_hash_on_acquisition_thread(self):
        opened=capture._open_output
        entered,release=threading.Event(),threading.Event()
        with patch.object(capture,'_open_output',lambda p:BoundaryFile(opened(p),block='write',entered=entered,release=release)):
            h=capture.CaptureHandle(self.path,session_id=str(uuid.uuid4()),generation=1)
        self.addCleanup(lambda:h.stop(timeout=2,cancel=True));self.addCleanup(release.set)
        self.assertTrue(entered.wait(2))
        with patch.object(capture,'encode_line',side_effect=AssertionError('JSON/hash on acquisition path')):
            self.assertTrue(h._offer(1,'lifecycle',{'state':'active'}))
        release.set()
        self.assertTrue(h.stop(timeout=2).complete)

    def test_exact_reservation_matches_unicode_escaping_and_integer_bounds(self):
        size=getattr(capture,'_record_size',None)
        self.assertIsNotNone(size,'bounded JSON-size calculation missing')
        values=['plain','quote" slash\\','\b\f\n\r\t','\x00\x1f\x7f','€漢','😀','']
        for value in values:
            with self.subTest(value=value):
                body=dict(kind='sample',seq=1,logical_ns=(1<<64)-1,
                          capture_id=str(uuid.uuid4()),session_id=str(uuid.uuid4()),generation=1,
                          payload={'symbol':value,'movement_micro_pct':-(1<<63),'nonce':(1<<32)-1})
                self.assertEqual(size(body),len(encode_line(body,ZERO_HASH)[0]))

    def test_invalid_unicode_rejects_capture_without_raising_in_producer(self):
        h=capture.CaptureHandle(self.path,session_id=str(uuid.uuid4()),generation=1,config=CaptureConfig())
        self.addCleanup(lambda:h.stop(timeout=2,cancel=True))
        self.assertFalse(h._offer(1,'lifecycle',{'state':'\ud800'}))
        status=h.stop(timeout=2)
        self.assertEqual(status.primary_error,'invalid_record')
        self.assertEqual(status.offered,status.admitted+status.rejected)

    def test_utf8_byte_limit_precedes_schema_and_queue_admission(self):
        h=capture.CaptureHandle(self.path,session_id=str(uuid.uuid4()),generation=1)
        self.addCleanup(lambda:h.stop(timeout=2,cancel=True))
        self.assertFalse(h._offer(1,'lifecycle',{'state':'漢'*1400}))
        status=h.stop(timeout=2)
        self.assertEqual(status.rejected,1)
        self.assertEqual(status.primary_error,'invalid_record')


if __name__=='__main__':unittest.main()
