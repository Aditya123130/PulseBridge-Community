from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from pi import (ReplayConfig, ReplaySession, ReplaySource, ReplayError, ReplayTimeout,
                Client, ClientConfig)
import pi.replay_source as sources
from replay_fixtures import capture


class ReplayConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(); self.addCleanup(self.folder.cleanup)
        self.path = capture(Path(self.folder.name)/'source', (1,2,3,4))

    def session(self, **kwargs):
        s = ReplaySession(ReplaySource(self.path), **kwargs); self.addCleanup(s.close)
        return s

    def check(self, status):
        self.assertEqual(status.eligible, status.not_executed + status.admitted)
        self.assertEqual(status.admitted, status.delivered + status.discarded + status.pending)

    def test_pause_freezes_admission_and_backpressure_never_silently_drops(self):
        s = self.session(config=ReplayConfig(max_pending_records=1))
        s.prepare(); s.step(2)
        paused = s.pause()
        self.assertEqual((paused.admitted, paused.pending), (1,1))
        self.check(paused)
        self.assertEqual(s.read(2).record.seq, 1)
        self.assertEqual(s.status().admitted, 1)
        s.resume()
        actual = []
        while (event := s.read(2)) is not None: actual.append(event.record.seq)
        self.assertEqual(actual, [2,3,4])
        self.assertEqual(s.status().high_water_records, 1)
        self.check(s.status())

    def test_pending_step_timeout_does_not_accept_conflicting_control(self):
        s = self.session(config=ReplayConfig(max_pending_records=1))
        s.prepare(); s.step(2)
        with self.assertRaises(ReplayTimeout): s.step(0)
        with self.assertRaises(ReplayError): s.resume()
        s.cancel(); status = s.close(2)
        self.check(status)
        self.assertEqual((status.delivered, status.discarded, status.not_executed), (0,1,3))

    def test_cancel_between_read_and_enqueue_cannot_publish_to_closed_owner(self):
        s = self.session()
        entered, release = threading.Event(), threading.Event()
        original = sources._PreparedSource.records
        def gated(prepared, event):
            iterator = original(prepared, event)
            try:
                record = next(iterator)
                entered.set()
                if not release.wait(2): raise AssertionError('release timeout')
                yield record
                yield from iterator
            finally: iterator.close()
        with patch.object(sources._PreparedSource, 'records', gated):
            s.prepare(); s.start()
            self.addCleanup(release.set)
            self.assertTrue(entered.wait(2))
            s.cancel(); self.assertNotEqual(s.close(0).state, 'closed')
            replacement = self.session(); replacement.prepare()
            release.set(); s.close(2)
        replacement.start()
        output = []
        while (value := replacement.read(2)) is not None: output.append(value.record.seq)
        self.assertEqual(output, [1,2,3,4])
        self.assertEqual(s.status().admitted, 0)
        self.check(s.status()); self.check(replacement.status())

    def test_cancel_discards_pending_without_rewriting_delivered(self):
        s = self.session(); s.prepare(); s.advance_to(4, 2)
        self.assertEqual(s.read(2).record.seq, 1)
        s.cancel(); result = s.close(2)
        self.assertEqual((result.delivered,result.discarded,result.not_executed,result.pending), (1,3,0,0))
        self.assertFalse(result.complete)
        self.check(result)

    def test_recorded_cancelled_lifecycle_is_data_not_execution_cancel(self):
        from pi.capture_format import ZERO_HASH, encode_line
        import json
        bodies = [json.loads(line)['data'] for line in self.path.read_bytes().splitlines()]
        bodies[1].update(kind='lifecycle', payload={'state':'cancelled'})
        previous = ZERO_HASH
        with self.path.open('wb') as output:
            for body in bodies:
                line,previous=encode_line(body,previous); output.write(line)
        s=self.session(); s.prepare(); s.start()
        self.assertEqual(s.read(2).record.payload['state'], 'cancelled')
        for _ in range(3): s.read(2)
        self.assertIsNone(s.read(2)); self.assertTrue(s.status().complete)

    def test_live_simulator_and_replay_are_independent(self):
        s=self.session(); s.prepare()
        with Client(ClientConfig(backend='simulator',profile='fast',boot_wait=0)) as live:
            s.start()
            self.assertEqual(s.read(2).record.seq, 1)
            self.assertGreaterEqual(live.read_sample(2).index, 1)
            s.cancel(); s.close(2)
            self.assertIsNotNone(live.read_sample(2))
        self.assertFalse(s.status().complete)

    def test_running_controls_reject_invalid_state_and_complete_cancel_is_noop(self):
        s=self.session(); s.prepare(); s.start()
        with self.assertRaises(ReplayError): s.step(2)
        while s.read(2) is not None: pass
        before=s.status()
        self.assertTrue(s.cancel().complete)
        self.assertEqual(s.status().delivered,before.delivered)
        for fn in (s.start,s.pause,s.prepare):
            with self.assertRaises(ReplayError): fn()

    def test_cleanup_failure_discards_undeliverable_pending_records(self):
        s=self.session()
        closed = threading.Event()
        original=sources._PreparedSource.close
        def failure(prepared):
            closed.set(); raise OSError('remove denied')
        with patch.object(sources._PreparedSource,'close',failure):
            s.prepare(); s.start()
            self.assertTrue(closed.wait(2))
            s.close(.01)
            status=s.status()
            self.assertEqual((status.admitted,status.discarded,status.pending),(4,4,0))
            self.check(status)
        s.close(2)

    def test_eof_cannot_overwrite_acknowledged_cancellation(self):
        s=self.session()
        entered,release=threading.Event(),threading.Event()
        def eof(prepared,event):
            entered.set()
            if not release.wait(2): raise AssertionError('release timeout')
            return
            yield
        self.addCleanup(release.set)
        with patch.object(sources._PreparedSource,'records',eof):
            s.prepare(); s.start()
            self.assertTrue(entered.wait(2))
            self.assertEqual(s.cancel().state,'cancelled')
            release.set()
            self.assertIsNone(s.read(2))
            self.assertEqual(s.status().state,'cancelled')
            self.assertFalse(s.status().complete)

    def test_cleanup_retry_has_finite_wait_and_retains_live_cleanup_owner(self):
        s=self.session()
        with patch.object(sources._PreparedSource,'close',side_effect=OSError('first failure')):
            s.prepare(); s.start()
            with self.assertRaises(ReplayError):
                while s.read(2) is not None: pass
            s.close(.01)
        entered,release,returned=threading.Event(),threading.Event(),threading.Event()
        original=sources._PreparedSource.close
        def blocked(prepared):
            entered.set()
            if not release.wait(2): raise AssertionError('release timeout')
            return original(prepared)
        result=[]
        def close():
            result.append(s.close(.01)); returned.set()
        self.addCleanup(release.set)
        with patch.object(sources._PreparedSource,'close',blocked):
            thread=threading.Thread(target=close); thread.start()
            self.addCleanup(thread.join,2)
            try:
                self.assertTrue(entered.wait(2))
                self.assertTrue(returned.wait(.5),'close deadline cannot run blocking cleanup on caller')
                self.assertTrue(result[0].worker_alive)
                self.assertNotEqual(result[0].state,'closed')
            finally:
                release.set(); thread.join(2)
        self.assertEqual(s.close(2).state,'closed')

    def test_prepare_success_survives_control_before_waiter_acknowledges(self):
        s=self.session()
        notify=s._condition.notify_all
        started=[]
        def notify_and_start():
            # Emulate another control linearizing after ready is published but
            # before the preparation caller resumes; RLock preserves the order.
            if s._state=='ready' and not started:
                started.append(True); s.start()
            notify()
        with patch.object(s._condition,'notify_all',notify_and_start):
            ready=s.prepare()
        self.assertTrue(started)
        self.assertIsNotNone(ready.source)
        while s.read(2) is not None: pass
        self.assertTrue(s.status().complete)

    def test_terminal_read_after_successful_close_cannot_reopen_lifecycle(self):
        s=self.session(); s.prepare(); s.start()
        while s.read(2) is not None: pass
        self.assertFalse(s.step(2))
        self.assertTrue(s.close(2).complete)
        self.assertEqual(s.status().state,'closed')
        self.assertIsNone(s.read(0))
        self.assertEqual(s.status().state,'closed')
        self.assertEqual(s.close(2).state,'closed')

    def test_pause_during_staged_read_freezes_clock_and_admission(self):
        s=self.session()
        entered,release=threading.Event(),threading.Event()
        original=sources._PreparedSource.records
        def gated(prepared,event):
            iterator=original(prepared,event)
            try:
                record=next(iterator); entered.set()
                if not release.wait(2): raise AssertionError('release timeout')
                yield record
                yield from iterator
            finally: iterator.close()
        self.addCleanup(release.set)
        with patch.object(sources._PreparedSource,'records',gated):
            s.prepare(); s.start(); self.assertTrue(entered.wait(2))
            s.pause(); release.set()
            self.assertEqual(s.status().admitted,0)
            self.assertIsNone(s.status().logical_ns)
            s.resume()
            self.assertEqual(s.read(2).record.seq,1)
            s.cancel(); s.close(2)

    def test_cancel_after_validation_before_ready_preserves_cancelled(self):
        s=self.session()
        entered,release=threading.Event(),threading.Event()
        original=sources.ReplaySource._prepare
        def gated(source,*args):
            result=original(source,*args); entered.set()
            if not release.wait(2): raise AssertionError('release timeout')
            return result
        self.addCleanup(release.set)
        with patch.object(sources.ReplaySource,'_prepare',gated):
            with self.assertRaises(ReplayTimeout): s.prepare(.01)
            self.assertTrue(entered.wait(2)); s.cancel(); release.set()
            s.close(2)
        self.assertFalse(s.status().complete)
        self.assertIsNone(s.status().eligible)

    def test_bounded_control_reports_reader_failure(self):
        s=self.session()
        class Broken:
            def __next__(self): raise OSError('read error')
            def close(self): pass
        with patch.object(sources._PreparedSource,'records',return_value=Broken()):
            s.prepare()
            with self.assertRaises(ReplayError): s.step(2)
            s.close(2)


if __name__=='__main__': unittest.main()
