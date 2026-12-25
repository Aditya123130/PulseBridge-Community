"""Ctrl-C at any moment: no lock stays taken, no recording or session is left behind."""
import dis
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

from pi import CaptureError, CaptureReader, ClientConfig, capture, capture_selection, session, session_engines
from pi import _interrupt, errors, native_session
from pi._interrupt import Event, Guard, Monitor, Thread, start_thread
from pi.errors import SampleTimeout
from pi.observability import ObservationStore

ROOT = Path(__file__).resolve().parents[1]
NATIVE = session_engines()['native']
if not NATIVE and os.environ.get('PB_TEST_REQUIRE_NATIVE') == '1':
    raise RuntimeError('This run must test the native session engine, but it is not installed')
ENGINES = ('python', 'native') if NATIVE else ('python',)
# Interrupts per call. More than one within microseconds break Python 3.10 itself (SystemError).
REPEATS = (1, 3) if sys.version_info >= (3, 11) else (1,)
CONFIG = ClientConfig(backend='simulator', profile='fast')


def free(lock):
    """Whether another thread can take the lock."""
    result = []

    def attempt():
        result.append(lock.acquire(timeout=.2))
        if result[0]:
            lock.release()
    thread = threading.Thread(target=attempt)
    thread.start()
    thread.join()
    return result[0]


class GuardTests(unittest.TestCase):
    def test_an_interrupt_right_after_the_acquire_frees_the_lock(self):
        class Interrupted(Guard):
            def acquire(self, *args):
                super().acquire(*args)
                raise KeyboardInterrupt
        lock = Interrupted()
        with self.assertRaises(KeyboardInterrupt):
            with lock:
                self.fail('the block must not run')
        self.assertFalse(lock._is_owned())

    def test_an_interrupted_wait_leaves_the_lock_to_its_owner(self):
        class Interrupted(Guard):
            def acquire(self, *args):
                raise KeyboardInterrupt
        lock, held, end = Interrupted(), threading.Event(), threading.Event()

        def own():
            Guard.acquire(lock)
            held.set()
            end.wait(10)
            owned.append(lock._is_owned())
            lock.release()
        owned = []
        thread = threading.Thread(target=own)
        thread.start()
        held.wait(10)
        with self.assertRaises(KeyboardInterrupt):
            with lock:
                self.fail('the block must not run')
        end.set()
        thread.join()
        self.assertEqual(owned, [True])

    def test_nested_blocks_release_one_level_each(self):
        lock = Guard()
        with lock:
            with lock:
                self.assertFalse(free(lock))
            self.assertFalse(free(lock))
        self.assertTrue(free(lock))


class MonitorTests(unittest.TestCase):
    def test_every_waiting_thread_wakes(self):
        monitor, ready, woken = Monitor(), [], []

        def wait():
            with monitor:
                woken.append(monitor.wait_for(lambda: bool(ready), 10))
        threads = [threading.Thread(target=wait) for _ in range(4)]
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + 10
        while len(monitor._waiters) < 4 and time.monotonic() < deadline:
            time.sleep(.001)
        begin = time.monotonic()
        with monitor:
            ready.append(1)
            monitor.notify_all()
        for thread in threads:
            thread.join(10)
        self.assertEqual((woken, len(monitor._waiters)), ([True] * 4, 0))
        self.assertLess(time.monotonic() - begin, 5)  # A forgotten one would wake at its timeout of 10 s.

    def test_a_timeout_takes_the_lock_again_and_leaves_no_waiter(self):
        monitor = Monitor()
        with monitor:
            start = time.monotonic()
            self.assertFalse(monitor.wait(.05))
            self.assertGreaterEqual(time.monotonic() - start, .045)
            self.assertTrue(monitor._is_owned())
            self.assertFalse(monitor.wait_for(lambda: False, 0))
        self.assertEqual((len(monitor._waiters), free(monitor)), (0, True))

    def test_a_wait_gives_up_every_level_of_a_nested_lock(self):
        monitor, seen = Monitor(), []
        with monitor, monitor:

            def look():
                seen.append(free(monitor))
                with monitor:
                    monitor.notify_all()
            thread = threading.Thread(target=look)
            thread.start()
            monitor.wait_for(lambda: bool(seen), 10)
            thread.join()
            self.assertEqual(monitor._release_save()[0], 2)
            monitor._acquire_restore((2, threading.get_ident()))
        self.assertEqual((seen, free(monitor)), ([True], True))

    def test_an_interrupt_after_the_wait_released_the_lock_takes_it_again(self):
        class Interrupted(Monitor):
            def _release_save(self):
                super()._release_save()
                raise KeyboardInterrupt
        monitor = Interrupted()
        with self.assertRaises(KeyboardInterrupt):
            with monitor:
                try:
                    monitor.wait(5)
                finally:
                    self.assertTrue(monitor._is_owned())
        self.assertEqual((len(monitor._waiters), free(monitor)), (0, True))

    def test_a_thread_without_the_lock_is_refused(self):
        monitor = Monitor()
        for call in (monitor.wait, monitor.notify_all):
            with self.assertRaises(RuntimeError):
                call()
        self.assertEqual(len(monitor._waiters), 0)

    def test_a_notification_that_was_interrupted_can_be_repeated(self):
        monitor, result = Monitor(), []

        def wait():
            with monitor:
                result.append(monitor.wait(10))
        thread = threading.Thread(target=wait)
        thread.start()
        while not monitor._waiters:
            time.sleep(.001)
        with monitor:
            monitor._waiters[0].release()  # As far as an interrupted notify_all got.
            monitor.notify_all()
        thread.join(10)
        self.assertEqual(result, [True])

    def test_an_event_reports_wakes_and_clears(self):
        event = Event()
        self.assertFalse(event.wait(.01))
        timer = threading.Timer(.02, event.set)
        timer.start()
        self.assertTrue(event.wait(10))
        timer.join()
        self.assertTrue(event.is_set())
        event.clear()
        self.assertFalse(event.is_set())


class StartThreadTests(unittest.TestCase):
    def test_it_returns_with_the_thread_started(self):
        end = threading.Event()
        thread = threading.Thread(target=end.wait, args=(10,))
        start_thread(thread)
        self.assertTrue(thread.is_alive())
        end.set()
        thread.join()

    def test_a_failed_start_reaches_the_caller(self):
        thread = threading.Thread(target=int)
        with mock.patch.object(thread, 'start', side_effect=RuntimeError("can't start new thread")):
            with self.assertRaisesRegex(RuntimeError, "can't start"):
                start_thread(thread)

    def test_an_interrupted_caller_can_see_that_the_thread_runs(self):
        class Interrupted(Event):
            calls = 0

            def wait(self, timeout=None):
                Interrupted.calls += 1
                if Interrupted.calls == 1:
                    raise KeyboardInterrupt
                return super().wait(timeout)
        end = threading.Event()
        thread = threading.Thread(target=end.wait, args=(10,))
        with mock.patch.object(_interrupt, 'Event', Interrupted), self.assertRaises(KeyboardInterrupt):
            start_thread(thread)
        self.assertIsNotNone(thread.ident)
        end.set()
        thread.join()


class ThreadTests(unittest.TestCase):
    def setUp(self):
        self.end = threading.Event()
        self.addCleanup(self.end.set)

    @unittest.skipUnless(hasattr(signal, 'setitimer'), 'needs interval timers')
    def test_an_interrupted_join_does_not_report_a_running_thread_as_finished(self):
        def interrupt(*_):
            raise KeyboardInterrupt
        self.addCleanup(signal.signal, signal.SIGALRM, signal.signal(signal.SIGALRM, interrupt))
        thread = Thread(target=self.end.wait, args=(30,))
        thread.start()
        signal.setitimer(signal.ITIMER_REAL, .05)
        with self.assertRaises(KeyboardInterrupt):
            thread.join()
        self.assertTrue(thread.is_alive())
        start = time.monotonic()
        thread.join(.05)
        self.assertGreaterEqual(time.monotonic() - start, .045)
        self.assertTrue(thread.is_alive())
        self.end.set()
        thread.join(10)
        self.assertFalse(thread.is_alive())

    def test_it_ends_after_an_exception_and_leaves_no_reference(self):
        class Failing(Thread):
            def run(self):
                raise ValueError('expected')
        thread = Failing()
        self.assertFalse(thread.is_alive())
        with mock.patch.object(threading, 'excepthook'):
            thread.start()
            thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertNotIn('run', vars(thread))

    def test_a_run_given_to_one_thread_is_the_one_that_runs(self):
        thread, ran = Thread(target=ran_instead), []
        thread.run = own = lambda: ran.append(threading.current_thread())
        with mock.patch.object(threading.Thread, 'start', side_effect=RuntimeError('no thread')):
            with self.assertRaises(RuntimeError):
                thread.start()
        self.assertIs(thread.run, own)
        self.assertFalse(thread.is_alive())
        thread.start()
        thread.join(10)
        self.assertEqual(ran, [thread])
        self.assertIs(thread.run, own)

    def test_a_join_that_can_never_end_is_refused(self):
        thread, errors = Thread(target=self.end.wait, args=(30,)), []
        with self.assertRaises(RuntimeError):
            thread.join()

        def join_itself():
            try:
                own.join()
            except RuntimeError as error:
                errors.append(error)
        own = Thread(target=join_itself)
        own.start()
        own.join(10)
        self.assertEqual(len(errors), 1)


def ran_instead():
    raise AssertionError('the target ran, not the run of the thread')


def uncovered_jumps(code):
    """Backward jumps, where signals are checked, that lack the with or try around their loop."""
    instructions = list(dis.get_instructions(code))
    names = {i.offset: i.opname for i in instructions}
    table = dis._parse_exception_table(code)

    def handlers(offset, seen=()):
        found = set()
        for entry in table:
            if entry.start <= offset < entry.end and entry.target not in seen:
                if names[entry.target] == 'PUSH_EXC_INFO':
                    found.add(entry.target)
                else:  # A comprehension restores its names there; what matters is around it.
                    found |= handlers(entry.target, (*seen, entry.target))
        return found
    line = code.co_firstlineno
    for index, i in enumerate(instructions):
        line = (i.positions.lineno if i.positions else None) or line
        # After POP_EXCEPT the jump belongs to a with that swallowed an exception; none here does.
        swallowed = any(x.opname == 'POP_EXCEPT' for x in instructions[max(0, index - 4):index])
        if i.opname == 'JUMP_BACKWARD' and not swallowed and not handlers(i.argval) <= handlers(i.offset):
            yield f'{code.co_qualname}:{line}'
    for constant in code.co_consts:
        if isinstance(constant, types.CodeType):
            yield from uncovered_jumps(constant)


@unittest.skipUnless(sys.version_info >= (3, 11), 'Python 3.10 has no exception tables, and not this gap')
class CompiledLoopTests(unittest.TestCase):
    MODULES = ('_interrupt', 'session', 'native_session', '_runtime_native', 'observability', 'capture',
               '_capture_native', 'capture_selection', 'engine', 'runtime_observation', 'transport', 'adapters')
    # These run in threads of their own, where Python handles no signals.
    WORKERS = ('CaptureHandle._consume', 'SerialWorker._consume_output', 'SerialWorker.run')

    def test_no_loop_of_the_session_modules_can_leave_a_lock_taken(self):
        found = []
        for name in self.MODULES:
            path = ROOT / 'pi' / (name + '.py')
            for place in uncovered_jumps(compile(path.read_text(encoding='utf-8'), str(path), 'exec')):
                if place.rsplit(':', 1)[0] not in self.WORKERS:
                    found.append(f'{name}.{place}')
        self.assertEqual(found, [])

    @unittest.skipUnless((3, 12) <= sys.version_info < (3, 15), 'depends on the compiler')
    def test_the_search_finds_such_a_loop(self):
        source = 'def f(lock, rows, a):\n with lock:\n  for r in rows:\n   if a <= r:\n    a = r\n   elif a: continue\n'
        self.assertTrue(list(uncovered_jumps(compile(source, 'x', 'exec'))))


class InterruptedCallTests(unittest.TestCase):
    """One interrupt at a chosen place of a call; the client must stay usable."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)

    def client(self, engine):
        client = session.Client(CONFIG, engine=engine)
        self.addCleanup(client.close)
        return client

    def usable(self, client):
        client.close(5)
        client.open()
        self.assertTrue(client.read_samples(1, 5))
        client.close(5)
        self.assertEqual(client.status.state, 'closed')

    def test_an_interrupted_open_closes_what_it_began(self):
        for engine in ENGINES:
            client = self.client(engine)
            target = (session, 'start_thread') if engine == 'python' else (native_session, 'start_new_thread')
            with mock.patch.object(*target, side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    client.open()
            self.assertEqual(client.status.state, 'closed')
            self.usable(client)

    def test_an_interrupt_after_the_writer_started_ends_the_capture(self):
        real = capture.start_thread

        def start(thread):
            real(thread)
            raise KeyboardInterrupt
        client = self.client('python')
        client.open()
        with mock.patch.object(capture, 'start_thread', start), self.assertRaises(KeyboardInterrupt):
            client.start_capture(self.path / 'a', engine='python')
        abandoned = client._created[-1]
        abandoned._thread.join(10)
        status = abandoned.status()
        self.assertEqual((status.writer_alive, status.state), (False, 'cancelled'))
        with self.assertRaises(CaptureError):
            CaptureReader(self.path / 'a').verify()  # Cancelled, so it never claims to be complete.
        handle = client.start_capture(self.path / 'b', engine='python')
        client.read_samples(1, 5)
        self.assertTrue(handle.stop().complete)

    def test_an_interrupt_after_the_capture_was_opened_ends_it(self):
        real, opened = capture_selection.open_capture, []

        def opening(*args, **options):
            opened.append(real(*args, **options))
            raise KeyboardInterrupt
        client = self.client('python')
        client.open()
        with mock.patch.object(capture_selection, 'open_capture', opening), self.assertRaises(KeyboardInterrupt):
            client.start_capture(self.path / 'a', engine='python')
        opened[0]._thread.join(10)
        self.assertEqual((opened[0].status().writer_alive, opened[0].status().state), (False, 'cancelled'))
        self.assertTrue(client.start_capture(self.path / 'b', engine='python').stop().complete)

    def test_an_interrupt_as_the_start_ends_does_not_block_close(self):
        class Interrupted(_interrupt.Event):
            def set(self):
                if sys._getframe(1).f_code.co_name == 'open':
                    raise KeyboardInterrupt  # Where a signal is handled when set() begins.
                super().set()
        client = self.client('python')
        with mock.patch.object(session, 'Event', Interrupted), self.assertRaises(KeyboardInterrupt):
            client.open()
        begin = time.monotonic()
        client.close(5)
        self.assertLess(time.monotonic() - begin, 4)
        self.assertEqual(client.status.state, 'closed')
        client.open()
        self.assertEqual(len(client.read_samples(1, 5)), 1)

    def test_an_interrupt_before_the_writer_started_leaves_no_file(self):
        client = self.client('python')
        client.open()
        with mock.patch.object(capture, 'start_thread', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                client.start_capture(self.path / 'a', engine='python')
        self.assertFalse((self.path / 'a').exists())
        self.assertTrue(client.start_capture(self.path / 'a', engine='python').stop().complete)

    def test_the_next_capture_ends_one_whose_cleanup_was_interrupted_too(self):
        for engine in ENGINES:
            client = self.client(engine)
            client.open()
            if engine == 'python':
                cleanup = mock.patch.object(capture.CaptureHandle, '_request_stop', side_effect=KeyboardInterrupt)
                real = capture.CaptureHandle.__init__

                def create(self, *args, **options):
                    real(self, *args, **options)
                    raise KeyboardInterrupt
                start = mock.patch.object(capture.CaptureHandle, '__init__', create)
            else:
                cleanup = mock.patch.object(native_session.NativeSession, '_end_capture', side_effect=KeyboardInterrupt)
                real = native_session.RuntimeCapture.__init__

                def create(self, *args, **options):
                    real(self, *args, **options)
                    raise KeyboardInterrupt
                start = mock.patch.object(native_session.RuntimeCapture, '__init__', create)
            with cleanup, start, self.assertRaises(KeyboardInterrupt):
                client.start_capture(self.path / (engine + 'a'), engine=engine)
            handle = client.start_capture(self.path / (engine + 'b'), engine=engine)
            self.assertTrue(client.read_samples(1, 5))
            self.assertTrue(handle.stop().complete)
            self.usable(client)

    def test_the_next_capture_ends_one_that_was_lost_on_its_way_to_the_caller(self):
        """One interrupt when the work is done, before the caller has the handle; one in the cleanup."""
        class Gate(Guard):
            interrupted = False

            def __exit__(self, *failure):
                self.release()
                if not self.interrupted:
                    self.interrupted = True
                    raise KeyboardInterrupt
        for engine in ENGINES:
            client = self.client(engine)
            client.open()
            if engine == 'python':
                owner = client
                cleanup = mock.patch.object(capture.CaptureHandle, '_request_stop', side_effect=KeyboardInterrupt)
            else:
                owner = client._native
                cleanup = mock.patch.object(native_session.NativeSession, '_end_capture', side_effect=KeyboardInterrupt)
            owner._capture_gate = Gate()
            with cleanup, self.assertRaises(KeyboardInterrupt):
                client.start_capture(self.path / (engine + 'lost'), engine=engine)
            lost = owner._capture
            self.assertTrue(lost.status().writer_alive)
            handle = client.start_capture(self.path / (engine + 'next'), engine=engine)
            self.assertEqual((lost.status().writer_alive, lost.status().state), (False, 'cancelled'))
            # A capture that the caller has is refused a second one, and goes on.
            with self.assertRaises(errors.InvalidStateError):
                client.start_capture(self.path / (engine + 'third'), engine=engine)
            self.assertTrue(client.read_samples(1, 5))
            self.assertTrue(handle.stop().complete)
            self.usable(client)

    def test_a_close_ends_a_capture_that_nobody_received(self):
        real = capture.CaptureHandle.__init__

        def create(self, *args, **options):
            real(self, *args, **options)
            raise KeyboardInterrupt
        client = self.client('python')
        client.open()
        with mock.patch.object(capture.CaptureHandle, '__init__', create), \
                mock.patch.object(capture.CaptureHandle, '_request_stop', side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            client.start_capture(self.path / 'a', engine='python')
        self.assertTrue(client._created[-1].status().writer_alive)
        client.close(5)
        self.assertFalse(client._created[-1].status().writer_alive)

    def test_an_interrupted_read_keeps_the_sample_counts_balanced(self):
        store = ObservationStore('8d3a5b0e-6a43-4d0b-9f0b-1c5f0f2f7a11', 1)
        buffer = session.SampleBuffer(8, 1, store)
        for index in range(4):
            buffer._offered += 1
            buffer._rows.append({'_queued_ns': 0, 'index': index})
        with mock.patch.object(store, 'increment', side_effect=KeyboardInterrupt):
            for read in (lambda: buffer.get(1), lambda: buffer.get_many(2, 1, 1)):
                with self.assertRaises(KeyboardInterrupt):
                    read()
        self.assertEqual((buffer._offered, buffer.delivered, len(buffer._rows)), (4, 3, 1))
        self.assertTrue(free(buffer._condition))
        self.assertEqual(buffer.get(1)['index'], 3)
        with self.assertRaises(SampleTimeout):
            buffer.get(.001)

    def test_an_interrupted_event_leaves_no_gap(self):
        store = ObservationStore('8d3a5b0e-6a43-4d0b-9f0b-1c5f0f2f7a11', 1)
        store.event('session_starting', reason='opening')
        with mock.patch.object(store, '_advance', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                store.event('session_active', reason='negotiated')
        store.event('session_active', reason='negotiated')
        self.assertEqual([event.event_seq for event in store._event_history], [1, 2])


STRESS = r'''
import atexit, json, os, random, signal, sys, tempfile, threading, time
from pi import ClientConfig, errors
from pi.session import Client
engine, seconds, most = sys.argv[1], float(sys.argv[2]), int(sys.argv[3])
random.seed(7)
armed = hits = 0
last = [time.monotonic(), 'start']


def interrupt(*_):
    global armed, hits
    if armed:
        armed -= 1
        hits += 1
        raise KeyboardInterrupt


def watchdog():
    while time.monotonic() - last[0] < 15:
        time.sleep(.2)
    print(json.dumps(dict(result='hang', call=last[1], interrupts=hits)), flush=True)
    os._exit(3)


def call(depth, op, span):
    """At most `most` interrupts, and more handlers than that, so none escapes."""
    global armed
    try:
        if depth:
            call(depth - 1, op, span)
        else:
            armed = most
            signal.setitimer(signal.ITIMER_REAL, random.uniform(2e-6, span), random.uniform(2e-5, 1e-3))
            op()
    except (KeyboardInterrupt, errors.SampleTimeout, errors.InvalidStateError, TimeoutError):
        pass
    armed = 0


signal.signal(signal.SIGALRM, interrupt)
threading.Thread(target=watchdog, daemon=True).start()
rounds = 0
atexit.register(signal.setitimer, signal.ITIMER_REAL, 0)
with tempfile.TemporaryDirectory() as directory:
    client = Client(ClientConfig(backend='simulator', profile='fast'), sample_capacity=64, engine=engine)
    client.open()  # Its imports; an interrupted import is Python's own matter.
    client.start_capture(os.path.join(directory, 'first'), engine=engine).stop()
    client.close(5)
    end, lost = time.monotonic() + seconds, 0
    while not rounds or time.monotonic() < end:
        rounds += 1
        last[:] = time.monotonic(), 'open'
        call(most + 1, client.open, .004)
        client.close(5)
        client.open()
        events = client.events(capacity=16)
        operations = dict(metrics=client.metrics, status=lambda: client.status, observability=client.observability,
                          read=lambda: client.read_samples(8, .01), one=lambda: client.read_sample(.01),
                          events=lambda: events.get(.001), snapshot=client._runtime_snapshot)
        for index in range(300):
            name = random.choice(list(operations))
            last[:] = time.monotonic(), name
            call(most + 1, operations[name], 150e-6)
        for index in range(20):
            last[:] = time.monotonic(), 'start_capture'
            path = os.path.join(directory, f'{rounds}-{index}')
            kept = []
            call(most + 1, lambda: kept.append(client.start_capture(path, engine=engine)), .002)
            if kept:
                last[1] = 'stop'
                call(most + 1, kept[0].stop, .001)
                kept[0].stop()
            last[1] = 'capture after an interrupt'
            limit = time.monotonic() + 1
            while True:
                try:
                    handle = client.start_capture(path + 'b', engine=engine)
                    break
                except errors.InvalidStateError:
                    time.sleep(.005)
                    if time.monotonic() > limit:
                        # Python 3.10 can lose the result of a call that has returned. Such a
                        # capture runs without its handle, and close must be able to end it.
                        lost += 1
                        client.close(5)
                        client.open()
                        events = client.events(capacity=16)
                        limit += 10
            assert handle.stop().complete
        last[:] = time.monotonic(), 'read after interrupts'
        assert client.read_samples(1, 5)
        last[1] = 'close'
        call(most + 1, lambda: client.close(5), .004)
        client.close(5)
    signal.setitimer(signal.ITIMER_REAL, 0)
    print(json.dumps(dict(result='ok', rounds=rounds, interrupts=hits, lost=lost)), flush=True)
'''


@unittest.skipUnless(hasattr(signal, 'setitimer'), 'needs interval timers')
class InterruptStressTests(unittest.TestCase):
    """Real signals at random moments. The engines of A6 before this test hung within seconds."""

    def stress(self, engine, most):
        environment = dict(os.environ, PYTHONPATH=os.pathsep.join([str(ROOT), os.environ.get('PYTHONPATH', '')]))
        done = subprocess.run([sys.executable, '-c', STRESS, engine, '4', str(most)], cwd=tempfile.gettempdir(),
                              env=environment, capture_output=True, text=True, timeout=90)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        result = json.loads(done.stdout.splitlines()[-1])
        self.assertEqual(result['result'], 'ok')
        self.assertGreater(result['interrupts'], 50)
        if sys.version_info >= (3, 11):
            self.assertEqual(result['lost'], 0)

    def test_python_sessions_survive_single_and_repeated_interrupts(self):
        for most in REPEATS:
            with self.subTest(most=most):
                self.stress('python', most)

    @unittest.skipUnless(NATIVE, 'native runtime not built')
    def test_native_sessions_survive_single_and_repeated_interrupts(self):
        for most in REPEATS:
            with self.subTest(most=most):
                self.stress('native', most)


if __name__ == '__main__':
    unittest.main()
