"""Tampering remains schema-valid: only integrity verification can reject it."""
from pathlib import Path
import tempfile
import unittest
import uuid

from pi.capture_format import CaptureReader, encode_line, make_header, ZERO_HASH
from pi.capture_models import CaptureConfig, CaptureFormatError


class CaptureIntegrityTests(unittest.TestCase):
    def test_valid_semantic_edit_without_recomputed_hash_is_rejected(self):
        cid,sid=str(uuid.uuid4()),str(uuid.uuid4())
        bodies=[make_header(cid,sid,1,CaptureConfig()),
                dict(kind='lifecycle',seq=1,logical_ns=0,capture_id=cid,session_id=sid,
                     generation=1,payload={'state':'active'}),
                dict(kind='footer',capture_id=cid,session_id=sid,generation=1,
                     offered=1,admitted=1,rejected=0,written=1,failed=0,discarded=0,
                     pending=0,complete=True,cancelled=False)]
        data=b'';previous=ZERO_HASH
        for body in bodies:
            line,previous=encode_line(body,previous);data+=line
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'capture'
            path.write_bytes(data)
            self.assertTrue(CaptureReader(path).verify().complete)
            path.write_bytes(data.replace(b'"active"',b'"stopping"'))
            with self.assertRaises(CaptureFormatError):CaptureReader(path).verify()


if __name__=='__main__':unittest.main()
