"""Model Linux post-release close errors without retrying a reused raw fd."""
import errno
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pi.capture_tools import _SnapshotOwner
from pi.exports import _DirectoryOwner, _ExportOwner, write_export
from pi.research_models import ResearchError


class RawDescriptorRetirementTests(unittest.TestCase):
    def make_owner(self, kind, root):
        descriptor = os.open(root / 'owned', os.O_RDONLY)
        if kind == 'directory':
            owner = _DirectoryOwner()
            owner.fds.append(descriptor)
        elif kind.startswith('snapshot_'):
            owner = _SnapshotOwner()
            setattr(owner, kind.removeprefix('snapshot_'), descriptor)
        else:
            owner = _ExportOwner(None, 'unused')
            owner.remove = False
            if kind == 'export_fd':
                owner.fd = descriptor
                info = os.fstat(descriptor)
                owner.identity = (info.st_dev, info.st_ino)
            elif kind == 'export_anchor':
                owner.anchor = descriptor
            else:
                owner.directory = descriptor
        return owner, descriptor

    def test_owner_retry_preserves_unrelated_reused_descriptor(self):
        kinds = ('directory', 'snapshot_raw_fd', 'snapshot_directory', 'export_fd', 'export_anchor', 'export_directory')
        for kind in kinds:
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / 'owned').write_bytes(b'owned')
                unrelated = root / 'unrelated'
                unrelated.write_bytes(b'unrelated')
                owner, descriptor = self.make_owner(kind, root)
                real_close = os.close
                replacement = []

                def close_then_report_error(fd):
                    if fd == descriptor and not replacement:
                        real_close(fd)
                        replacement.append(os.open(unrelated, os.O_RDONLY))
                        self.assertEqual(replacement[0], descriptor)
                        raise OSError(errno.EIO, 'modeled post-release close error')
                    return real_close(fd)

                try:
                    with patch('os.close', close_then_report_error):
                        self.assertFalse(owner.close())
                    self.assertTrue(owner.close())
                    try:
                        content = os.read(replacement[0], 9)
                    except OSError:
                        self.fail('owner retry closed an unrelated reused descriptor')
                    self.assertEqual(content, b'unrelated')
                    self.assertTrue(owner.close())
                finally:
                    owner.close()
                    for fd in replacement:
                        try:
                            real_close(fd)
                        except OSError:
                            pass

    def test_released_descriptor_without_reuse_does_not_remain_pending(self):
        kinds = ('directory', 'snapshot_raw_fd', 'snapshot_directory', 'export_fd', 'export_anchor', 'export_directory')
        for kind in kinds:
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / 'owned').write_bytes(b'owned')
                owner, descriptor = self.make_owner(kind, root)
                real_close = os.close
                released = []

                def close_then_report_error(fd):
                    if fd == descriptor and not released:
                        real_close(fd)
                        released.append(fd)
                        raise OSError(errno.EIO, 'modeled post-release close error')
                    return real_close(fd)

                try:
                    with patch('os.close', close_then_report_error):
                        self.assertFalse(owner.close())
                    self.assertTrue(owner.close(), 'released fd caused a permanent EBADF retry loop')
                    self.assertTrue(owner.close())
                finally:
                    # Retrying a red implementation can only see EBADF here; its
                    # snapshot directory still needs explicit test cleanup.
                    owner.close()
                    if isinstance(owner, _SnapshotOwner):
                        owner.temporary.cleanup()

    def test_predecessor_close_error_does_not_reclose_reused_descriptor(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            unrelated = root / 'unrelated'
            unrelated.write_bytes(b'unrelated')
            target = root / 'output'
            real_close = os.close
            replacement = []

            def close_root_then_report_error(fd):
                if not replacement and os.readlink('/proc/self/fd/' + str(fd)) == '/':
                    real_close(fd)
                    replacement.append(os.open(unrelated, os.O_RDONLY))
                    self.assertEqual(replacement[0], fd)
                    raise OSError(errno.EIO, 'modeled predecessor close error')
                return real_close(fd)

            try:
                with patch('os.close', close_root_then_report_error), self.assertRaises(ResearchError):
                    write_export(target, b'payload')
                self.assertFalse(target.exists())
                try:
                    content = os.read(replacement[0], 9)
                except OSError:
                    self.fail('directory traversal retried a released predecessor fd')
                self.assertEqual(content, b'unrelated')
            finally:
                for fd in replacement:
                    try:
                        real_close(fd)
                    except OSError:
                        pass

    def test_public_export_close_error_preserves_unrelated_descriptor(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            unrelated = root / 'unrelated'
            unrelated.write_bytes(b'unrelated')
            target = root / 'output'
            real_close = os.close
            replacement = []

            def close_output_then_report_error(fd):
                if not replacement and os.readlink('/proc/self/fd/' + str(fd)) == str(target):
                    real_close(fd)
                    replacement.append(os.open(unrelated, os.O_RDONLY))
                    self.assertEqual(replacement[0], fd)
                    raise OSError(errno.EIO, 'modeled output close error')
                return real_close(fd)

            try:
                with patch('os.close', close_output_then_report_error), self.assertRaises(ResearchError) as caught:
                    write_export(target, b'payload')
                self.assertEqual(caught.exception.code, 'export_io_failed')
                self.assertFalse(target.exists())
                try:
                    content = os.read(replacement[0], 9)
                except OSError:
                    self.fail('export failure cleanup retried a released output fd')
                self.assertEqual(content, b'unrelated')
            finally:
                for fd in replacement:
                    try:
                        real_close(fd)
                    except OSError:
                        pass


    def test_predecessor_and_cleanup_close_errors_preserve_both_reused_fds(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            unrelated = root / 'unrelated'
            unrelated.write_bytes(b'unrelated')
            target = root / 'output'
            real_close = os.close
            replacements = []
            caught = None
            def close_then_report_error(fd):
                if os.path.isdir('/proc/self/fd/' + str(fd)):
                    real_close(fd)
                    replacements.append(os.open(unrelated, os.O_RDONLY))
                    self.assertEqual(replacements[-1], fd)
                    raise OSError(errno.EIO, 'modeled predecessor and cleanup close errors')
                real_close(fd)
            try:
                with patch('os.close', close_then_report_error), self.assertRaises(ResearchError) as error:
                    write_export(target, b'payload')
                caught = error.exception
                self.assertEqual(caught.code, 'directory_cleanup_pending')
                self.assertIsNotNone(caught.owner)
                self.assertTrue(caught.owner.close())
                self.assertEqual(len(replacements), 2)
                self.assertFalse(target.exists())
                for fd in replacements:
                    self.assertEqual(os.read(fd, 9), b'unrelated')
            finally:
                if caught is not None and caught.owner is not None:
                    caught.owner.close()
                for fd in replacements:
                    try:
                        real_close(fd)
                    except OSError:
                        pass

    def test_unclosed_unknown_identity_fd_stays_owned_until_fstat_recovers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'owned'
            source.write_bytes(b'owned')
            owner, fd = self.make_owner('export_fd', root)
            owner.identity = None
            try:
                with patch('os.fstat', side_effect=OSError(errno.EIO, 'modeled fstat failure')):
                    self.assertFalse(owner.close())
                self.assertEqual(owner.fd, fd)
                self.assertEqual(os.read(fd, 5), b'owned')
                self.assertTrue(owner.close())
                self.assertIsNone(owner.fd)
                with self.assertRaises(OSError):
                    os.fstat(fd)
                self.assertEqual(source.read_bytes(), b'owned')
            finally:
                owner.close()


if __name__ == '__main__':
    unittest.main()
