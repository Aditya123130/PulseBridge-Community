"""Failure, containment and ownership regressions for approved capture copies."""
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch
from pi.studio_storage import CaptureCatalog, CaptureSnapshot
from pi.studio_models import StudioError


class StudioStorageBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory();self.addCleanup(self.folder.cleanup)
        self.root=Path(self.folder.name);self.path=self.root/'sample';self.path.write_bytes(b'original')

    def catalog(self):
        catalog=CaptureCatalog(self.root);self.addCleanup(catalog.close)
        return catalog,catalog.items()[0]['id']

    def test_unsupported_secure_platform_fails_closed(self):
        with patch.object(os,'supports_dir_fd',set()):
            with self.assertRaises(StudioError) as error:CaptureCatalog(self.root)
        self.assertEqual((error.exception.code,error.exception.status),('secure_root_unavailable',503))

    def test_hidden_long_control_and_nonregular_entries_are_not_exposed(self):
        for name in ('.hidden','x'*129,'control\nname'):(self.root/name).touch()
        (self.root/'directory').mkdir();os.mkfifo(self.root/'fifo')
        catalog,key=self.catalog()
        self.assertEqual(catalog.items(),[{'id':key,'name':'sample'}])
        with catalog.snapshot(key) as item:self.assertEqual(item.path.read_bytes(),b'original')

    def test_scan_limit_counts_excluded_entries_and_closes_root(self):
        before=len(os.listdir('/proc/self/fd'))
        for i in range(256):(self.root/f'.hidden-{i}').touch()
        with self.assertRaises(StudioError) as error:CaptureCatalog(self.root)
        self.assertEqual(error.exception.code,'catalog_scan_limit')
        self.assertEqual(len(os.listdir('/proc/self/fd')),before)

    def test_regular_source_replaced_by_fifo_rejects_without_blocking(self):
        catalog,key=self.catalog();self.path.unlink();os.mkfifo(self.path)
        with self.assertRaises(StudioError) as error:catalog.snapshot(key)
        self.assertEqual(error.exception.code,'capture_changed')
        self.assertEqual(catalog.pending_cleanup,0)

    def test_short_target_write_is_explicit_failure_and_frees_slot(self):
        catalog,key=self.catalog();original=Path.open;before=len(os.listdir('/proc/self/fd'))
        class ShortWriter:
            def __init__(self,file):self.file=file
            def write(self,data):self.file.write(data[:-1]);return len(data)-1
            def close(self):self.file.close()
        def opening(path,*args,**kwargs):return ShortWriter(original(path,*args,**kwargs))
        with patch.object(Path,'open',opening):
            with self.assertRaises(StudioError) as error:catalog.snapshot(key)
        self.assertEqual(error.exception.code,'capture_copy_failed')
        self.assertEqual((catalog.pending_cleanup,len(os.listdir('/proc/self/fd'))),(0,before))
        with catalog.snapshot(key) as item:self.assertEqual(item.path.read_bytes(),b'original')

    def test_midcopy_source_mutation_rejects_private_copy(self):
        catalog,key=self.catalog();original=os.fdopen
        class MutatingSource:
            def __init__(self,*args,**kwargs):self.file=original(*args,**kwargs);self.once=False
            def fileno(self):return self.file.fileno()
            def read(inner,n):
                block=inner.file.read(n)
                if not inner.once:self.path.write_bytes(b'changed!');inner.once=True
                return block
            def close(self):self.file.close()
        with patch.object(os,'fdopen',MutatingSource):
            with self.assertRaises(StudioError) as error:catalog.snapshot(key)
        self.assertEqual(error.exception.code,'capture_changed')
        self.assertEqual(catalog.pending_cleanup,0)

    def test_interrupt_during_copy_releases_descriptors_and_preserves_interrupt(self):
        catalog,key=self.catalog();before=len(os.listdir('/proc/self/fd'))
        with patch.object(Path,'open',side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):catalog.snapshot(key)
        self.assertEqual((catalog.pending_cleanup,len(os.listdir('/proc/self/fd'))),(0,before))
        with catalog.snapshot(key) as item:self.assertEqual(item.path.read_bytes(),b'original')

    def test_failed_root_close_is_reported_without_retry_and_closes_admission(self):
        catalog,key=self.catalog();original=os.close;calls=[]
        def close(fd):
            calls.append(fd)
            original(fd)
            raise OSError(5,'modeled post-release root close error')
        with patch.object(os,'close',close):
            with self.assertRaises(StudioError) as error:catalog.close()
        self.assertEqual((error.exception.code,catalog.pending_cleanup),('capture_cleanup_pending',0))
        with self.assertRaises(StudioError) as error:catalog.snapshot(key)
        self.assertEqual(error.exception.code,'catalog_closed')
        catalog.sweep();self.assertEqual(catalog.pending_cleanup,0)
        self.assertEqual(len(calls),1)
        with self.assertRaises(OSError):os.fstat(calls[0])

    def test_standalone_snapshot_cleanup_failure_is_structured_and_retryable(self):
        item=CaptureSnapshot();self.addCleanup(item.close);folder=item.path.parent
        with patch.object(tempfile.TemporaryDirectory,'cleanup',side_effect=OSError('private')):
            with self.assertRaises(StudioError) as error:item.close()
        self.assertEqual(error.exception.code,'capture_cleanup_pending')
        self.assertTrue(folder.exists());item.close();self.assertFalse(folder.exists())

    def test_interrupt_during_catalog_scan_closes_root_and_preserves_interrupt(self):
        before=len(os.listdir('/proc/self/fd'))
        with patch.object(os,'scandir',side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):CaptureCatalog(self.root)
        self.assertEqual(len(os.listdir('/proc/self/fd')),before)

    def test_growing_source_hits_streaming_byte_bound_and_releases_slot(self):
        catalog,key=self.catalog();original=os.fdopen
        class GrowingSource:
            def __init__(self,*args,**kwargs):self.file=original(*args,**kwargs);self.once=False
            def fileno(self):return self.file.fileno()
            def read(inner,n):
                if not inner.once:
                    with self.path.open('ab') as append:append.write(b'!')
                    inner.once=True
                return inner.file.read(n)
            def close(self):self.file.close()
        before=len(os.listdir('/proc/self/fd'))
        with patch('pi.studio_storage.MAX_FILE_BYTES',8),patch.object(os,'fdopen',GrowingSource):
            with self.assertRaises(StudioError) as error:catalog.snapshot(key)
        self.assertEqual((error.exception.code,error.exception.status),('capture_limit',413))
        self.assertEqual((catalog.pending_cleanup,len(os.listdir('/proc/self/fd'))),(0,before))
