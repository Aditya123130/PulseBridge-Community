"""Public cleanup owners retain every resource across composed IO failures."""
import contextlib
import errno
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pi.capture_tools import export_records
from pi.cli import main
from pi.exports import _ExportOwner, write_export
from pi.research_models import ResearchError
from replay_fixtures import capture


class ResearchNestedOwnershipTests(unittest.TestCase):
    def test_returned_owner_cleans_nested_snapshot_and_partial_export(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = capture(root / 'source', (1, 2))
            original = source.read_bytes()
            target = root / 'selected'
            export_owners = []
            real_close = _ExportOwner.close
            real_unlink = os.unlink

            def remember_close(owner, *args, **kwargs):
                if owner not in export_owners:
                    export_owners.append(owner)
                return real_close(owner, *args, **kwargs)

            def deny_output_unlink(name, *args, **kwargs):
                if name == target.name:
                    raise PermissionError('injected output cleanup failure')
                return real_unlink(name, *args, **kwargs)

            try:
                with patch.object(_ExportOwner, 'close', remember_close), \
                        patch('pi.exports.os.write', side_effect=OSError('injected write failure')), \
                        patch('pi.exports.os.unlink', deny_output_unlink), \
                        patch('tempfile.TemporaryDirectory.cleanup', side_effect=PermissionError('injected snapshot cleanup failure')), \
                        self.assertRaises(ResearchError) as caught:
                    export_records(source, target)
                self.assertEqual(source.read_bytes(), original)
                self.assertTrue(target.exists())
                descriptor = export_owners[0].directory
                os.fstat(descriptor)
                self.assertIsNotNone(caught.exception.owner)
                self.assertTrue(caught.exception.owner.close(timeout=.5))
                self.assertFalse(target.exists(), 'returned owner abandoned the partial export')
                with self.assertRaises(OSError):
                    os.fstat(descriptor)
                self.assertEqual(source.read_bytes(), original)
            finally:
                # Keep the red regression from leaking its deliberately hidden owner.
                for owner in export_owners:
                    owner.close()

    def test_directory_traversal_close_error_retires_released_descriptor(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'selected'
            source = Path(directory) / 'source'
            source.write_bytes(b'original')
            real_open, real_close = os.open, os.close
            opened, failed, retries = [], [], []
            def track_open(*args, **kwargs):
                descriptor = real_open(*args, **kwargs)
                opened.append(descriptor)
                return descriptor
            def close(descriptor):
                if failed and descriptor == failed[0]:
                    retries.append(descriptor)
                if not failed and os.readlink('/proc/self/fd/' + str(descriptor)) == '/':
                    failed.append(descriptor)
                    real_close(descriptor)
                    raise OSError(errno.EIO, 'directory close failed after release')
                return real_close(descriptor)
            with patch('pi.exports.os.open', track_open), \
                    patch('pi.exports.os.supports_dir_fd', {track_open}), \
                    patch('pi.exports.os.close', close), \
                    self.assertRaises(ResearchError) as caught:
                write_export(target, b'payload', sources=(source,))
            self.assertEqual(caught.exception.code, 'export_io_failed')
            self.assertIsNone(caught.exception.owner)
            self.assertFalse(target.exists())
            self.assertEqual(source.read_bytes(), b'original')
            self.assertGreaterEqual(len(opened), 2)
            self.assertEqual(len(failed), 1)
            self.assertEqual(retries, [])
            for descriptor in opened:
                with self.assertRaises(OSError):
                    os.fstat(descriptor)

    def test_unavailable_secure_input_platform_returns_exact_unsupported_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = capture(root / 'source', (1,))
            target = root / 'selected'
            original = source.read_bytes()
            output, error = io.StringIO(), io.StringIO()
            with patch('pi.exports.os.supports_dir_fd', set()), \
                    contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                code = main(['capture', 'export', '--input', str(source), '--output', str(target)])
            response = json.loads(output.getvalue())
            self.assertEqual(response, {'schema_version': 1, 'ok': False,
                                       'error': {'code': 'secure_destination_unavailable'}})
            self.assertNotIn(directory, output.getvalue() + error.getvalue())
            self.assertFalse(target.exists())
            self.assertEqual(source.read_bytes(), original)
            self.assertEqual(code, 3)


if __name__ == '__main__':
    unittest.main()
