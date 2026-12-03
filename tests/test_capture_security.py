import json
from pathlib import Path
import tempfile
import unittest
import uuid
from unittest.mock import patch

from pi.capture_models import CaptureConfig, CaptureFormatError, ReaderLimits
from pi.capture_format import CaptureReader, encode_line, make_header, recover_capture, ZERO_HASH
from pi.recording import TraceRecorder


class CaptureSecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'file'
        self.cid,self.sid=str(uuid.uuid4()),str(uuid.uuid4())
        self.header=make_header(self.cid,self.sid,1,CaptureConfig())
        self.record=dict(kind='lifecycle',seq=1,logical_ns=0,capture_id=self.cid,
                         session_id=self.sid,generation=1,payload={'state':'active'})
        self.footer=dict(kind='footer',capture_id=self.cid,session_id=self.sid,generation=1,
                         offered=1,admitted=1,rejected=0,written=1,failed=0,discarded=0,
                         pending=0,complete=True,cancelled=False)

    def save(self,bodies):
        previous=ZERO_HASH
        data=b''
        for b in bodies:
            line,previous=encode_line(b,previous)
            data+=line
        self.path.write_bytes(data)

    def test_declared_header_record_bound_is_enforced(self):
        self.header['limits']['record_bytes']=256
        self.save([self.header,self.record,self.footer])
        with self.assertRaises(CaptureFormatError):CaptureReader(self.path).verify()

    def test_legacy_reader_requires_optin_and_keeps_real_float_values(self):
        row={'index':1,'movement_pct':1.25,'latency_us':4.5,'symbol':'test'}
        recorder=TraceRecorder(self.path)
        recorder.add(row)
        recorder.close()
        with self.assertRaises(CaptureFormatError):CaptureReader(self.path).verify()
        reader=CaptureReader(self.path,legacy=True)
        result=reader.verify()
        self.assertTrue(result.legacy)
        self.assertFalse(result.integrity_verified)
        self.assertFalse(result.complete)
        self.assertIsNone(result.session_id)
        self.assertEqual(tuple(reader.records())[0].payload['movement_pct'],1.25)

    def test_valid_prefix_recovery_does_not_copy_completion_before_corruption(self):
        self.save([self.header,self.record,self.footer])
        self.path.write_bytes(self.path.read_bytes()+b'corrupt\n')
        output=Path(self.tmp.name)/'recovered'
        report=recover_capture(self.path,output)
        self.assertFalse(report.complete)
        self.assertEqual(report.records,1)
        with self.assertRaises(CaptureFormatError):CaptureReader(output).verify()

    def test_line_and_string_depth_token_limits_reject_before_unbounded_work(self):
        for data in (b' '*65537+b'\n', b'{"n":'+b'9'*100+b'}\n',
                     b'{"n":1e10000}\n', b'{"n":"'+b'x'*4097+b'"}\n'):
            with self.subTest(size=len(data)):
                self.path.write_bytes(data)
                with self.assertRaises(CaptureFormatError):CaptureReader(self.path).verify()

    def test_canonical_hash_is_not_accepted_with_duplicate_json_keys(self):
        self.save([self.header,self.record,self.footer])
        data=self.path.read_bytes().replace(b'"version":1',b'"version":1,"version":1')
        self.path.write_bytes(data)
        with self.assertRaises(CaptureFormatError):CaptureReader(self.path).verify()

    def test_nested_metadata_is_bounded_even_when_json_is_valid(self):
        self.path.write_text(json.dumps({'a':[[[[[[[[[1]]]]]]]]]})+'\n')
        with self.assertRaises(CaptureFormatError):CaptureReader(self.path,limits=ReaderLimits(max_depth=3)).verify()

    def test_legacy_arrays_escaping_and_key_limits(self):
        self.path.write_text(json.dumps({'value':['[',{'text':'a"b\\c'},True,None,-1,1.25]})+'\n')
        rows=tuple(CaptureReader(self.path,legacy=True).records())
        self.assertEqual(rows[0].payload['value'][0],'[')
        self.path.write_text('{"value":'+json.dumps(list(range(129)))+'}\n')
        with self.assertRaises(CaptureFormatError):CaptureReader(self.path,legacy=True).verify()
        self.path.write_text('{}\n')
        with self.assertRaises(CaptureFormatError):CaptureReader(self.path,legacy=True).verify()
        self.path.write_text('{"value":1e999}\n')
        with self.assertRaises(CaptureFormatError):CaptureReader(self.path,legacy=True).verify()

    def test_negative_and_nonmonotonic_sample_values_reject(self):
        sample=dict(index=1,request_id=1,sequence=1,boot_id='boot',symbol='x',movement_micro_pct=1,
                    source='synthetic',source_kind='custom',latency_ns=1,request_started_ns=1,
                    received_ns=2,classified_ns=3,nonce=1)
        for key,value in (('boot_id',1),('source_kind','unknown'),('nonce',1<<32),
                          ('request_started_ns',4),('latency_ns',-1)):
            with self.subTest(key=key):
                payload=sample.copy();payload[key]=value
                record=self.record.copy();record['kind']='sample';record['payload']=payload
                self.save([self.header,record,self.footer])
                with self.assertRaises(CaptureFormatError):CaptureReader(self.path).verify()

    def test_backward_logical_clock_and_explicit_loss_are_rejected(self):
        second=self.record.copy();second['seq']=2;second['logical_ns']=0
        self.record['logical_ns']=1
        self.save([self.header,self.record,second,self.footer])
        with self.assertRaises(CaptureFormatError):CaptureReader(self.path).verify()
        self.record['logical_ns']=0
        self.footer.update(offered=2,rejected=1,complete=False)
        self.save([self.header,self.record,self.footer])
        with self.assertRaises(CaptureFormatError):CaptureReader(self.path).verify()
        report=recover_capture(self.path)
        self.assertEqual(report.records,1)
        self.assertEqual(report.reason,'declared_incomplete')

    def test_recovery_rejects_source_replacement_between_validation_and_export(self):
        self.save([self.header,self.record])
        original=CaptureReader._scan
        path=self.path
        def changed(reader,*args,**kwargs):
            try:
                yield from original(reader,*args,**kwargs)
            finally:
                replacement=path.with_suffix('.replacement')
                replacement.write_bytes(b'not validated\n')
                replacement.replace(path)
        output=Path(self.tmp.name)/'output'
        with patch.object(CaptureReader,'_scan',changed):
            with self.assertRaises(CaptureFormatError):recover_capture(self.path,output)
        self.assertFalse(output.exists())


if __name__=='__main__':unittest.main()
