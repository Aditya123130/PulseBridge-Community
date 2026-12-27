"""The native session engine behind Client(engine="native").

The C++20 runtime owns the link, the protocol, the analysis, the queue and the capture. This
module only starts and stops it, copies samples and snapshots out of it, and gives them the
names of the Python engine. A value the runtime does not measure is named in "availability"
or is None; it is never a zero. docs/V85_A6_PYTHON_NATIVE_ENGINE.md has the field mapping.
"""
from _thread import start_new_thread
import ctypes
from errno import EPERM
import os
from pathlib import Path
import threading
import time
from types import MappingProxyType
import uuid

from ._interrupt import Event, Guard
from ._capture_native import NativeCaptureHandle, _ERRORS
from . import _runtime_native as native
from .capture_models import PROGRESS_VERSION, WAKE_POLICIES, CaptureConfig, CaptureError
from .errors import ConfigurationError, ConnectionError, InvalidStateError, ShutdownError
from .observability import (_AVAILABILITY, _RATE_COUNTERS, _SCHEMA, EventSubscription, EventTimeout, ObservabilitySnapshot,
                            ObservationStore, QueueObservation, SampleMetricsObservation, TimingObservation,
                            _health_evidence, _rates)
from .protocol import RECOVERY_SECONDS
from .runtime_observation import SNAPSHOT_VERSION, _summary
from .sdk_models import Metrics, SessionStatus

# A Protocol 3 request and its reply on the wire, 10 bits per byte: how long the software device
# takes to answer, so that a simulated session has the pace of its profile, not of the processor.
_EXCHANGE_BYTES = 64
_CAPTURE_CANCEL_SECONDS = 5  # As long as a session has to end.
_EVENT_WAIT = .05  # How often a waiting subscriber looks for events of the runtime.

# Runtime event: kind, component, severity and reason in the words of the Python engine. Events
# without an entry have no equivalent there.
_EVENTS = {
    2: ('transport_opening', 'transport', 'info', 'opening'),
    3: ('transport_opened', 'transport', 'info', 'negotiated'),
    9: ('queue_overflow', 'session', 'warning', 'overflow'),
}
_LINK_REASONS = (6, 7, 8)  # open failed, handshake failed, link lost
_NO_WINDOW = 'the native engine keeps lifetime histograms, not a window of recent durations'
_NOT_MEASURED = 'not measured by the native engine'


def _source_kind(port):
    """As the runtime labels the samples of this port; "physical_usb" before a port is known."""
    real = '/dev/ttyUSB' if port is None else os.path.realpath(port)
    return ('physical_usb' if real.startswith(('/dev/ttyUSB', '/dev/ttyACM')) else
            'software_fixture' if real.startswith('/dev/pts/') else 'custom')


def session_engines():
    """Report which session engines work here. There is no automatic choice: Client uses
    "python" unless engine="native" is given.

    native_unavailable is None, or why the native engine cannot be used:
    unsupported_platform, not_installed, load_failed or incompatible.
    """
    library, reason = native.installed()
    return dict(python=True, native=library is not None, default='python', native_unavailable=reason,
                native_interface=native.ABI_VERSION,
                native_capabilities=() if library is None else library.capability_names())


_LONGEST_INTERVAL = 3600  # Seconds between two requests; the limit of the runtime.


def _check_config(config, transport_factory):
    """Refuse what the runtime cannot do exactly as asked. Nothing has been opened yet."""
    if transport_factory is not None:
        raise ConfigurationError('the native engine cannot use a custom transport; use engine="python"')
    if config.profile == 'compat':
        raise ConfigurationError('the native engine has no text protocol; choose profile demo, fast or turbo '
                                 'or use engine="python"')
    if config.warmup_rate != config.rate:
        raise ConfigurationError(f'the native engine has one rate for the whole session; set warmup_rate to '
                                 f'{config.rate} or use engine="python"')
    if config.backend == 'serial' and config.boot_wait > RECOVERY_SECONDS:
        raise ConfigurationError(f'the native engine waits {RECOVERY_SECONDS} s before the handshake; a longer '
                                 'boot_wait needs engine="python"')
    if config.rate and config.rate * _LONGEST_INTERVAL < 1:
        raise ConfigurationError('the native engine needs at least one request an hour; a lower rate needs '
                                 'engine="python"')
    if config.backend == 'serial' and config.port != 'auto' and (
            not 5 < len(os.fsencode(config.port)) < 4096 or not config.port.startswith('/dev/') or '\0' in config.port):
        raise ConfigurationError('the native engine opens only serial ports below /dev/')


class RuntimeCapture(NativeCaptureHandle):
    """A capture written by the session runtime, with the interface of every other CaptureHandle.

    The runtime reports its newest capture only, so a handle keeps the final snapshots of its
    capture before the next one starts.
    """

    def __init__(self, runtime, path, *, session_id, config):
        self.config = config if config is not None else CaptureConfig()
        if not isinstance(self.config, CaptureConfig):
            raise TypeError('config must be CaptureConfig')
        self.config = c = self.config.for_engine('native')
        if c.max_file_bytes < 32768 + c.max_record_bytes:
            raise ValueError('file budget must include one record and control reserve')
        self._runtime, self._lock, self._final = runtime, Guard(), None
        self._late = None  # drain_timeout or cleanup_timeout
        self.capture_id, self.session_id = str(uuid.uuid4()), session_id
        self.generation, self.path = runtime.generation, Path(path)
        name = os.fsencode(self.path)
        policy, records, budget = c.resolved_wake()
        interval = max(1, int(c.flush_interval_s * 1e9))
        error = runtime.capture_start(native._Capture(
            name, self.capture_id.encode('ascii'), len(name), c.fsync, c.max_pending_records, c.max_pending_bytes,
            c.max_record_bytes, c.max_file_bytes, max(1, int(c.max_duration_s * 1e9)), c.flush_records, interval,
            min(max(1, int(budget * 1e9)), interval), WAKE_POLICIES.index(policy), records, int(c.stage_timing), 0))
        if error:
            del self._runtime  # A kept exception must not keep the session alive.
            if error == EPERM and runtime.status().state != native.RUNNING:
                raise InvalidStateError('Capture requires a running session')
            raise OSError(error, os.strerror(error), str(self.path))

    def _keep(self):
        """Called by the session once the writer has ended, before another capture starts."""
        with self._lock:
            if self._final is None:
                self._final = self._runtime.capture_status(), self._runtime.observe()

    def _snapshot(self, part):
        with self._lock:
            if self._final is not None:
                return self._final[part]
            return self._runtime.observe() if part else self._runtime.capture_status()

    def _native_status(self):
        status = self._snapshot(0)
        if self._late is not None and not status.shutdown_error:
            status.shutdown_error = _ERRORS.index(self._late)
        return status

    def _native_progress(self):
        progress = self._snapshot(1).capture
        if progress.version != PROGRESS_VERSION:
            raise RuntimeError('native runtime refused a progress snapshot')
        return progress

    def _native_wake(self):
        return self._snapshot(1).wake

    def _native_stages(self):
        return self._snapshot(1).stages

    def _request_stop(self, cancel=False):
        with self._lock:
            if self._final is None:
                self._runtime.capture_stop(cancel)

    def _join(self, timeout, record):
        deadline = None if timeout is None else time.monotonic() + timeout
        while self._final is None:
            step = time.monotonic() + native._SLICE
            if self._runtime.capture_wait(step if deadline is None else min(step, deadline)):
                return
            if deadline is not None and time.monotonic() >= deadline:
                if record and self._late is None:
                    self._late = 'drain_timeout' if self._native_status().pending else 'cleanup_timeout'
                return

    def _offer_sample(self, row, source_kind, generation):
        raise InvalidStateError('The native session offers its own samples')

    def __del__(self):
        """The runtime owns the writer; it ends with the session."""


class _Subscription(EventSubscription):
    """Pulls the runtime's events when the host asks; no thread or callback delivers them."""

    def __init__(self, store, capacity, pull):
        super().__init__(store, capacity)
        self._pull = pull

    def get(self, timeout=None):
        if timeout is not None and (type(timeout) not in (int, float) or not 0 <= timeout <= threading.TIMEOUT_MAX):
            raise ValueError("timeout must be finite, nonnegative and within the platform wait limit")
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            self._pull()
            left = _EVENT_WAIT if deadline is None else max(0, deadline - time.monotonic())
            with self._store._condition:
                self._store._condition.wait_for(self._readable, min(left, _EVENT_WAIT))
                ready = self._readable()
            late = deadline is not None and time.monotonic() >= deadline
            if ready or late:
                try:
                    return super().get(0)
                except EventTimeout:  # Another consumer was faster.
                    if late:
                        raise

    def status(self):
        self._pull()
        return super().status()


class NativeSession:
    """The generations of one client. Client documents the methods both engines have."""

    def __init__(self, config, capacity, transport_factory=None):
        _check_config(config, transport_factory)
        library, reason = native.installed()
        if library is None:
            raise ConfigurationError('native session engine is unavailable: ' + str(reason))
        self._library, self._config, self._capacity = library, config, capacity
        self._lock, self._capture_gate, self._pull_lock = Guard(), Guard(), Guard()
        self._phase, self._generation = 'closed', 0
        self._runtime: native.Runtime | None = None
        self._capture: RuntimeCapture | None = None
        self._failure: BaseException | None = None
        self._seen = 0  # Events of the runtime that the store has.
        self._claimed = b''  # Id of the last capture that start_capture returned.
        self._abandoned = b''  # Id of a capture that it had claimed and then did not return.
        self._source = 'software_fixture' if config.backend == 'simulator' else _source_kind(None)
        self._observations = ObservationStore(str(uuid.uuid4()), 0)

    # Lifecycle

    def _native_config(self, session_id, generation):
        source = self._config
        config = native.Runtime.config(self._library)
        config.response_timeout_ns = int(source.timeout * 1e9)
        config.threshold = source.threshold
        config.sample_capacity = self._capacity
        config.generation, config.session_id = generation, session_id.encode('ascii')
        if source.rate:
            config.workload.kind = native.PERIODIC
            config.workload.interval_ns = max(1, round(1e9 / source.rate))
        if source.backend == 'simulator':
            config.transport = native.SYNTHETIC
            config.synthetic.reply_delay_ns = round(_EXCHANGE_BYTES * 10 / source.baud * 1e9)
        else:
            from .transport import choose_port
            chosen = choose_port(source.port)
            self._source = _source_kind(chosen)
            port = os.fsencode(chosen)
            config.transport = native.SERIAL
            config.serial.port, config.serial.port_length = port, len(port)
            config.serial.baud, config.serial.board_profile = source.baud, source.board_profile
        return config

    def open(self, timeout):
        deadline = time.monotonic() + timeout
        store = runtime = cause = None
        cancelled = False
        result: list[int] = []
        try:
            with self._lock:
                if self._phase != 'closed':
                    raise InvalidStateError('Previous session generation is still active')
                generation = self._generation + 1
                starting = ObservationStore(str(uuid.uuid4()), generation)
                starting.event('session_starting', reason='opening')
                previous = self._observations, self._runtime  # Freed later, outside the assignments.
                # No call from here to the last assignment: Ctrl-C finds the old state or the new one.
                store = self._observations = starting
                self._phase, self._generation, self._seen, self._claimed = 'opening', generation, 0, b''
                self._runtime = self._capture = self._failure = None
                previous[0].close()
            runtime = native.Runtime(self._library, self._native_config(store._session_id, generation))
            with self._lock:
                if self._phase != 'opening' or self._generation != generation:
                    raise ConnectionError('Startup cancelled')
                self._runtime = runtime
            # The handshake takes seconds. In a thread of its own, neither Ctrl-C nor the
            # deadline has to wait for it.
            done = Event()

            def start():
                try:
                    result.append(runtime.start())
                finally:
                    done.set()
            start_new_thread(start, ())  # Not Thread.start, see start_thread.
            self._wait_for_start(done, deadline)
            if result == [0]:
                with self._lock:
                    if self._generation == generation and self._phase == 'opening':
                        self._phase = 'open'
                        self._pull()
                        self._observations.event('session_active', reason='negotiated')
                        return
                cancelled = True
            else:
                cancelled = self._phase != 'opening'
                cause = self._runtime_failure(runtime)
        except BaseException as error:
            if store is None or self._observations is not store:
                raise  # This call changed nothing.
            self._fail(generation, error)
            self._abandon(generation)
            if isinstance(error, (OSError, ValueError)):
                raise ConnectionError('Connection negotiation failed or timed out') from error
            raise
        self._fail(generation, cause)
        self._abandon(generation)
        if cancelled and cause is None:
            raise ConnectionError('Startup cancelled')
        raise ConnectionError('Connection negotiation failed or timed out') from cause

    @staticmethod
    def _wait_for_start(done, deadline):
        while not done.wait(min(native._SLICE, max(0, deadline - time.monotonic()))):
            if time.monotonic() >= deadline:
                break

    def _fail(self, generation, error):
        with self._lock:
            if self._generation == generation and self._failure is None:
                self._failure = error

    def _abandon(self, generation):
        try:
            self.close(5, generation)
        except ShutdownError:
            pass  # The phase stays "closing", which status reports and which prohibits a restart.

    def close(self, timeout, generation=None):
        deadline = time.monotonic() + timeout
        with self._lock:
            if generation is None:
                generation = self._generation
            elif generation != self._generation:
                return
            if self._phase == 'closed':
                self._observations.close()
                return
            if self._phase != 'closing':
                self._phase = 'closing'
                self._pull()  # What happened before the stop comes before it.
                self._observations.event('session_stopping', reason='cancelled')
            runtime = self._runtime
        if runtime is not None:
            # As the Python engine: unread samples and unwritten records are discarded and counted.
            runtime.stop(True)
            if not runtime.wait(deadline):
                raise ShutdownError('Native session remains active; restart prohibited')
        with self._lock:
            if generation != self._generation or self._phase == 'closed':
                return
            if self._failure is None and runtime is not None:
                self._failure = self._runtime_failure(runtime)
            self._pull()
            self._phase = 'closed'
            self._observations.event('session_stopped', reason='closed')
            self._observations.close()

    @staticmethod
    def _runtime_failure(runtime):
        """Why the session ended by itself, or None. A failed capture is not a failed session.

        The outcome comes last, after the capture is on the disk. The reason is final before
        any reader learns of the end.
        """
        status = runtime.status()
        if status.reason < native.OPEN_FAILED:
            return None
        text = 'Native session ended: ' + runtime.label(native._REASON, status.reason)
        return ConnectionError(text + (f' ({os.strerror(status.os_error)})' if status.os_error else ''))

    @property
    def failure(self):
        with self._lock:
            if self._failure is None and self._runtime is not None:
                self._failure = self._runtime_failure(self._runtime)
            return self._failure

    def status(self, cleanup_errors=()):
        failure = self.failure
        with self._lock:
            phase, generation, runtime = self._phase, self._generation, self._runtime
        connected = phase == 'open' and runtime is not None and runtime.status().state == native.RUNNING
        return SessionStatus(phase, generation, connected, str(failure) if failure else None,
                             cleanup_errors)

    # Samples

    def read(self, most, least, timeout):
        runtime = self._runtime
        if self._phase != 'open' or runtime is None:
            raise InvalidStateError('Session is not open')
        rows = runtime.read(most, least, timeout)
        if rows is None:
            raise InvalidStateError('Session stream ended')
        return rows

    # Observations

    def _counts(self, runtime, phase):
        """(status, metrics). Requests are read later, so they are never fewer than the samples. An
        observation is read after both, so its high water is never below the queue."""
        status = runtime.status()
        if phase == 'closed':  # Samples left by a session that ended before close cannot be read.
            status.discarded += status.queued
            status.queued = 0
        m = runtime.metrics()
        errors = (m.timeouts + m.format_errors + m.crc_errors + m.parser_overflows + m.stale_replies +
                  m.duplicate_replies + m.out_of_order_replies + (status.reason >= native.OPEN_FAILED))
        return status, m, Metrics(status.samples, status.queued, status.dropped, m.requests, errors, 0,
                                  status.delivered, status.discarded)

    def metrics(self):
        with self._lock:
            runtime, phase = self._runtime, self._phase
        return Metrics(0, 0, 0, 0, 0, 0) if runtime is None else self._counts(runtime, phase)[2]

    def _pull(self):
        """Copy new runtime events to the store, with their own times."""
        runtime, store = self._runtime, self._observations
        if runtime is None:
            return
        with self._pull_lock:
            self._copy_events(runtime, store)

    def _copy_events(self, runtime, store):
        for event in runtime.events(self._seen):
            if store is not self._observations:
                return
            self._seen = event.sequence
            known = _EVENTS.get(event.code)
            if known is not None:
                kind, component, severity, reason = known
                store.event(kind, component=component, severity=severity, reason=reason, at_ns=event.time_ns)
            elif event.code == 14 and event.detail == native.FAILED:
                if runtime.status().reason in _LINK_REASONS:
                    store.event('transport_failure', component='transport', severity='warning',
                                reason='io_error', at_ns=event.time_ns)
                store.event('worker_failure', component='transport', severity='error', reason='fatal',
                            at_ns=event.time_ns)

    def _pull_now(self):
        with self._lock:
            self._pull()

    def events(self, capacity):
        with self._lock:
            self._pull()
            store = self._observations
        return store.subscribe(capacity, lambda s, size: _Subscription(s, size, self._pull_now))

    def observability(self):
        with self._lock:
            runtime, phase, store = self._runtime, self._phase, self._observations
        source = self._source
        if runtime is None:
            zero = Metrics(0, 0, 0, 0, 0, 0)
            health = {'closed': 'stopped', 'opening': 'starting', 'closing': 'stopping', 'open': 'starting'}[phase]
            if self._failure is not None:
                health = 'failed'
            return store.snapshot(lifecycle=phase, source_kind=source, metrics=zero, health=health,
                                  queue=QueueObservation(self._capacity, 0, 0, 0, 0, 0, 0),
                                  health_evidence=dict(connected=False, worker_alive=False, last_activity_age_ns=None,
                                                       link='UNKNOWN', timeouts=0))
        status, m, metrics = self._counts(runtime, phase)
        observation = runtime.observe()
        failure = self.failure
        running = status.state == native.RUNNING
        lost = status.reason in _LINK_REASONS
        health = ('failed' if failure is not None else
                  {'closed': 'stopped', 'opening': 'starting', 'closing': 'stopping'}.get(phase, 'active'))
        connections = int(observation.epoch > 0)  # An epoch begins with a completed handshake.
        counters = dict(
            bytes_rx=m.bytes_rx, bytes_tx=m.bytes_tx, frames_valid=m.responses, decode_failures=m.format_errors,
            integrity_failures=m.crc_errors, stale_replies=m.stale_replies, duplicate_frames=m.duplicate_replies,
            sequence_gaps=m.sequence_gaps, transport_failures=int(lost), timeouts=m.timeouts,
            connection_attempts=1, connections=connections, reconnect_attempts=0,
            disconnections=int(status.reason == 8), requests=m.requests)
        availability = {name: text for name, text in _AVAILABILITY.items() if name != 'timing_p999'}
        availability.update({
            'counter.frames_tx': 'the native engine counts requests, not the frames of its handshakes',
            'rate.frames_tx': 'the native engine counts requests, not the frames of its handshakes',
            'rolling_rates': 'the native engine keeps lifetime counters only',
            'last_activity_age_ns': _NOT_MEASURED,
            'health.degraded': 'needs the time of the last reply, which the native engine does not report'})
        unknown = dict.fromkeys(('window_ns', 'min_ns', 'max_ns', 'p50_ns', 'p90_ns', 'p95_ns', 'p99_ns', 'p999_ns',
                                 'lifetime_min_ns'))
        timings = {'request_classification': TimingObservation(
            count=0, sum_ns=0, lifetime_count=m.exchange.count, lifetime_sum_ns=m.exchange.sum_ns,
            lifetime_max_ns=m.exchange.max_ns if m.exchange.count else None, lifetime_overflowed=False, **unknown)}
        availability['timing.request_classification'] = _NO_WINDOW
        for name in ('read', 'parser', 'queue_residence'):
            availability['timing.' + name] = _NOT_MEASURED
        now = store._clock()
        window = max(0, (now if store._closed_ns is None else store._closed_ns) - store._origin_ns)
        counts = {name: counters[name] for name in _RATE_COUNTERS if name in counters}
        counts.update(samples_decoded=m.responses, samples_accepted=metrics.accepted,
                      samples_delivered=metrics.delivered)
        rates = _rates(counts, frozenset(), window, False, availability, 'rate')
        return ObservabilitySnapshot(
            store._session_id, store._generation, _SCHEMA, now, phase, source, health,
            _health_evidence(dict(connected=running and phase == 'open', worker_alive=status.state in (1, 2, 3),
                                  last_activity_age_ns=None, timeouts=m.timeouts,
                                  link='CONNECTED' if running and phase == 'open' else
                                  'HARDWARE DISCONNECTED' if lost else 'DISCONNECTED')),
            MappingProxyType(counters), frozenset(), MappingProxyType(timings), rates, MappingProxyType({}),
            SampleMetricsObservation(metrics.accepted, metrics.queued, metrics.dropped, metrics.requests,
                                     metrics.errors, 0, metrics.delivered, metrics.discarded),
            QueueObservation(self._capacity, status.queued, observation.queue_high_water, status.samples, status.delivered,
                             status.dropped, status.discarded),
            MappingProxyType(availability), (
                'Counters and sample metrics are read one after the other; requests are never fewer than samples.',
                'Lifetime rates cover the complete generation, including the handshake.',
                'Timing durations describe host boundaries.',
                'bytes_rx and bytes_tx count requests and their replies, not the handshake.',
                'The native engine does not reconnect: a lost link ends the session.'))

    def snapshot(self, timing=True):
        """As Client._runtime_snapshot. None is a value this engine does not have."""
        with self._lock:
            runtime, phase, capture = self._runtime, self._phase, self._capture
            generation, session_id = self._generation, self._observations._session_id
        failure = self.failure
        result: dict = dict(version=SNAPSHOT_VERSION, session_id=session_id, generation=generation, phase=phase,
                            clock='monotonic', failure=None if failure is None else type(failure).__name__,
                            connected=False, last_sample_age_ns=None, last_error=None, data_plane='native',
                            queue=None, epochs=None, timing=None, partial_bytes=None, capture=None)
        if runtime is not None:
            status, m, _ = self._counts(runtime, phase)
            o = runtime.observe()
            result['connected'] = phase == 'open' and status.state == native.RUNNING
            result['last_error'] = None if failure is None else str(failure)
            result['queue'] = dict(
                capacity=o.queue_capacity, queued=status.queued, high_water=o.queue_high_water, offered=status.samples,
                delivered=status.delivered, dropped=status.dropped, discarded=status.discarded, refused=None,
                oldest_age_ns=o.oldest_queued_ns if o.queued and phase != 'closed' else None)
            result['epochs'] = dict(epochs=o.epoch, current=None if not o.epoch else dict(
                epoch=o.epoch, nonce=o.epoch_nonce, started_ns=o.epoch_started_ns, requests=o.epoch_requests,
                samples=o.epoch_samples))
            if timing:
                stages = {}
                for name in ('validate', 'process', 'accept'):
                    stage = getattr(o, name)
                    h = stage.durations
                    stages[name] = _summary(h.count, h.sum_ns, stage.min_ns, h.max_ns, None, list(h.buckets))
                result['timing'] = dict(every=1, samples=o.samples, sampled=o.samples,
                                        clock_anomalies=o.clock_anomalies, stages=stages)
                for name in ('exchange', 'host', 'lateness'):
                    h = getattr(m, name)
                    result['timing'][name] = _summary(h.count, h.sum_ns, None, h.max_ns, None, list(h.buckets))
        if capture is not None and capture.generation == generation:
            s = capture.status()
            result['capture'] = dict(engine=capture.engine, engine_fallback=None, state=s.state,
                                     primary_error=s.primary_error, shutdown_error=s.shutdown_error,
                                     cleanup_error=s.cleanup_error, progress=capture.progress(),
                                     stage_timing=capture.stage_timing() if timing else None,
                                     wake=capture.wake_counters() if timing else None)
        result['snapshot_ns'] = time.monotonic_ns()
        return result

    # Capture

    def start_capture(self, path, config, engine):
        from .capture_selection import _check
        _check(engine)
        if engine == 'python':
            raise CaptureError('a native session writes its own captures; use engine "auto" or "native"')
        runtime = newest = claimed = None
        try:
            with self._capture_gate:
                with self._lock:
                    session, previous = self._runtime, self._capture
                    if self._phase != 'open' or session is None:
                        raise InvalidStateError('Capture requires an open session')
                    session_id = self._observations._session_id
                newest = session.status().capture_id
                if newest != self._claimed or newest and newest == self._abandoned:
                    self._end_capture(session)  # Ctrl-C ended an earlier call and its cleanup.
                if previous is not None:
                    if previous.status().writer_alive:
                        raise InvalidStateError('Previous capture writer remains active')
                    previous._keep()
                runtime = session
                capture = RuntimeCapture(runtime, path, session_id=session_id, config=config)
                claimed = runtime.status().capture_id
                with self._lock:
                    if self._runtime is runtime:
                        self._capture, self._claimed = capture, claimed
                    stale = self._phase != 'open' or self._runtime is not runtime
                if stale:
                    raise InvalidStateError('Session stopped during capture startup')
                return capture
        except BaseException:
            # Ctrl-C can arrive when the writer already runs. Without its handle nobody
            # could stop it, so it ends here, or in the next call if Ctrl-C comes again.
            # Nothing may come before this assignment, which no signal interrupts.
            if claimed is not None:
                self._abandoned = claimed
            if runtime is not None and runtime.status().capture_id != newest:
                self._end_capture(runtime)
            raise

    @staticmethod
    def _end_capture(runtime):
        runtime.capture_stop(True)
        runtime.capture_wait(time.monotonic() + _CAPTURE_CANCEL_SECONDS)

    def capabilities(self):
        return self._library.capability_names()
