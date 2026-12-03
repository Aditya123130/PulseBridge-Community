import dataclasses
import importlib
import unittest


class CaptureModelTests(unittest.TestCase):
    def setUp(self):
        try:
            self.m = importlib.import_module('pi.capture_models')
        except ModuleNotFoundError:
            self.fail('Capture models are not implemented')

    def test_defaults_match_reviewed_bounds(self):
        c = self.m.CaptureConfig()
        self.assertEqual((c.max_pending_records, c.max_pending_bytes), (1024, 8*1024*1024))
        self.assertEqual((c.max_record_bytes, c.max_file_bytes), (65536, 256*1024*1024))
        self.assertEqual((c.max_duration_s, c.flush_records, c.flush_interval_s, c.fsync), (3600, 64, .05, False))
        self.assertFalse(hasattr(c, '__dict__'))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            c.max_pending_records = 3

    def test_invalid_config_does_not_allocate(self):
        for key, values in {
            'max_pending_records': (0, -1, True, 65537, 1.5),
            'max_pending_bytes': (0, True, 1<<31),
            'max_record_bytes': (0, 65537, True),
            'max_file_bytes': (0, True, 1<<41),
            'max_duration_s': (0, -1, float('inf'), float('nan'), True),
            'flush_records': (0, 65537, False),
            'flush_interval_s': (0, float('nan'), True),
            'fsync': (0, 1, None),
        }.items():
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    self.m.CaptureConfig(**{key: value})

    def test_reader_limits_validate_all_boundaries(self):
        c = self.m.ReaderLimits()
        self.assertEqual(c.max_file_bytes, 1<<30)
        self.assertEqual(c.max_record_bytes, 65536)
        self.assertEqual(c.max_metadata_bytes, 16384)
        for key in dataclasses.asdict(c):
            for value in (0, True, -1, float('inf')):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    self.m.ReaderLimits(**{key: value})

    def test_errors_extend_sdk_error(self):
        from pi.errors import PulseBridgeError
        for name in ('CaptureError', 'CaptureFormatError', 'CaptureIncompleteError', 'CaptureLimitError'):
            self.assertTrue(issubclass(getattr(self.m, name), PulseBridgeError))

    def test_record_owns_immutable_payload(self):
        source = {'state': 'active'}
        r = self.m.CaptureRecord(1, 3, 'lifecycle', source, 'c', 's', 1)
        source['state'] = 'stopping'
        self.assertEqual(r.payload['state'], 'active')
        with self.assertRaises(TypeError):
            r.payload['state'] = 'cancelled'
        with self.assertRaises(dataclasses.FrozenInstanceError):
            r.seq = 2

    def test_record_freezes_nested_legacy_values(self):
        source = {'nested': [{'x': 1}]}
        r = self.m.CaptureRecord(1, None, 'legacy', source, None, None, None)
        source['nested'][0]['x'] = 3
        self.assertEqual(r.payload['nested'][0]['x'], 1)
        with self.assertRaises(TypeError):
            r.payload['nested'][0]['x'] = 4


if __name__ == '__main__':
    unittest.main()
