"""Deterministic bounded property tests against independent wire construction."""
import binascii
from pathlib import Path
import struct
import sys
import unittest

from hypothesis import given, settings, strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pi"))
from protocol import (BinaryFrames, Lines, PacketError, RESPONSE, encode,
                      handshake, parse_ack, parse_binary, parse_response, parse_stats, u32)


class ProtocolProperties(unittest.TestCase):
    @settings(max_examples=100, derandomize=True, deadline=None)
    @given(st.integers(0, 0xffffffff), st.integers(-1000000, 1000000),
           st.integers(0, 5), st.integers(1, 33))
    def test_every_fragment_boundary_roundtrips(self, identity, ppm, symbol, cut):
        body = struct.pack("<2sBBIIIIIiBBH", b"PB", 3, 2, identity,
                           identity, 123, 7, 10, ppm, symbol, 1, 0)
        wire = body + struct.pack("<H", binascii.crc_hqx(body, 0xffff))
        parser = BinaryFrames()
        first, errors = parser.feed(wire[:cut])
        self.assertFalse(first)
        self.assertFalse(errors)
        packets, errors = parser.feed(wire[cut:])
        self.assertFalse(errors)
        self.assertEqual(packets[0]["nonce"], identity)
        self.assertEqual(packets[0]["movement_pct"], ppm / 10000)

    @settings(max_examples=100, derandomize=True, deadline=None)
    @given(st.binary(max_size=8192))
    def test_arbitrary_bytes_keep_parser_bounded(self, noise):
        parser = BinaryFrames()
        packets, errors = parser.feed(noise)
        self.assertLess(len(parser.buffer), 34)
        for packet in packets:
            self.assertEqual(packet["protocol_version"], 3)
        lines = Lines()
        found, overflows = lines.feed(noise)
        self.assertLessEqual(len(lines.buffer), 191)
        self.assertTrue(all(len(line) <= 191 for line in found))

    def test_ascii_invalid_control_fields(self):
        for line in (b"x" * 192, b"not framed", b"A*xxxx", b"A*0000",
                     b"\xff*FF00", b"TEST*12345"):
            with self.subTest(line=line), self.assertRaises(PacketError):
                parse_response(line)
        for value in ("-1", "4294967296", "00000000000", "NaN", ""):
            with self.subTest(value=value), self.assertRaises(ValueError):
                u32(value)
        with self.assertRaises(ValueError):
            handshake(1, True, 115200)
        with self.assertRaises(ValueError):
            handshake(1, False, 115200, -1)
        for body in ("A,3,00000001,A,115200,00000001,9",
                     "A,3,00000001,A,115200,nothex,1",
                     "A,2,00000001,A,115200,00000001,1"):
            with self.subTest(body=body), self.assertRaises(PacketError):
                parse_ack(encode(body), 1, False, 115200)
        for body in ("S,3,00000001,0", "S,3,00000001,0,0,0,0,0,0,-1"):
            with self.assertRaises(PacketError):
                parse_stats(encode(body))

    def test_binary_crc_length_and_partial_magic(self):
        for frame in (b"", b"x" * 34):
            with self.assertRaises(PacketError):
                parse_binary(frame)
        parser = BinaryFrames()
        self.assertFalse(parser.feed(b"noiseP")[0])
        self.assertEqual(parser.buffer, b"P")
        parser.feed(b"x")
        self.assertEqual(parser.buffer, b"")



class ProtocolBoundaryRecovery(unittest.TestCase):
    def test_oversize_call_discards_partial_prefix_and_recovers_next_record(self):
        parser = Lines()
        self.assertEqual(parser.feed(b"partial"), ([], 0))
        records, errors = parser.feed(b"x" * 5000 + b"\nvalid\n")
        self.assertGreaterEqual(errors, 1)
        self.assertEqual(records, [b"valid"])
        self.assertEqual(parser.buffer, b"")

    def test_each_supported_ack_profile_and_crc_error_propagation(self):
        for profile in range(1, 6):
            result = parse_ack(encode(f"A,3,00000001,A,115200,00000002,{profile}"), 1, False, 115200)
            self.assertEqual(result["board_profile"], profile)
            self.assertEqual(result["native_cdc"], profile >= 4)
        for parser, args, body in (
            (parse_ack, (1, False, 115200), "A,3,00000001,A,115200,00000002,1"),
            (parse_stats, (), "S,3,00000001,0,0,0,0,0,0,0"),
            (parse_response, (), "D,3,00000001,1,00000001,1,1,0,25,1,0")):
            frame = encode(body)
            damaged = bytes([frame[0] ^ 1]) + frame[1:]
            with self.subTest(parser=parser.__name__), self.assertRaises(PacketError) as error:
                parser(damaged, *args)
            self.assertEqual(error.exception.kind, "crc_errors")

    def test_non_ascii_valid_crc_is_rejected_as_format_error(self):
        body = b"\xff"
        frame = body + f"*{binascii.crc_hqx(body, 0xffff):04X}\n".encode()
        with self.assertRaises(PacketError) as error:
            parse_response(frame)
        self.assertEqual(error.exception.kind, "format_errors")

if __name__ == "__main__":
    unittest.main()
