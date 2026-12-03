"""Actual PTY close errors must not retry released numeric descriptors."""
import errno
import os
import threading
import unittest
from unittest.mock import Mock, patch

from pi.simulator import ProtocolSimulator


class SimulatorRawCloseTests(unittest.TestCase):
    def check_released_descriptor_reuse(self, slot):
        fixture = ProtocolSimulator(threading.Event())
        original = (fixture.master, fixture.slave)
        target = getattr(fixture, slot)
        real_close = os.close
        replacement = []
        calls = []
        failure = OSError(errno.EIO, 'late close failure')
        def close(fd):
            calls.append(fd)
            real_close(fd)
            if fd == target and not replacement:
                new = os.open('/dev/null', os.O_RDONLY)
                if new != target:
                    os.dup2(new, target)
                    real_close(new)
                replacement.append(target)
                raise failure
        try:
            with patch('pi.simulator.os.close', side_effect=close):
                with self.assertRaises(OSError) as caught:
                    fixture.close()
                self.assertIs(caught.exception, failure)
                fixture.close()
                fixture.close()
            self.assertTrue(fixture.closed)
            self.assertTrue(fixture.stop.is_set())
            self.assertEqual((fixture.master, fixture.slave), original)
            self.assertEqual(calls, list(original))
            os.fstat(replacement[0])
            with self.assertRaises(OSError):
                os.fstat(original[1] if slot == 'master' else original[0])
        finally:
            # Explicitly owned replacement plus any pre-fix leaked PTY descriptor.
            for fd in set(original):
                try:
                    real_close(fd)
                except OSError:
                    pass

    def test_master_close_error_preserves_reused_unrelated_descriptor(self):
        self.check_released_descriptor_reuse('master')

    def test_slave_close_error_preserves_reused_unrelated_descriptor(self):
        self.check_released_descriptor_reuse('slave')

    def test_both_close_errors_release_both_and_preserve_first_failure(self):
        fixture = ProtocolSimulator(threading.Event())
        original = (fixture.master, fixture.slave)
        real_close = os.close
        failures = [OSError(errno.EIO, 'master'), OSError(errno.ENOSPC, 'slave')]
        calls = []
        def close(fd):
            calls.append(fd)
            real_close(fd)
            raise failures[original.index(fd)]
        try:
            with patch('pi.simulator.os.close', side_effect=close):
                with self.assertRaises(OSError) as caught:
                    fixture.close()
                self.assertIs(caught.exception, failures[0])
                fixture.close()
            self.assertTrue(fixture.closed)
            self.assertEqual(calls, list(original))
            for fd in original:
                with self.assertRaises(OSError):
                    os.fstat(fd)
        finally:
            for fd in original:
                try:
                    real_close(fd)
                except OSError:
                    pass

    def test_join_timeout_keeps_descriptors_owned_until_worker_stops(self):
        fixture = ProtocolSimulator(threading.Event())
        actual_thread = fixture.thread
        blocked = Mock(ident=1)
        blocked.is_alive.return_value = True
        fixture.thread = blocked
        try:
            with self.assertRaises(TimeoutError):
                fixture.close()
            self.assertFalse(fixture.closed)
            self.assertTrue(fixture.stop.is_set())
            os.fstat(fixture.master)
            os.fstat(fixture.slave)
            blocked.join.assert_called_once_with(1)
            blocked.is_alive.return_value = False
            fixture.close()
            self.assertTrue(fixture.closed)
        finally:
            fixture.thread = actual_thread
            fixture.close()

    def test_started_worker_stops_before_descriptors_close(self):
        fixture = ProtocolSimulator(threading.Event())
        fixture.start()
        try:
            fixture.close()
            self.assertTrue(fixture.closed)
            self.assertFalse(fixture.thread.is_alive())
            for fd in (fixture.master, fixture.slave):
                with self.assertRaises(OSError):
                    os.fstat(fd)
            fixture.close()
        finally:
            fixture.close()
