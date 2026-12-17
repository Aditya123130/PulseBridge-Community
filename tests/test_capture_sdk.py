from pathlib import Path
import tempfile
import unittest
import threading
from unittest.mock import patch

from pi import Client, ClientConfig
from pi.errors import InvalidStateError


class CaptureSDKTests(unittest.TestCase):
    def test_capture_is_not_a_competing_sample_consumer(self):
        from pi.capture_format import CaptureReader
        with tempfile.TemporaryDirectory() as d:
            with Client(ClientConfig(backend='simulator', profile='fast', boot_wait=0)) as c:
                self.assertTrue(hasattr(c, 'start_capture'), 'generation-owned capture API missing')
                # Previously queued samples predate admission and are not replayed
                # into a new capture. Check publications created after attachment.
                h = c.start_capture(Path(d)/'capture.jsonl')
                cutoff = c.metrics().accepted
                delivered = []
                while len(delivered) < 5:
                    sample = c.read_sample(2)
                    if sample.index > cutoff + 1:
                        delivered.append(sample)
                s = h.stop(timeout=2)
                self.assertTrue(s.complete)
                rows = tuple(CaptureReader(h.path).records())
                indices = {r.payload['index'] for r in rows if r.kind == 'sample'}
                self.assertTrue({s.index for s in delivered}.issubset(indices))
                self.assertEqual(s.offered,s.admitted+s.rejected)

    def test_restart_does_not_retarget_old_capture(self):
        with tempfile.TemporaryDirectory() as d:
            c=Client(ClientConfig(backend='simulator',profile='fast',boot_wait=0))
            self.addCleanup(c.close)
            c.open()
            self.assertTrue(hasattr(c, 'start_capture'), 'generation-owned capture API missing')
            old=c.start_capture(Path(d)/'first.jsonl')
            c.read_sample(2)
            c.close()
            previous=old.status()
            self.assertFalse(previous.writer_alive)
            self.assertEqual(previous.pending,0)
            c.open()
            new=c.start_capture(Path(d)/'second.jsonl')
            c.read_sample(2)
            self.assertTrue(new.stop(timeout=2).complete)
            self.assertEqual(old.status(),previous)
            self.assertNotEqual(old.session_id,new.session_id)
            self.assertEqual(new.generation,old.generation+1)

    def test_capture_requires_open_session_and_single_owner(self):
        with tempfile.TemporaryDirectory() as d:
            c=Client(ClientConfig(backend='simulator',profile='fast',boot_wait=0))
            self.assertTrue(hasattr(c, 'start_capture'), 'generation-owned capture API missing')
            with self.assertRaises(InvalidStateError):c.start_capture(Path(d)/'closed')
            with c:
                h=c.start_capture(Path(d)/'first')
                with self.assertRaises(InvalidStateError):c.start_capture(Path(d)/'second')
                self.assertTrue(h.stop(timeout=2).complete)
                self.assertTrue(c.start_capture(Path(d)/'third').stop(timeout=2).complete)

    def test_sample_is_not_delivered_before_its_capture_admission(self):
        from pi.session import SampleBuffer
        from pi.engine import State
        from pi.capture import CaptureHandle
        import uuid
        with tempfile.TemporaryDirectory() as d:
            h=CaptureHandle(Path(d)/'capture',session_id=str(uuid.uuid4()),generation=1)
            self.addCleanup(lambda:h.stop(timeout=2,cancel=True))
            b=SampleBuffer(4,1)
            b._capture=h
            entered,release,delivered=threading.Event(),threading.Event(),threading.Event()
            self.addCleanup(release.set)
            state=State(0,1)
            row={'index':1}
            with patch.object(h,'_offer_sample',side_effect=lambda *args:(entered.set(),release.wait(2))):
                # State.add needs the actual sample schema; isolate that existing
                # unrelated accumulator, but keep real buffer and capture handoff.
                with patch.object(state,'add'):
                    producer=threading.Thread(target=lambda:b.publish(state,row,{},'custom'))
                    producer.start()
                    self.assertTrue(entered.wait(2))
                    consumer=threading.Thread(target=lambda:(b.get(1),delivered.set()))
                    consumer.start()
                    self.assertFalse(delivered.wait(.02),'capture handoff was overtaken')
                    release.set()
                    producer.join(2);consumer.join(2)
                    self.assertFalse(producer.is_alive() or consumer.is_alive())
                    self.assertTrue(delivered.is_set())

    def test_cancelled_startup_retains_blocked_writer_ownership(self):
        import pi.capture as capture
        from test_capture_lifecycle import BoundaryFile
        from pi.errors import ShutdownError
        with tempfile.TemporaryDirectory() as d:
            c=Client(ClientConfig(backend='simulator',profile='fast',boot_wait=0))
            c.open()
            entered,release,closing,finish= [threading.Event() for _ in range(4)]
            errors=[]
            opened=capture._open_output
            class BlockedClose(BoundaryFile):
                def close(self):
                    closing.set()
                    if not finish.wait(15):
                        raise OSError('fixture release missing')
                    self.file.close()
            def output(path):
                entered.set()
                self.assertTrue(release.wait(3))
                return BlockedClose(opened(path))
            def start():
                # The blocked file only reaches the Python engine; test_capture_engines covers native.
                try:c.start_capture(Path(d)/'capture',engine='python')
                except Exception as error:errors.append(error)
            with patch.object(capture,'_open_output',output):
                thread=threading.Thread(target=start)
                thread.start()
                try:
                    self.assertTrue(entered.wait(2))
                    with self.assertRaises(ShutdownError):c.close(timeout=.01)
                    release.set()
                    self.assertTrue(closing.wait(2))
                    # The stale constructor's own bounded stop expires; Client
                    # must still retain that owner when it subsequently closes.
                    thread.join(6)
                    self.assertFalse(thread.is_alive())
                    with self.assertRaises(ShutdownError):c.close(timeout=.01)
                    with self.assertRaises(InvalidStateError):c.open()
                    self.assertTrue(errors)
                finally:
                    release.set();finish.set();thread.join(6);c.close()


if __name__=='__main__':unittest.main()
