import hashlib
import importlib
import json
from pathlib import Path
import tempfile
import unittest
import uuid


class CaptureFormatTests(unittest.TestCase):
    def setUp(self):
        try:
            self.m = importlib.import_module('pi.capture_format')
        except ImportError as e:
            self.fail(f'Capture format not implemented: {e}')
        from pi.capture_models import CaptureConfig
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'capture.jsonl'
        self.cid, self.sid = str(uuid.uuid4()), str(uuid.uuid4())
        self.header = self.m.make_header(self.cid, self.sid, 1, CaptureConfig())
        self.record = dict(kind='lifecycle',seq=1,logical_ns=0,capture_id=self.cid,
                           session_id=self.sid,generation=1,payload={'state':'active'})
        self.footer = dict(kind='footer',capture_id=self.cid,session_id=self.sid,generation=1,
                           offered=1,admitted=1,rejected=0,written=1,failed=0,discarded=0,
                           pending=0,complete=True,cancelled=False)

    def file(self, *bodies):
        prev = self.m.ZERO_HASH
        data = b''
        for body in bodies:
            line, prev = self.m.encode_line(body, prev)
            data += line
        self.path.write_bytes(data)

    def test_valid_file_yields_immutable_verified_records(self):
        self.file(self.header,self.record,self.footer)
        r=self.m.CaptureReader(self.path)
        self.assertTrue(r.verify().complete)
        rows=tuple(r.records())
        self.assertEqual(rows[0].payload['state'],'active')
        with self.assertRaises(TypeError):
            rows[0].payload['state']='stopping'

    def test_canonical_golden_line(self):
        body={'kind':'x','n':1}
        canonical=b'{"kind":"x","n":1}'
        expected=hashlib.sha256(b'0'*64+b'\n'+canonical).hexdigest()
        line,digest=self.m.encode_line(body,'0'*64)
        self.assertEqual(digest,expected)
        self.assertEqual(line,b'{"data":{"kind":"x","n":1},"sha256":"'+expected.encode()+b'"}\n')

    def test_strict_rejects_incomplete_recovery_retains_only_verified_prefix(self):
        self.file(self.header,self.record)
        with self.assertRaises(self.m.CaptureIncompleteError):
            self.m.CaptureReader(self.path).verify()
        original=self.path.read_bytes()
        self.path.write_bytes(original+b'{"bad":')
        report=self.m.recover_capture(self.path)
        self.assertEqual(report.records,1)
        self.assertEqual(report.validated_bytes,len(original))
        self.assertFalse(report.complete)
        self.assertEqual(self.path.read_bytes(),original+b'{"bad":')

    def test_malformed_and_schema_boundaries(self):
        cases=[b'',b'{}\n',b'\xff\n',b'{"x":1,"x":2}\n',b'{"x":NaN}\n',b'['*30+b']'*30+b'\n']
        for data in cases:
            with self.subTest(data=data):
                self.path.write_bytes(data)
                with self.assertRaises(self.m.CaptureFormatError):
                    self.m.CaptureReader(self.path).verify()

    def test_integrity_identity_order_and_footer_counts_are_checked(self):
        for name in ('hash','generation','sequence','footer'):
            with self.subTest(name=name):
                record=self.record.copy()
                footer=self.footer.copy()
                if name=='generation':record['generation']=2
                if name=='sequence':record['seq']=2
                if name=='footer':footer['written']=2
                self.file(self.header,record,footer)
                if name=='hash':self.path.write_bytes(self.path.read_bytes().replace(b'active',b'stopped'))
                with self.assertRaises(self.m.CaptureFormatError):
                    self.m.CaptureReader(self.path).verify()

    def test_trailing_content_and_unsupported_versions_reject(self):
        self.file(self.header,self.record,self.footer,self.footer)
        with self.assertRaises(self.m.CaptureFormatError):self.m.CaptureReader(self.path).verify()
        self.header['version']=2
        self.file(self.header,self.record,self.footer)
        with self.assertRaises(self.m.CaptureFormatError):self.m.CaptureReader(self.path).verify()

    def test_limits_and_recovery_destination_cannot_overwrite(self):
        from pi.capture_models import ReaderLimits
        self.file(self.header,self.record,self.footer)
        with self.assertRaises(self.m.CaptureFormatError):
            self.m.CaptureReader(self.path,limits=ReaderLimits(max_file_bytes=10)).verify()
        self.file(self.header,self.record)
        with self.assertRaises((OSError,ValueError)):
            self.m.recover_capture(self.path,self.path)


if __name__=='__main__':unittest.main()
