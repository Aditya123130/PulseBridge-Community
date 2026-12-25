"""Locks that survive Ctrl-C.

Python runs signal handlers in the main thread, between two bytecodes. The locks of threading
have moments where the exception of a handler (KeyboardInterrupt) leaves them locked for ever:
after acquire has succeeded but before the with block has begun (Lock on Python 3.14, Condition
and Event on every version), and in Condition.__exit__ before its release. Every other thread
that needs the lock then waits without end.

These classes close those moments. An interpreter checks for signals when a Python function
starts, when a call of a C function returns and when a loop repeats. So __enter__ takes the lock
inside a try statement, and __exit__ stays the C method of RLock, which no signal can precede.
A lock knows its owner, so an interrupted acquire can tell whether it got the lock.

Two rules remain for code that the main thread runs under such a lock:
- Change related fields with no call in between, so that they stay consistent.
- Put a loop with a condition in a function of its own. For "while x:" or "if x: continue" the
  compiler emits a backward jump that the with or try block around it does not cover (seen on
  Python 3.12 to 3.14), and a signal is checked at that jump: the lock would stay taken.
  tests/test_interrupt.py searches the compiled code for such jumps.
"""
from _thread import RLock, allocate_lock, get_ident, start_new_thread
from collections import deque
from collections.abc import Callable
from functools import partial
import threading
import time


class Guard(RLock):  # pyright: ignore[reportGeneralTypeIssues] - It can be subclassed; the stub says no.
    """A lock for with statements."""

    # Methods of RLock that threading.Condition uses too; the stub does not have them.
    _is_owned: Callable[[], bool]
    _release_save: Callable[[], tuple]
    _acquire_restore: Callable[[tuple], None]

    def __enter__(self):
        try:
            self.acquire()
        except BaseException:
            # The first call must be the release: a second signal can arrive after it.
            try:
                self.release()
            except RuntimeError:
                pass  # Interrupted while it waited; the lock belongs to another thread.
            raise
        return True


class Monitor(Guard):
    """A condition variable and its lock; it wakes all waiting threads, never one of them."""

    def __init__(self):
        self._waiters = deque()

    def wait(self, timeout=None):
        """Whether notify_all came before the timeout. The lock is held again in every case."""
        if not self._is_owned():
            raise RuntimeError('cannot wait on a lock that is not held')
        waiter, woken, state = allocate_lock(), False, (1, get_ident())
        waiter.acquire()
        self._waiters.append(waiter)
        try:
            state = self._release_save()
            woken = waiter.acquire() if timeout is None else waiter.acquire(True, max(0, timeout))
            return woken
        finally:
            # Nothing may come before this C call, which no signal interrupts. Python 3.10 checks
            # for signals at conditions and at the start of a handler, unless that is a try.
            try:
                self._acquire_restore(state)
            finally:
                if not woken:
                    self._forget(waiter)

    def _forget(self, waiter):
        try:
            self._waiters.remove(waiter)
        except ValueError:
            pass

    def wait_for(self, predicate, timeout=None):
        """Wait until predicate() is true or the timeout has passed; returns its last value."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while not (result := predicate()):
            left = None if deadline is None else deadline - time.monotonic()
            if left is not None and left <= 0:
                break
            self.wait(left)
        return result

    def notify_all(self):
        if not self._is_owned():
            raise RuntimeError('cannot notify on a lock that is not held')
        for waiter in self._waiters:
            try:
                waiter.release()
            except RuntimeError:
                pass  # An interrupted call has already released it.
        self._waiters.clear()


class Event:
    """threading.Event on a Monitor."""

    def __init__(self):
        self._monitor, self._flag = Monitor(), False

    def is_set(self):
        return self._flag

    def set(self):
        self._flag = True  # First, so an interrupted call has still set it.
        with self._monitor:
            self._monitor.notify_all()

    def clear(self):
        self._flag = False

    def wait(self, timeout=None):
        if self._flag:
            return True
        with self._monitor:
            return self._monitor.wait_for(self.is_set, timeout)


class Thread(threading.Thread):
    """A thread whose join and is_alive stay true after Ctrl-C.

    On Python 3.10 to 3.12 an interrupted Thread.join marks a thread that still runs as finished
    (seen on 3.10.22, 3.11.18 and 3.12.16). This class keeps its own mark, set after run.
    """

    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        self._over = Event()

    def start(self):
        own = vars(self).get('run')  # A caller may have given this thread a run of its own.
        self.run = partial(self._run_and_mark, own)
        try:
            super().start()
        except BaseException:
            if self.ident is None:
                self._restore_run(own)
            raise

    def _restore_run(self, own):
        if own is None:
            del self.run  # The method of the class again, without a reference cycle.
        else:
            self.run = own

    def _run_and_mark(self, own):
        try:
            self._restore_run(own)
            self.run()
        finally:
            self._over.set()

    def is_alive(self):
        return self.ident is not None and not self._over.is_set()

    def join(self, timeout=None):
        if self.ident is None or self is threading.current_thread():
            super().join(timeout)  # Raises RuntimeError.
        if self._over.wait(timeout):
            super().join(1)  # The thread is only returning.


def start_thread(thread):
    """thread.start(), but not in the calling thread.

    Thread.start takes a lock of the threading module that every start in the process needs, and
    Ctrl-C could leave that lock taken. Signals are only handled in the main thread, so a helper
    thread does it. An interrupted call returns when the start is over (or after a second), so
    that the caller can see from thread.ident whether it must stop the thread.
    """
    done, failure = Event(), []

    def start():
        try:
            thread.start()
        except BaseException as error:
            failure.append(error)
        finally:
            done.set()
    try:
        start_new_thread(start, ())
        done.wait()
    except BaseException:
        done.wait(1)
        raise
    if failure:
        raise failure[0]
