"""Studio catalog must not reclose raw descriptor numbers released with EIO."""
import errno
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pi.studio_models import StudioError
from pi.studio_storage import CaptureCatalog


class StudioRawCloseTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / 'capture'
        self.source.write_bytes(b'original')
        self.catalog = CaptureCatalog(self.root)
        self.key = self.catalog.items()[0]['id']
        self.addCleanup(self.catalog.close)
        # Created after cataloguing, so it is not admitted as capture evidence.
        self.unrelated = self.root / 'unrelated'
        self.unrelated.write_bytes(b'unrelated')

    def assert_unrelated_readable(self, descriptor):
        try:
            content = os.read(descriptor, 9)
        except OSError:
            self.fail('Studio cleanup closed an unrelated reused descriptor')
        self.assertEqual(content, b'unrelated')
        self.assertEqual(self.source.read_bytes(), b'original')

    def close_replacement(self, descriptors):
        for descriptor in descriptors:
            try:
                os.close(descriptor)
            except OSError:
                pass

    def test_root_close_failure_sweep_preserves_reused_descriptor(self):
        root_fd = self.catalog._fd
        real_close = os.close
        replacement = []

        def close_then_report_error(descriptor):
            if descriptor == root_fd and not replacement:
                # A sweep during claimed root cleanup must not claim completion.
                with self.assertRaises(StudioError) as busy:
                    self.catalog.sweep()
                self.assertEqual(busy.exception.code, 'capture_cleanup_pending')
                real_close(descriptor)
                replacement.append(os.open(self.unrelated, os.O_RDONLY))
                self.assertEqual(replacement[0], descriptor)
                raise OSError(errno.EIO, 'modeled post-release root close error')
            return real_close(descriptor)

        try:
            with patch('os.close', close_then_report_error), self.assertRaises(StudioError) as caught:
                self.catalog.close()
            self.assertEqual(caught.exception.code, 'capture_cleanup_pending')
            with self.assertRaises(StudioError) as closed:
                self.catalog.snapshot(self.key)
            self.assertEqual(closed.exception.code, 'catalog_closed')
            self.catalog.sweep()
            self.catalog.close()
            self.assertEqual(self.catalog.pending_cleanup, 0)
            self.assert_unrelated_readable(replacement[0])
        finally:
            self.close_replacement(replacement)

    def test_copy_directory_close_failure_retry_preserves_reused_descriptor(self):
        root_fd = self.catalog._fd
        real_close = os.close
        replacement = []

        def close_then_report_error(descriptor):
            if descriptor != root_fd and not replacement and os.readlink('/proc/self/fd/' + str(descriptor)) == str(self.root):
                real_close(descriptor)
                replacement.append(os.open(self.unrelated, os.O_RDONLY))
                self.assertEqual(replacement[0], descriptor)
                raise OSError(errno.EIO, 'modeled post-release copy directory close error')
            return real_close(descriptor)

        try:
            with patch('os.close', close_then_report_error), self.assertRaises(StudioError) as caught:
                self.catalog.snapshot(self.key)
            self.assertEqual(caught.exception.code, 'capture_cleanup_pending')
            self.catalog.sweep()
            self.assertEqual(self.catalog.pending_cleanup, 0)
            self.assert_unrelated_readable(replacement[0])
            with self.catalog.snapshot(self.key) as item:
                self.assertEqual(item.path.read_bytes(), b'original')
        finally:
            self.close_replacement(replacement)

    def test_raw_fd_after_fdopen_failure_retry_preserves_reused_descriptor(self):
        real_close = os.close
        replacement = []

        def close_then_report_error(descriptor):
            if not replacement and os.readlink('/proc/self/fd/' + str(descriptor)) == str(self.source):
                real_close(descriptor)
                replacement.append(os.open(self.unrelated, os.O_RDONLY))
                self.assertEqual(replacement[0], descriptor)
                raise OSError(errno.EIO, 'modeled post-release raw input close error')
            return real_close(descriptor)

        try:
            with patch('os.fdopen', side_effect=OSError(errno.EIO, 'modeled fdopen error')), \
                    patch('os.close', close_then_report_error), self.assertRaises(StudioError) as caught:
                self.catalog.snapshot(self.key)
            self.assertEqual(caught.exception.code, 'capture_cleanup_pending')
            self.catalog.sweep()
            self.assertEqual(self.catalog.pending_cleanup, 0)
            self.assert_unrelated_readable(replacement[0])
            with self.catalog.snapshot(self.key) as item:
                self.assertEqual(item.path.read_bytes(), b'original')
        finally:
            self.close_replacement(replacement)


if __name__ == '__main__':
    unittest.main()
