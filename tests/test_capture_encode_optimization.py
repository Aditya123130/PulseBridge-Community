"""Candidate tests prepared externally before implementation; cost oracle is RED on original."""
import hashlib
import json
from pathlib import Path
import random
import unittest
from unittest.mock import patch
import pi.capture_format as codec

ROOT=Path(__file__).resolve().parents[1]


def frozen_original_encode_line(body, previous):
    canonical=json.dumps(body,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode('utf-8')
    digest=hashlib.sha256(previous.encode('ascii')+b'\n'+canonical).hexdigest()
    return json.dumps({'data':body,'sha256':digest},sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode('utf-8')+b'\n',digest


class EncodeLineCompatibilityTests(unittest.TestCase):
    def test_literal_unicode_golden_chain_exact_bytes(self):
        raw=(ROOT/'tests/fixtures/capture-v1-golden.jsonl').read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),'4291b3147ba873f55c098a6591b901e984ec5ff71ebeac6a08a98d851ac21ba5')
        previous=codec.ZERO_HASH
        for line in raw.splitlines(keepends=True):
            body=json.loads(line)['data']
            actual,previous=codec.encode_line(body,previous)
            self.assertEqual(actual,line)
        self.assertEqual(previous,'96841f46bb0501331f71647581d877821785e958b79670b2cb01df240fec4d85')

    def test_exact_original_bytes_for_primitive_boundaries(self):
        values=[None,True,False,0,-1,2**64-1,-2**63,0.0,-0.0,1e-300,1e300,
                '', '"\\\n\r\t\b\f\x00', 'Ω⚡α😀', '\ud800', '\udfff', [], {},
                {'z':[None,True,{'Ω':'😀'}],'a':-0.0}, list(range(64))]
        previous='0123456789abcdef'*4
        for value in values:
            with self.subTest(value=repr(value)):
                self.assertEqual(codec.encode_line(value,previous),frozen_original_encode_line(value,previous))
                body={'kind':'sample','payload':value}
                actual=codec.encode_line(body,previous)
                self.assertEqual(actual,frozen_original_encode_line(body,previous))
                self.assertEqual(json.loads(actual[0])['sha256'],actual[1])
                previous=actual[1]

    def test_seeded_nested_payload_chain_matches_original(self):
        rng=random.Random(832)
        def value(depth=0):
            choices=[None,False,rng.randrange(-2**63,2**64),rng.uniform(-1e6,1e6),'Ω\\\"\n'+str(rng.randrange(100))]
            if depth<3:
                choices.extend([[value(depth+1) for _ in range(2)],{'z':value(depth+1),'a':value(depth+1)}])
            return rng.choice(choices)
        previous=codec.ZERO_HASH
        for index in range(128):
            body={'kind':'sample','seq':index,'payload':value()}
            actual=codec.encode_line(body,previous)
            self.assertEqual(actual,frozen_original_encode_line(body,previous))
            previous=actual[1]

    def test_invalid_inputs_preserve_exception_type_and_arguments(self):
        cycle=[];cycle.append(cycle)
        cases=[({'n':float('nan')},codec.ZERO_HASH),({'n':float('inf')},codec.ZERO_HASH),
               ({'n':-float('inf')},codec.ZERO_HASH),({'n':object()},codec.ZERO_HASH),
               ({'n':cycle},codec.ZERO_HASH),({'a':1,2:3},codec.ZERO_HASH),
               ({'n':1},'Ω'*64),({'n':1},None),({'n':object()},'Ω'*64)]
        for body,previous in cases:
            with self.subTest(body=repr(body),previous=repr(previous)):
                try:frozen_original_encode_line(body,previous)
                except Exception as expected:
                    with self.assertRaises(type(expected)) as caught:codec.encode_line(body,previous)
                    self.assertEqual(caught.exception.args,expected.args)
                else:self.fail('invalid-input oracle unexpectedly succeeded')

    def test_body_is_not_mutated(self):
        body={'z':[1,{'Ω':True}],'a':None}
        before=json.dumps(body,ensure_ascii=True)
        codec.encode_line(body,codec.ZERO_HASH)
        self.assertEqual(json.dumps(body,ensure_ascii=True),before)


class EncodeLineCostOracleTests(unittest.TestCase):
    def test_each_immutable_body_is_serialized_once(self):
        body={'kind':'sample','payload':{'symbol':'Ω⚡','movement_micro_pct':-1250000}}
        expected=frozen_original_encode_line(body,codec.ZERO_HASH)
        original=json.dumps
        with patch.object(codec.json,'dumps',wraps=original) as dumps:
            actual=codec.encode_line(body,codec.ZERO_HASH)
        self.assertEqual(actual,expected)
        self.assertEqual(dumps.call_count,1,'Writer should reuse canonical body bytes in envelope, preserving exact format')
        self.assertIs(dumps.call_args.args[0],body)
        self.assertEqual(dumps.call_args.kwargs,dict(sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False))


if __name__=='__main__':unittest.main()
