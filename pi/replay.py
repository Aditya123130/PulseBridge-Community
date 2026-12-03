"""Single-use, bounded logical replay with explicit pull-output accounting."""
from collections import deque
import math
import threading
import time
import uuid
from typing import cast

from .capture_models import CaptureCancelledError
from .replay_models import ReplayConfig, ReplayError, ReplayEvent, ReplayStatus, ReplayTimeout
from .replay_source import ReplaySource, _PreparedSource, record_bytes


def _timeout(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError('timeout must be finite and nonnegative')
    return value


class ReplaySession:
    """One replay identity owns one prepared input and cannot be restarted.

    A replacement is a new owner, never a retargeted old worker. File operations
    occur outside the condition. Queue pressure backpressures execution. A finite
    wait cannot kill a trusted filesystem operation; ownership remains retained.
    """
    def __init__(self, source, *, config=None):
        if not isinstance(source, ReplaySource):
            raise TypeError('source must be ReplaySource')
        self.config = config if config is not None else ReplayConfig()
        if not isinstance(self.config, ReplayConfig):
            raise TypeError('config must be ReplayConfig')
        self.source = source
        self.replay_id = str(uuid.uuid4())
        self._condition = threading.Condition()
        self._cancel = threading.Event()
        self._state = 'created'
        self._prepared = self._provenance = self._thread = None
        self._preparing = False
        self._cleanup_done = True
        self._cleanup_lock = threading.Lock()
        self._iterator = None
        self._snapshot_closed = self._iterator_closed = True
        self._validated = self._copied = 0
        self._queue = deque()
        self._bytes = self._admitted = self._delivered = self._discarded = 0
        self._high_records = self._high_bytes = self._read = 0
        self._logical = self._origin = None
        self._exhausted = self._complete = False
        self._primary = self._shutdown = self._cleanup = None
        self._mode = 'paused'
        self._horizon = 0
        self._command = self._ack = 0

    def _status_locked(self):
        eligible = self._provenance.records if self._provenance else None
        return ReplayStatus(self.replay_id, 1, self._state, self._provenance, eligible,
                            self._validated, self._copied, self._read,
                            eligible - self._admitted if eligible is not None else None,
                            self._admitted, self._admitted, self._delivered,
                            self._discarded, len(self._queue), self._bytes,
                            self._high_records, self._high_bytes, self._logical,
                            self._origin, self._exhausted, self._complete,
                            bool(self._thread and self._thread.is_alive()),
                            self._primary, self._shutdown, self._cleanup)

    def status(self):
        with self._condition:
            return self._status_locked()

    def _finish_locked(self):
        if self._state == 'closed':
            return
        if (self._cleanup_done and self._exhausted and not self._queue and
                not self._cancel.is_set() and not self._primary and not self._cleanup):
            self._complete = True
            self._state = 'completed'

    def prepare(self, timeout=5):
        deadline = time.monotonic() + _timeout(timeout)
        with self._condition:
            if self._state != 'created':
                raise ReplayError('prepare requires created state')
            self._state = 'preparing'
            self._preparing = True
            self._cleanup_done = False
            self._thread = threading.Thread(target=self._prepare_and_consume, name='pulsebridge-replay', daemon=True)
            try:
                self._thread.start()
            except BaseException:
                self._preparing = False
                self._cleanup_done = True
                self._state, self._primary = 'failed', 'worker_start_failed'
                raise
            while self._preparing:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._shutdown = 'preparation_timeout'
                    raise ReplayTimeout('preparation still owns resources')
                self._condition.wait(remaining)
            if self._provenance is None or self._primary or self._cleanup or self._cancel.is_set():
                raise ReplayError(self._primary or self._cleanup or 'preparation_cancelled')
            return self._status_locked()

    def _own(self, prepared):
        with self._condition:
            self._prepared = prepared
            self._snapshot_closed = False

    def _progress(self, copied, validated):
        with self._condition:
            self._copied, self._validated = copied, validated

    def _release_resources(self):
        # Caller owns cleanup_lock, or is the sole worker before it terminates.
        # Try both resources independently even if iterator.close() raises.
        if self._iterator is not None and not self._iterator_closed:
            try:
                self._iterator.close()
                self._iterator_closed = True
            except Exception:
                with self._condition:
                    self._cleanup = self._cleanup or 'iterator_cleanup_failed'
        if self._prepared is not None and not self._snapshot_closed:
            try:
                self._prepared.close()
                self._snapshot_closed = True
            except Exception:
                with self._condition:
                    self._cleanup = self._cleanup or 'snapshot_cleanup_failed'
        return self._iterator_closed and self._snapshot_closed

    def _prepare_and_consume(self):
        try:
            prepared = self.source._prepare(self.config, self._cancel, self._own, self._progress)
            with self._condition:
                if self._cancel.is_set():
                    raise CaptureCancelledError('preparation cancelled')
                self._provenance = prepared.provenance
                self._origin = prepared.origin_ns
                self._state = 'ready'
                self._preparing = False
                self._condition.notify_all()
        except BaseException:
            cleaned = self._release_resources()
            with self._condition:
                self._preparing = False
                self._cleanup_done = cleaned
                self._primary = None if self._cancel.is_set() else 'preparation_failed'
                self._state = 'cancelled' if self._cancel.is_set() else 'failed'
                self._condition.notify_all()
            return
        self._consume()

    def _control_locked(self):
        if self._state not in ('ready', 'paused', 'running') or self._cancel.is_set():
            raise ReplayError('replay is not executable')
        if self._command != self._ack:
            raise ReplayError('another bounded control is pending')

    def start(self):
        with self._condition:
            self._control_locked()
            self._mode = 'run'
            self._state = 'running'
            self._condition.notify_all()

    resume = start

    def pause(self):
        with self._condition:
            self._control_locked()
            self._mode = 'paused'
            self._state = 'paused'
            self._condition.notify_all()
            return self._status_locked()

    def _bounded_control(self, mode, timeout, horizon=0):
        deadline = time.monotonic() + _timeout(timeout)
        with self._condition:
            if self._complete:
                return False
            self._control_locked()
            if self._state == 'running':
                raise ReplayError('bounded control requires ready or paused state')
            if mode == 'until' and self._logical is not None and horizon < self._logical:
                raise ValueError('cannot move the logical clock backward')
            before = self._admitted
            self._command += 1
            command = self._command
            self._mode, self._horizon, self._state = mode, horizon, 'running'
            self._condition.notify_all()
            while ((self._ack < command or (self._exhausted and not self._cleanup_done))
                   and not self._cancel.is_set() and not self._primary):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ReplayTimeout('control still pending')
                self._condition.wait(remaining)
            if self._primary or self._cleanup:
                raise ReplayError(self._primary or self._cleanup)
            return self._admitted > before

    def step(self, timeout=5):
        return self._bounded_control('step', timeout)

    def advance_to(self, logical_ns, timeout=5):
        if type(logical_ns) is not int or not 0 <= logical_ns < 1 << 64:
            raise ValueError('logical_ns must be uint64')
        return self._bounded_control('until', timeout, logical_ns)

    def read(self, timeout=5):
        deadline = time.monotonic() + _timeout(timeout)
        with self._condition:
            while not self._queue:
                if self._primary or self._cleanup:
                    raise ReplayError(self._primary or self._cleanup)
                if self._cleanup_done and (self._exhausted or self._cancel.is_set() or self._state == 'closed'):
                    self._finish_locked()
                    return None
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ReplayTimeout('no replay output available')
                self._condition.wait(remaining)
            event, size = self._queue.popleft()
            self._bytes -= size
            self._delivered += 1
            self._finish_locked()
            self._condition.notify_all()
            return event

    def cancel(self):
        with self._condition:
            if self._complete or self._state in ('closed', 'failed', 'cancelled'):
                return self._status_locked()
            self._cancel.set()
            self._discarded += len(self._queue)
            self._queue.clear()
            self._bytes = 0
            self._mode = 'paused'
            self._state = 'cancelled'
            self._ack = self._command
            self._condition.notify_all()
            return self._status_locked()

    def close(self, timeout=5):
        deadline = time.monotonic() + _timeout(timeout)
        self.cancel()
        with self._condition:
            while self._preparing:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._shutdown = 'cleanup_timeout'
                    return self._status_locked()
                self._condition.wait(remaining)
            thread = self._thread
        if thread is not None and thread.ident is not None:
            thread.join(max(0, deadline - time.monotonic()))
        with self._condition:
            # A failed cleanup is retried by a retained worker, never by the
            # caller whose finite deadline must also bound this retry wait.
            if (self._thread is None or not self._thread.is_alive()) and not self._cleanup_done:
                self._thread = threading.Thread(target=self._retry_cleanup,
                                                name='pulsebridge-replay-cleanup', daemon=True)
                try:
                    self._thread.start()
                except Exception:
                    self._shutdown = 'cleanup_worker_start_failed'
                thread = self._thread
        if thread is not None and thread.ident is not None:
            thread.join(max(0, deadline - time.monotonic()))
        with self._condition:
            if (thread is not None and thread.is_alive()) or not self._cleanup_done:
                self._shutdown = 'cleanup_timeout'
            else:
                self._state = 'closed'
            return self._status_locked()

    def _retry_cleanup(self):
        with self._cleanup_lock:
            cleaned = self._release_resources()
        with self._condition:
            self._cleanup_done = cleaned
            self._condition.notify_all()

    def _output_size(self, record):
        return record_bytes(record)

    def _event_locked(self, record):
        return ReplayEvent(self.replay_id, 1, record.logical_ns - self._origin, record)

    def _admitted_locked(self, record):
        """Fixed internal extension point after successful queue admission."""

    def _consume(self):
        iterator = None
        try:
            iterator = cast(_PreparedSource, self._prepared).records(self._cancel)
            self._iterator = iterator
            self._iterator_closed = False
            staged = None
            while True:
                with self._condition:
                    while self._mode == 'paused' and not self._cancel.is_set():
                        self._condition.wait()
                    if self._cancel.is_set():
                        break
                if staged is None:
                    try:
                        record = next(iterator)
                    except StopIteration:
                        with self._condition:
                            if not self._cancel.is_set():
                                self._exhausted = True
                                self._state = 'exhausted'
                            self._ack = self._command
                            self._condition.notify_all()
                        break
                    staged = (record, self._output_size(record))
                    with self._condition:
                        self._read += 1
                record, size = staged
                with self._condition:
                    if self._cancel.is_set():
                        break
                    if self._mode == 'paused':
                        continue
                    if self._mode == 'until' and record.logical_ns > self._horizon:
                        self._mode, self._state, self._ack = 'paused', 'paused', self._command
                        self._condition.notify_all()
                        continue
                    if (len(self._queue) >= self.config.max_pending_records or
                            self._bytes + size > self.config.max_pending_bytes):
                        self._condition.wait()
                        continue
                    self._logical = record.logical_ns
                    event = self._event_locked(record)
                    self._queue.append((event, size))
                    self._admitted += 1
                    self._admitted_locked(record)
                    self._bytes += size
                    self._high_records = max(self._high_records, len(self._queue))
                    self._high_bytes = max(self._high_bytes, self._bytes)
                    staged = None
                    if self._mode == 'step':
                        self._mode, self._state, self._ack = 'paused', 'paused', self._command
                    self._condition.notify_all()
        except CaptureCancelledError:
            if not self._cancel.is_set():
                with self._condition:
                    self._primary = 'reader_failed'
        except Exception:
            with self._condition:
                self._primary = 'reader_failed'
                self._discarded += len(self._queue)
                self._queue.clear()
                self._bytes = 0
        finally:
            cleaned = self._release_resources()
            with self._condition:
                self._cleanup_done = cleaned
                if self._primary or self._cleanup:
                    self._discarded += len(self._queue)
                    self._queue.clear()
                    self._bytes = 0
                    self._state = 'failed'
                self._finish_locked()
                self._ack = self._command
                self._condition.notify_all()

    def __enter__(self):
        try:
            self.prepare()
        except BaseException:
            # Python does not call __exit__ if __enter__ fails. Request bounded
            # cleanup now so a timed-out temporary owner cannot wait ready forever.
            self.cancel()
            self.close(0)
            raise
        return self

    def __exit__(self, *_):
        self.close()
