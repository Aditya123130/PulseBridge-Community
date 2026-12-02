"""Actual export descriptors with deterministic injected cleanup failures."""
import errno
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from pi.exports import write_export
from pi.research_models import ResearchError


class ExportCleanupEdges(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.target = self.root / 'output'

    def test_directory_close_error_retires_descriptor_without_retry(self):
        real_close = os.close
        failed = []
        calls_after_failure = []
        def close(fd):
            if failed and fd == failed[0]:
                calls_after_failure.append(fd)
            if not failed and self.target.exists() and os.path.isdir('/proc/self/fd/' + str(fd)):
                failed.append(fd)
                real_close(fd)
                raise OSError(errno.EIO, 'directory close failed after release')
            return real_close(fd)
        with patch('pi.exports.os.close', side_effect=close):
            with self.assertRaises(ResearchError) as caught:
                write_export(self.target, b'complete bytes')
            self.assertEqual(caught.exception.code, 'export_cleanup_pending')
            owner = caught.exception.owner
            self.assertIsNotNone(owner)
            self.assertIsNone(owner.directory)
            self.assertIsNone(owner.fd)
            self.assertTrue(owner.close())
            self.assertTrue(owner.close())
        self.assertEqual(len(failed), 1)
        self.assertEqual(calls_after_failure, [])
        with self.assertRaises(OSError):
            os.fstat(failed[0])
        self.assertEqual(self.target.read_bytes(), b'complete bytes')

    def test_file_close_error_retires_descriptor_and_removes_output(self):
        real_close = os.close
        failed = []
        retries = []
        source = self.root / 'source'
        source.write_bytes(b'original')
        def close(fd):
            if failed and fd == failed[0]:
                retries.append(fd)
            if not failed and self.target.exists() and not os.path.isdir('/proc/self/fd/' + str(fd)):
                failed.append(fd)
                real_close(fd)
                raise OSError(errno.EIO, 'file close failed after release')
            return real_close(fd)
        with patch('pi.exports.os.close', side_effect=close):
            with self.assertRaises(ResearchError) as caught:
                write_export(self.target, b'partial', sources=(source,))
        self.assertEqual(caught.exception.code, 'export_io_failed')
        self.assertIsNone(caught.exception.owner)
        self.assertEqual(len(failed), 1)
        self.assertEqual(retries, [])
        with self.assertRaises(OSError):
            os.fstat(failed[0])
        self.assertFalse(self.target.exists())
        self.assertEqual(source.read_bytes(), b'original')

    def test_disk_full_errno_and_keyboard_interrupt_cleanup_partial_output(self):
        for failure in (OSError(errno.ENOSPC, 'disk full'), KeyboardInterrupt()):
            with self.subTest(error=type(failure).__name__):
                with patch('pi.exports.os.write', side_effect=failure):
                    with self.assertRaises(ResearchError if isinstance(failure, OSError) else KeyboardInterrupt) as caught:
                        write_export(self.target, b'payload')
                if isinstance(failure, OSError):
                    self.assertEqual(caught.exception.code, 'export_io_failed')
                self.assertFalse(self.target.exists())

    def test_cancellation_after_file_close_removes_uncommitted_output(self):
        real_close = os.close
        event = threading.Event()
        def close(fd):
            is_output = self.target.exists() and not os.path.isdir('/proc/self/fd/' + str(fd))
            real_close(fd)
            if is_output:
                event.set()
        with patch('pi.exports.os.close', side_effect=close):
            with self.assertRaises(ResearchError) as caught:
                write_export(self.target, b'payload', cancel_event=event)
        self.assertEqual(caught.exception.code, 'cancelled')
        self.assertFalse(self.target.exists())

    def test_destination_permission_failure_has_no_partial_or_source_changes(self):
        source = self.root / 'source'
        source.write_bytes(b'original')
        real_open = os.open
        def denied(path, flags, *args, **kwargs):
            if flags & os.O_CREAT:
                raise PermissionError(errno.EACCES, 'destination denied')
            return real_open(path, flags, *args, **kwargs)
        with patch('pi.exports.os.open', side_effect=denied) as mocked_open:
            with patch('pi.exports.os.supports_dir_fd', {mocked_open}):
                with self.assertRaises(ResearchError) as caught:
                    write_export(self.target, b'payload', sources=(source,))
        self.assertEqual(caught.exception.code, 'export_io_failed')
        self.assertFalse(self.target.exists())
        self.assertEqual(source.read_bytes(), b'original')

    def test_unsupported_secure_open_rejects_without_creating_destination(self):
        with patch('pi.exports.os.supports_dir_fd', set()):
            with self.assertRaises(ResearchError) as caught:
                write_export(self.target, b'payload')
        self.assertEqual(caught.exception.code, 'secure_destination_unavailable')
        self.assertFalse(self.target.exists())
