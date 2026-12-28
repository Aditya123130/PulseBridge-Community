"""The fixed-schema sample size and encoding equal the general JSON path byte for byte (O2)."""
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pi import capture  # noqa: E402
from pi._sample_snapshot import _CapturePayload, _SampleSnapshot  # noqa: E402
from pi.capture_format import ZERO_HASH, _canonical_body, encode_line  # noqa: E402

ALPHABET = ('abcXYZ019 _-./:', '"\\', '\b\f\n\r\t\x00\x01\x1f\x7f', '\u00e9\u00ff\u0100\u20ac\uffff',
            '\U0001f600\U0010ffff')
UUIDS = ('12345678-1234-5678-1234-567812345678', 'ffffffff-ffff-ffff-ffff-ffffffffffff')


def text(rng):
    pools = ALPHABET if rng.random() < .5 else ALPHABET[:1]
    return ''.join(rng.choice(rng.choice(pools)) for _ in range(rng.randrange(0, 40)))


def number(rng, bits):
    return rng.choice((0, 1, (1 << bits) - 1, rng.randrange(1 << bits), rng.randrange(1000)))


def sample_body(rng, kind='sample', capture_id=None, session_id=None):
    started = number(rng, 62)
    received = started + rng.randrange(1 << 20)
    classified = received + rng.randrange(1 << 20)
    values = (number(rng, 64), number(rng, 32), number(rng, 32), text(rng), text(rng), text(rng),
              started, received, classified, number(rng, 32),
              rng.choice(('physical_usb', 'software_fixture', 'custom')),
              rng.randrange(-(1 << 63), 1 << 63), number(rng, 64))
    snapshot = _SampleSnapshot(values[:3] + (None,) * 11, values, capture._capture_values_valid(values))
    return dict(kind=kind, seq=number(rng, 64), logical_ns=number(rng, 64),
                capture_id=capture_id or rng.choice(UUIDS), session_id=session_id or rng.choice(UUIDS),
                generation=number(rng, 32), payload=_CapturePayload(snapshot))


def general_size(body):
    return len(b'{"data":') + capture._object_size(body) + len(b',"sha256":"') + 64 + len(b'"}\n')


class SampleFastPathTests(unittest.TestCase):
    def test_the_limits_of_a_capturable_sample_are_exact(self):
        good = dict(index=0, request=0, sequence=0, boot_id='', symbol='', source='', started=0, received=0,
                    classified=0, nonce=0, kind='custom', movement=0, latency=0)
        u64, u32 = (1 << 64) - 1, (1 << 32) - 1
        times = dict(started=u64, received=u64, classified=u64)
        accepted = [{}, dict(index=u64), dict(latency=u64), times, dict(received=1, classified=1), dict(classified=1),
                    dict(movement=-(1 << 63)), dict(movement=(1 << 63) - 1), dict(kind='physical_usb'),
                    dict(kind='software_fixture')]
        refused = [dict(index=u64 + 1), dict(latency=u64 + 1), dict(classified=u64 + 1), dict(started=-1),
                   dict(started=1), dict(received=1), dict(movement=-(1 << 63) - 1), dict(movement=1 << 63),
                   dict(kind='other'), dict(kind=None)]
        for name in ('request', 'sequence', 'nonce'):
            accepted.append({name: u32})
            refused.append({name: u32 + 1})
        for name in ('boot_id', 'symbol', 'source'):
            accepted += [{name: 'x' * 4096}, {name: '\u00e9' * 2048}]
            refused += [{name: 'x' * 4097}, {name: '\u00e9' * 2049}, {name: '\ud800'}, {name: b'x'}]
        for name in ('index', 'request', 'sequence', 'started', 'received', 'classified', 'nonce', 'movement', 'latency'):
            refused += [{name: False}, {name: 0.0}, {name: None}]
        for name in ('index', 'request', 'sequence', 'nonce', 'latency'):
            refused.append({name: -1})
        for expected, changes in [(True, c) for c in accepted] + [(False, c) for c in refused]:
            with self.subTest(changes=changes):
                self.assertIs(capture._capture_values_valid(tuple({**good, **changes}.values())), expected)

    def test_canonical_bytes_and_size_equal_the_general_path(self):
        rng = random.Random(840204)
        checked = 0
        for _ in range(4000):
            body = sample_body(rng)
            plain = dict(body, payload=body['payload'].to_dict())
            if not body['payload'].snapshot.capture_valid:
                self.assertFalse(capture._sample_shape(body))
                continue
            self.assertTrue(capture._sample_shape(body))
            self.assertEqual(capture._sample_canonical(body), _canonical_body(plain))
            line = encode_line(plain, ZERO_HASH)[0]
            self.assertEqual(capture._record_size(body), len(line))
            self.assertEqual(capture._record_size(body), general_size(body))
            checked += 1
        self.assertGreater(checked, 3000)

    def test_written_lines_equal_the_reference_encoder(self):
        rng = random.Random(85)

        class Sink:
            def __init__(self):
                self.data = bytearray()

            def write(self, data):
                self.data += data
                return len(data)

        handle = object.__new__(capture.CaptureHandle)
        handle.config = capture.CaptureConfig()
        handle._file, handle._previous = Sink(), ZERO_HASH
        expected, previous = b'', ZERO_HASH
        for _ in range(500):
            body = sample_body(rng)
            if not body['payload'].snapshot.capture_valid:
                continue
            handle._line(body)
            line, previous = encode_line(dict(body, payload=body['payload'].to_dict()), previous)
            expected += line
        self.assertEqual(bytes(handle._file.data), expected)
        self.assertEqual(handle._previous, previous)

    def test_a_handle_reserves_exactly_the_bytes_it_writes(self):
        import tempfile
        import uuid
        rng = random.Random(7)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'c'
            handle = capture.CaptureHandle(path, session_id=str(uuid.uuid4()), generation=rng.randrange(1, 1 << 40))
            self.assertIsNotNone(handle._sample_fixed)
            offered = 0
            for _ in range(300):
                body = sample_body(rng)
                snapshot = body['payload'].snapshot
                if snapshot.capture_valid:
                    snapshot = _SampleSnapshot(snapshot.values[:-1] + (handle.generation,),
                                               snapshot.capture_values, True)
                    offered += handle._offer_sample(snapshot, 'custom', handle.generation)
            status = handle.stop(timeout=10)
            self.assertTrue(status.complete)
            lines = path.read_bytes().splitlines(keepends=True)
            self.assertEqual(status.written, offered + 1)  # and the lifecycle record
            # Header first and footer last are outside the data reservation.
            self.assertEqual(sum(map(len, lines[1:-1])), handle._reserved)

    def test_other_shapes_take_the_general_path(self):
        body = sample_body(random.Random(1))
        while not body['payload'].snapshot.capture_valid:
            body = sample_body(random.Random(2))

        class Text(str):
            pass
        variants = (dict(body, extra=1), dict(body, generation=True), dict(body, kind=Text('sample')),
                    dict(body, payload=body['payload'].to_dict()), {k: v for k, v in body.items() if k != 'seq'})
        for variant in variants:
            self.assertFalse(capture._sample_shape(variant))
            if 'payload' in variant and type(variant['payload']) is dict and 'seq' in variant:
                self.assertEqual(capture._record_size(variant), len(encode_line(variant, ZERO_HASH)[0]))


if __name__ == '__main__':
    unittest.main()
