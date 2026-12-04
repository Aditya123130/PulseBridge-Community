"""Exact strict sample schema oracle for reducing redundant producer validation."""
import copy
import json
from pathlib import Path
import random
import unittest
from unittest.mock import patch

import pi.capture as capture
from pi.capture_format import _payload
from pi.capture_models import CaptureFormatError


class SampleValidationEquivalenceTests(unittest.TestCase):
    def payload(self):
        path = Path(__file__).parent/'fixtures/capture-v1-golden.jsonl'
        return json.loads(path.read_bytes().splitlines()[1])['data']['payload']

    def original(self, payload):
        if not capture._bounded_payload(payload):
            return False
        try:
            _payload(dict(kind='sample', payload=payload))
        except CaptureFormatError:
            return False
        return True

    def test_one_pass_validator_is_available_for_the_profiled_producer_path(self):
        validator = getattr(capture, '_sample_payload_valid', None)
        self.assertIsNotNone(validator, 'one-pass strict sample validation is missing')
        payload = self.payload()
        with patch.object(capture, '_bounded_payload', side_effect=AssertionError('redundant generic scan')):
            self.assertTrue(validator(payload))

    def test_sample_boundaries_match_the_original_two_stage_oracle(self):
        validator = getattr(capture, '_sample_payload_valid', None)
        self.assertIsNotNone(validator)
        class Text(str):
            pass
        values = [None, True, False, -2**63-1, -2**63, -1, 0, 1, 2**32-1, 2**32,
                  2**63-1, 2**63, 2**64-1, 2**64, 1.0, float('nan'), '',
                  '漢'*1365, '漢'*1366, '😀'*1024, '😀'*1025, 'x'*4096,
                  'x'*4097, '\ud800', Text('custom'), [], {}, object()]
        base = self.payload()
        for key in base:
            for value in values:
                payload = dict(base, **{key: value})
                with self.subTest(key=key, value=repr(value)[:40]):
                    self.assertEqual(validator(payload), self.original(payload))
        for key in base:
            payload = dict(base);payload.pop(key)
            self.assertFalse(validator(payload))
        self.assertFalse(validator(dict(base, extra=1)))
        bad_key = dict(base);value = bad_key.pop('index');bad_key[1] = value
        self.assertFalse(validator(bad_key))
        alias_key = dict(base);value = alias_key.pop('index');alias_key[Text('index')] = value
        self.assertFalse(validator(alias_key))
        class CustomDict(dict):
            pass
        self.assertFalse(validator(CustomDict(base)))
        for payload in [None, [], {}, tuple(base.items())]:
            self.assertEqual(validator(payload), self.original(payload))

    def test_valid_unicode_timestamps_and_payload_ownership_match(self):
        validator = getattr(capture, '_sample_payload_valid', None)
        self.assertIsNotNone(validator)
        rng = random.Random(84021204)
        for index in range(100):
            payload = self.payload()
            payload.update(index=rng.randrange(2**64), symbol='漢😀', source='a\n\\"',
                           boot_id='x'*4096, source_kind=rng.choice(['physical_usb','software_fixture','custom']),
                           movement_micro_pct=rng.randrange(-2**63, 2**63), latency_ns=rng.randrange(2**64),
                           request_started_ns=index, received_ns=index+1, classified_ns=index+2)
            original = copy.deepcopy(payload)
            self.assertTrue(self.original(payload));self.assertTrue(validator(payload))
            self.assertEqual(payload, original)
