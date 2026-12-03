from pathlib import Path
import tempfile
import unittest
import uuid
import json

from pi.capture_format import make_header
from pi.capture_models import CaptureConfig,CaptureRecord
from pi.version import __version__


class CaptureContractTests(unittest.TestCase):
    def test_header_declares_actual_protocol_version_clock_and_unavailable_metadata(self):
        h=make_header(str(uuid.uuid4()),str(uuid.uuid4()),1,CaptureConfig())
        self.assertEqual(h.get('protocol_version'),3)
        self.assertEqual(h.get('software_version'),__version__)
        self.assertEqual(h.get('clock_domain'),'host_monotonic_admission')
        self.assertEqual(h.get('device_provenance'),'unavailable')
        self.assertIn('configuration_digest',h)
        self.assertIsNone(h['configuration_digest'])

    def test_public_record_rejects_unsupported_mutability_and_cycles(self):
        for value in (object(),set([1]),bytearray(b'x')):
            with self.subTest(value=type(value)),self.assertRaises((TypeError,ValueError)):
                CaptureRecord(1,None,'legacy',{'value':value},None,None,None)
        cycle=[];cycle.append(cycle)
        with self.assertRaises(ValueError):CaptureRecord(1,None,'legacy',{'value':cycle},None,None,None)

    def test_public_record_bounds_nested_values_and_finite_numbers(self):
        for value in (float('nan'),float('inf'),1<<70,'x'*4097,list(range(1025)),
                      {str(i):i for i in range(1025)},{1:'not a string key'}):
            with self.subTest(value=type(value)),self.assertRaises(ValueError):
                CaptureRecord(1,None,'legacy',{'value':value},None,None,None)

    def test_explicit_reader_depth_above_default_remains_supported(self):
        from pi.capture_format import CaptureReader
        from pi.capture_models import ReaderLimits
        value=1
        for _ in range(9):value=[value]
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'legacy'
            path.write_text(json.dumps({'value':value})+'\n')
            record=next(CaptureReader(path,legacy=True,limits=ReaderLimits(max_depth=16)).records())
            nested=record.payload['value']
            for _ in range(9):nested=nested[0]
            self.assertEqual(nested,1)

    def test_explicit_reader_key_limit_above_default_remains_supported(self):
        from pi.capture_format import CaptureReader
        from pi.capture_models import ReaderLimits
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'legacy'
            path.write_text(json.dumps({str(i):i for i in range(129)})+'\n')
            record=next(CaptureReader(path,legacy=True,limits=ReaderLimits(max_keys=256)).records())
            self.assertEqual(len(record.payload),129)

    def test_record_root_payload_requires_mapping(self):
        with self.assertRaises(TypeError):CaptureRecord(1,None,'legacy',['x'],None,None,None)


if __name__=='__main__':unittest.main()
