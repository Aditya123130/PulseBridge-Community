"""Explicit legacy compatibility: validation, bounded framing and negotiation."""
import binascii
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import serial
from pi import legacy
from pi.protocol import PacketError


class LegacyCompatibility(unittest.TestCase):
    def binary(self, **changes):
        fields = dict(magic=b"PB", version=2, kind=2, nonce=1, request=2, boot=3,
                      seq=4, stamp=5, ppm=250, symbol=0, flags=1, reserved=0)
        fields.update(changes)
        body = legacy.RESPONSE.pack(*fields.values())
        return body + struct.pack("<H", binascii.crc_hqx(body, 0xffff))

    def test_binary_valid_and_rejected_fields(self):
        frame = self.binary()
        result = legacy.parse_binary(frame)
        self.assertEqual((result["request_id"], result["movement_pct"]), (2, .025))
        self.assertEqual(len(legacy.binary_request(1, 2)), 14)
        for bad in (frame[:-1], frame[:-1] + bytes([frame[-1] ^ 1]),
                    self.binary(version=3), self.binary(kind=1),
                    self.binary(symbol=6), self.binary(flags=0),
                    self.binary(reserved=1), self.binary(ppm=1000001)):
            with self.subTest(frame=bad.hex()), self.assertRaises(PacketError):
                legacy.parse_binary(bad)

    def test_binary_stream_recovers_and_bounds_tail(self):
        parser = legacy.BinaryFrames()
        self.assertEqual(parser.feed(b"noiseP")[0], [])
        good = self.binary()
        packets, errors = parser.feed(good[:10])
        self.assertFalse(packets)
        packets, errors = parser.feed(good[10:] + good)
        self.assertEqual(len(packets), 2)
        bad = bytearray(good)
        bad[-1] ^= 1
        packets, errors = parser.feed(bytes(bad) + good)
        self.assertEqual(len(packets), 1)
        self.assertGreater(errors["crc_errors"], 0)
        packets, errors = parser.feed(b"x" * 10000 + good)
        self.assertEqual(len(packets), 1)
        self.assertLess(len(parser.buffer), 34)

    def test_ascii_boundaries_and_invalid_values(self):
        symbol = legacy.SYMBOLS[0]
        body = f"D,1,00000001,4294967295,00000003,0,4294967295,{symbol},-1000000"
        parsed = legacy.parse_response(legacy.encode(body))
        self.assertEqual(parsed["request_id"], 0xffffffff)
        self.assertEqual(parsed["movement_pct"], -100.)
        self.assertTrue(legacy.request_packet(1, 2).startswith(b"P,1,"))
        for bad in (b"x" * 160, b"D*xxx", legacy.encode(body).replace(b"-1000000", b"-1000001"),
                    legacy.encode(body.replace("D,1", "D,3")),
                    legacy.encode(body.replace("00000001", "1")),
                    legacy.encode(body.replace("4294967295", "4294967296")),
                    legacy.encode(body.replace(",0,", ",-1,")),
                    legacy.encode(body.replace(symbol, "UNKNOWN")),
                    legacy.encode(body.replace("-1000000", "1000001"))):
            with self.subTest(frame=bad), self.assertRaises(PacketError):
                legacy.parse_response(bad)

    def test_ascii_stream_discards_truncated_oversize_record(self):
        parser = legacy.Lines()
        self.assertEqual(parser.feed(b"x" * 160), ([], 1))
        self.assertEqual(parser.feed(b"truncated\nvalid\n"), ([b"valid"], 0))
        self.assertEqual(parser.feed(b"partial"), ([], 0))
        self.assertEqual(parser.feed(b" record\n"), ([b"partial record"], 0))

    def worker(self):
        return SimpleNamespace(nonce=1, args=SimpleNamespace(baud=460800),
                               stop=Mock(is_set=Mock(return_value=False), wait=Mock(return_value=False)),
                               notice=Mock())

    def test_negotiation_success_ignores_invalid_ack_and_switches_baud(self):
        worker, connection = self.worker(), Mock()
        connection.in_waiting = 200
        connection.read.return_value = b"bad*0000\n" + legacy.encode("A,2,00000001,460800,00000003")
        with patch.object(legacy.select, "select", return_value=([1], [], [])):
            legacy.negotiate(worker, connection)
        self.assertEqual(connection.baudrate, 460800)
        connection.reset_input_buffer.assert_called_once()
        self.assertIsInstance(worker.frames, legacy.BinaryFrames)
        worker.notice.assert_called_once()

    def test_negotiation_closed_device_and_cancellation(self):
        worker, connection = self.worker(), Mock()
        connection.in_waiting = 0
        connection.read.return_value = b""
        with patch.object(legacy.select, "select", return_value=([1], [], [])), self.assertRaises(serial.SerialException):
            legacy.negotiate(worker, connection)
        worker.stop.is_set.return_value = True
        with self.assertRaisesRegex(serial.SerialException, "negotiation failed"):
            legacy.negotiate(worker, connection)
