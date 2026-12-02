"""Final write/close and snapshot failure boundaries preserve evidence owners."""
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
from pi.capture_tools import inspect_capture,export_records
from pi.exports import write_export
from pi.research_models import ResearchError
from replay_fixtures import capture


class FinalIOBoundaries(unittest.TestCase):
    def test_invalid_destination_and_nonregular_created_output_clean_up(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            for name in ('', '..'):
                with self.subTest(name=name),self.assertRaises(ResearchError):write_export(name,b'data')
            real=os.fstat;calls=[]
            def invalid_once(fd):
                info=real(fd);calls.append(fd)
                return os.stat_result((stat.S_IFIFO|0o600,)+tuple(info)[1:]) if len(calls)==1 else info
            with patch('pi.exports.os.fstat',invalid_once),self.assertRaises(ResearchError):write_export(root/'out',b'data')
            self.assertFalse((root/'out').exists())

    def test_replacement_after_descriptor_close_rejects_without_deleting_it(self):
        with tempfile.TemporaryDirectory() as d:
            target=Path(d)/'output';real=os.close;changed=[]
            def close(fd):
                try:linked=os.readlink('/proc/self/fd/'+str(fd))==str(target)
                except OSError:linked=False
                real(fd)
                if linked and not changed:
                    changed.append(True);target.unlink();target.write_bytes(b'replacement')
            with patch('pi.exports.os.close',close),self.assertRaises(ResearchError):write_export(target,b'original')
            self.assertEqual(target.read_bytes(),b'replacement')

    def test_reused_inode_after_close_cannot_accept_or_remove_replacement(self):
        # Model legal inode reuse only after the last reference is closed.
        # WSL and hosted Linux use different inode-allocation behavior.
        for replacement in (b'changed!', b'longer replacement'):
            with self.subTest(replacement=replacement), tempfile.TemporaryDirectory() as d:
                target = Path(d) / 'output'
                real_close, real_stat, real_fstat = os.close, os.stat, os.fstat
                changed, previous, pinned = [], [], []

                def close(fd):
                    try:
                        linked = os.readlink('/proc/self/fd/' + str(fd)) == str(target)
                        info = real_fstat(fd)
                    except OSError:
                        linked = False
                    real_close(fd)
                    if linked and not changed:
                        previous.append((info.st_dev, info.st_ino))
                        changed.append(True)
                        target.unlink()
                        target.write_bytes(replacement)
                        references = []
                        for entry in Path('/proc/self/fd').iterdir():
                            try:
                                value = real_fstat(int(entry.name))
                                references.append((value.st_dev, value.st_ino))
                            except OSError:
                                pass
                        pinned.append(previous[0] in references)

                def reused_stat(path, *args, **kwargs):
                    info = real_stat(path, *args, **kwargs)
                    if changed and not pinned[0] and str(path) == 'output':
                        values = list(info)
                        values[1], values[2] = previous[0][1], previous[0][0]
                        return os.stat_result(values)
                    return info

                with patch('pi.exports.os.close', close), patch('pi.exports.os.stat', reused_stat):
                    with self.assertRaises(ResearchError):
                        write_export(target, b'original')
                self.assertEqual(target.read_bytes(), replacement)
                self.assertTrue(pinned[0], 'identity must remain live across close validation')

    def test_identity_anchor_allocation_failure_cleans_owned_output(self):
        before = len(list(Path('/proc/self/fd').iterdir()))
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / 'output'
            with patch('pi.exports.os.dup', side_effect=OSError('descriptor limit')):
                with self.assertRaises(ResearchError):
                    write_export(target, b'original')
            self.assertFalse(target.exists())
        self.assertEqual(len(list(Path('/proc/self/fd').iterdir())), before)

    def test_identity_anchor_close_error_retires_descriptor_once(self):
        real_dup, real_close = os.dup, os.close
        anchors, closed = [], []

        def duplicate(fd):
            value = real_dup(fd)
            anchors.append(value)
            return value

        def close(fd):
            real_close(fd)
            if fd in anchors:
                closed.append(fd)
                raise OSError('close reported after release')

        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / 'output'
            with patch('pi.exports.os.dup', duplicate), patch('pi.exports.os.close', close):
                with self.assertRaises(ResearchError):
                    write_export(target, b'original')
            self.assertEqual(target.read_bytes(), b'original')
            self.assertEqual(closed, anchors)
            for fd in anchors:
                with self.assertRaises(OSError):
                    os.fstat(fd)

    def test_cleanup_unlink_retry_retains_identity_and_preserves_replacement(self):
        from threading import Event
        for replace in (False, True):
            with self.subTest(replace=replace), tempfile.TemporaryDirectory() as d:
                target = Path(d) / 'output'
                event = Event()
                real_close, real_dup = os.close, os.dup
                anchors = []

                def duplicate(fd):
                    value = real_dup(fd)
                    anchors.append(value)
                    return value

                def close(fd):
                    try:
                        linked = os.readlink('/proc/self/fd/' + str(fd)) == str(target)
                    except OSError:
                        linked = False
                    real_close(fd)
                    if linked and fd not in anchors:
                        event.set()

                with patch('pi.exports.os.dup', duplicate), patch('pi.exports.os.close', close), \
                        patch('pi.exports.os.unlink', side_effect=PermissionError('busy')):
                    with self.assertRaises(ResearchError) as error:
                        write_export(target, b'original', cancel_event=event)
                self.assertIsNotNone(error.exception.owner)
                os.fstat(anchors[0])
                if replace:
                    target.unlink()
                    target.write_bytes(b'replacement')
                self.assertTrue(error.exception.owner.close())
                if replace:
                    self.assertEqual(target.read_bytes(), b'replacement')
                else:
                    self.assertFalse(target.exists())
                with self.assertRaises(OSError):
                    os.fstat(anchors[0])

    def test_snapshot_short_write_rejects_without_publishing_selected_output(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=capture(root/'source',(1,2));original=source.read_bytes();real=Path.open
            class ShortTarget:
                def __init__(self,wrapped):self.wrapped=wrapped
                def write(self,data):return max(0,len(data)-1)
                def close(self):self.wrapped.close()
            def open_file(path,*args,**kwargs):
                file=real(path,*args,**kwargs)
                return ShortTarget(file) if args and args[0]=='xb' else file
            with patch('pi.capture_tools.Path.open',open_file),self.assertRaises(ResearchError):export_records(source,root/'selected')
            self.assertFalse((root/'selected').exists());self.assertEqual(source.read_bytes(),original)

    def test_snapshot_source_close_failure_keeps_actual_descriptor_until_retry(self):
        with tempfile.TemporaryDirectory() as d:
            source=capture(Path(d)/'source',(1,));real=os.fdopen;failing=[True];fds=[]
            class CloseFailure:
                def __init__(self,wrapped):self.wrapped=wrapped;fds.append(wrapped.fileno())
                def __getattr__(self,name):return getattr(self.wrapped,name)
                def close(self):
                    if failing[0]:raise OSError('injected')
                    self.wrapped.close()
            with patch('pi.capture_tools.os.fdopen',lambda *args,**kwargs:CloseFailure(real(*args,**kwargs))),self.assertRaises(ResearchError) as error:inspect_capture(source)
            self.assertIsNotNone(error.exception.owner);os.fstat(fds[0]);failing[0]=False;self.assertTrue(error.exception.owner.close())
            with self.assertRaises(OSError):os.fstat(fds[0])


if __name__=='__main__':unittest.main()
