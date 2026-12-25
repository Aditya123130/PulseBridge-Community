"""What the serial worker and the capture reader do when a device, a file or a shutdown goes wrong."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from pi import capture_format, protocol, transport  # noqa: E402
from pi.capture_models import CaptureFormatError, CaptureIncompleteError  # noqa: E402
import test_capture_format as formats  # noqa: E402  (as modules: their tests must not run here again)
import test_qualification_transport as workers  # noqa: E402

BOOT = '53494D33'


class TransportFailureTests(unittest.TestCase):
    setUp, frame, link = (getattr(workers.WorkerCases, name) for name in ('setUp', 'frame', 'link'))

    def acknowledgement(self, profile=1):
        return protocol.encode(f'A,3,{self.worker.nonce:08X},A,115200,{BOOT},{profile}')

    def test_no_device_names_what_to_connect(self):
        with patch.object(transport, 'ports', return_value=[]), patch.object(transport.glob, 'glob', return_value=[]), \
                self.assertRaisesRegex(FileNotFoundError, 'DATA cable'):
            transport.choose_port('auto')
        # A link to something that is no USB serial device is not a candidate.
        with patch.object(transport, 'ports', return_value=[]), \
                patch.object(transport.glob, 'glob', return_value=['/dev/serial/by-id/odd']), \
                patch.object(transport.os.path, 'realpath', return_value='/dev/ttyS0'), \
                self.assertRaises(FileNotFoundError):
            transport.choose_port('auto')

    def test_an_acknowledgement_of_another_board_accepts_nothing(self):
        self.args.board_profile = 2
        with self.assertRaisesRegex(transport.serial.SerialException, 'profile mismatch'):
            self.worker.negotiate(self.link([self.acknowledgement(1)]))
        self.assertIsNone(self.worker.expected_boot)
        self.args.board_profile = 1
        self.worker.negotiate(self.link([self.acknowledgement(1)]))
        self.assertEqual(self.worker.expected_boot, BOOT)

    def test_an_acknowledgement_with_impossible_values_is_ignored(self):
        nonce = f'{self.worker.nonce:08X}'
        wrong = [protocol.encode(f'A,3,{nonce},A,115200,{BOOT},{profile}') for profile in ('0', '6', 'x')]
        wrong += [protocol.encode(f'A,3,{nonce},A,115200,{BOOT[:-1]},1'), protocol.encode(f'A,3,{nonce},A,9600,{BOOT},1')]
        for line in wrong:
            with self.subTest(line), self.assertRaises(protocol.PacketError) as caught:
                protocol.parse_ack(line, self.worker.nonce, False, 115200)
            self.assertEqual(caught.exception.kind, 'format_errors')
        self.worker.negotiate(self.link([*wrong, self.acknowledgement()]))
        self.assertEqual(self.worker.expected_boot, BOOT)

    def test_a_stop_during_the_handshake_is_no_handshake_error(self):
        self.worker.negotiate(self.link([b'']))  # The link sets the stop when it has nothing left.
        self.assertEqual(self.state.errors['handshake_errors'], 0)
        self.assertIsNone(self.worker.expected_boot)

    def test_a_movement_out_of_range_never_becomes_a_sample(self):
        for movement in (1_000_001, -1_000_001):
            line = protocol.encode(f'D,3,{self.worker.nonce:08X},1,{BOOT},1,42,0,{movement},1,0')
            with self.assertRaisesRegex(protocol.PacketError, 'out of range') as caught:
                protocol.parse_response(line)
            self.assertEqual(caught.exception.kind, 'format_errors')
        line = protocol.encode(f'D,3,{self.worker.nonce:08X},1,{BOOT},1,42,0,1000000,1,0')
        self.assertEqual(protocol.parse_response(line)['movement_pct'], 100)

    def test_a_history_that_cannot_be_saved_is_reported_and_the_rest_ends(self):
        self.stop.set()
        with patch.object(self.worker.analyzer, 'save', side_effect=OSError('full')):
            self.worker.run()
        self.assertEqual([str(error) for error in self.worker.cleanup_errors], ['full'])
        self.assertIn('History could not be saved', self.state.log_warning)
        self.assertTrue(self.worker.outputs_closed)

    def test_a_failure_of_the_output_thread_stops_the_worker(self):
        with patch.object(self.worker, '_consume_output', side_effect=RuntimeError('broken')), \
                patch.object(self.worker, 'close_outputs', side_effect=OSError('full')):
            self.worker.consume_output()
        self.assertEqual((str(self.worker.failure), [str(e) for e in self.worker.cleanup_errors]), ('broken', ['full']))
        self.assertTrue(self.stop.is_set())
        first = self.worker.failure
        with patch.object(self.worker, '_consume_output', side_effect=RuntimeError('later')):
            self.worker.consume_output()
        self.assertIs(self.worker.failure, first)


class RecoveryBoundaryTests(unittest.TestCase):
    setUp, file = formats.CaptureFormatTests.setUp, formats.CaptureFormatTests.file

    def refused(self, *bodies, message):
        self.file(*bodies)
        with self.assertRaisesRegex(CaptureFormatError, message):
            capture_format.CaptureReader(self.path).verify()

    def test_values_outside_the_schema_are_refused_although_the_hashes_fit(self):
        self.refused({**self.header, 'capture_id': 'no-uuid'}, message='invalid UUID')
        self.refused({**self.header, 'capture_id': self.cid.upper()}, message='invalid UUID')
        self.refused(self.header, {**self.record, 'seq': 1 << 64}, message='invalid bounded JSON')
        self.path.write_bytes(b'{"data":[],"sha256":"' + b'0' * 64 + b'"}\n')
        with self.assertRaisesRegex(CaptureFormatError, 'invalid body'):
            capture_format.CaptureReader(self.path).verify()

    def changed(self, when, message, error=CaptureFormatError):
        """Append to the source at one moment of a recovery, which must then not succeed."""
        self.file(self.header, self.record, self.footer)
        original, moments = capture_format._identity, []

        def identity(status):
            moments.append(1)
            if len(moments) == when:
                with self.path.open('ab') as file:
                    file.write(b'later\n')
                status = os.stat(self.path)
            return original(status)
        with patch.object(capture_format, '_identity', identity), self.assertRaisesRegex(error, message):
            capture_format.recover_capture(self.path, self.path.with_name('recovered'))

    def recovery_moments(self):
        moments, original = [], capture_format._identity
        with patch.object(capture_format, '_identity', lambda status: moments.append(1) or original(status)):
            capture_format.recover_capture(self.path, self.path.with_name('whole'))
        return len(moments)

    def test_a_source_that_changes_never_gives_a_silent_recovery(self):
        self.file(self.header, self.record, self.footer)
        count = self.recovery_moments()
        messages = []
        for when in range(2, count + 1):
            self.path.with_name('recovered').unlink(missing_ok=True)
            with self.subTest(when):
                self.changed(when, 'changed')
                messages.append(when)
        self.assertEqual(len(messages), count - 1)

    def test_a_source_that_shrinks_under_the_copy_is_incomplete(self):
        self.file(self.header, self.record)
        from pi import capture
        original = capture._open_output

        def shrink(destination):
            os.truncate(self.path, 10)
            return original(destination)
        with patch.object(capture, '_open_output', shrink), self.assertRaisesRegex(CaptureIncompleteError, 'changed'):
            capture_format.recover_capture(self.path, self.path.with_name('recovered'))


if __name__ == '__main__':
    unittest.main()
