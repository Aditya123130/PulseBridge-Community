"""Synchronous SDK lifecycle over the existing acquisition worker."""
from collections import deque
import math
from pathlib import Path
import tempfile
import threading
import time
import uuid
from typing import Callable, Iterator, TYPE_CHECKING

if TYPE_CHECKING:
    from .capture import CaptureHandle
    from .native_session import NativeSession

from ._interrupt import Event, Guard, Monitor, start_thread
from .adapters import Transport, SerialTransport, SimulatorTransport
from .config import ClientConfig
from .errors import ConfigurationError, ConnectionError, InvalidStateError, SampleTimeout, ShutdownError
from ._sample_snapshot import _SampleSnapshot, _QueuedSample
from .sdk_models import Sample, DeviceInfo, SessionStatus, Metrics, DiagnosticResult
from .observability import ObservationStore, QueueObservation, ObservabilitySnapshot, EventSubscription


def _duration(value: float) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError("timeout must be positive and finite")
    return value


class SampleBuffer:
    """Drop new samples on saturation; preserve queued order and count loss."""
    def __init__(self, capacity: int, generation: int = 0, observations=None):
        if type(capacity) is not int or not 1 <= capacity <= 65536:
            raise ValueError("sample capacity must be an integer in 1..65536")
        self._capacity = capacity
        self._rows = deque()
        self._condition = Monitor()
        self._closed = False
        self.dropped = 0
        self.discarded = 0
        self.refused = 0  # Published after the buffer closed: in no other count.
        self._generation = generation
        self._observations = observations
        self._high_water = self._offered = 0
        self._capture: CaptureHandle | None = None

    @property
    def delivered(self) -> int:
        """Samples taken by readers. Derived, so an interrupted read cannot unbalance the counts."""
        return self._offered - self.dropped - self.discarded - len(self._rows)

    def publish(self, state, row, histories, source_kind):
        """Returns when the capture admitted the sample (T3), or None if none did."""
        accepted_ns = None
        # Consistent lock order: buffer Condition -> State.lock.
        # State.add completes before push; no transport or user code runs here.
        with self._condition:
            if self._closed:
                self.refused += 1
                return None
            state.add(row, histories)
            if self._observations is not None:
                self._observations.increment("samples_accepted")
            capture = self._capture
            if capture is not None:
                # Fixed internal bounded admission only: no IO, joins or user callbacks.
                # Lock order is buffer -> capture; capture never acquires buffer.
                try:
                    snapshot = capture._snapshot(row, source_kind, self._generation)
                except MemoryError:
                    snapshot = None
                if snapshot is not None:
                    row = snapshot
                if capture._offer_sample(row, source_kind, self._generation):
                    accepted_ns = time.perf_counter_ns()
            self.push(row, source_kind)
        return accepted_ns

    def snapshot(self, state):
        with self._condition:
            with state.lock:
                return Metrics(state.total, len(self._rows), self.dropped,
                               state.requests, sum(state.errors.values()),
                               max(0, state.connections - 1),
                               self.delivered, self.discarded)

    def push(self, row, source_kind=None):
        with self._condition:
            if self._closed:
                return
            self._offered += 1
            if len(self._rows) == self._capacity:
                self.dropped += 1
                if self._observations is not None:
                    # One transition event per generation; sample loss is a counter,
                    # not an unbounded per-frame event stream.
                    if self.dropped == 1:
                        self._observations.event("queue_overflow", component="session",
                                                 severity="warning", reason="overflow")
            else:
                if type(row) is _SampleSnapshot:
                    detached = _QueuedSample(row, time.monotonic_ns()
                                             if self._observations is not None else None)
                else:
                    detached = row.copy()
                    detached["_generation"] = self._generation
                    if source_kind is not None:
                        detached["_source_kind"] = source_kind
                    if self._observations is not None:
                        detached["_queued_ns"] = time.monotonic_ns()
                self._rows.append(detached)
                self._high_water = max(self._high_water, len(self._rows))
                self._condition.notify_all()  # One reader may wait for more rows than another.

    def get(self, timeout: float):
        deadline = time.monotonic() + _duration(timeout)
        with self._condition:
            if not self._condition.wait_for(lambda: self._rows or self._closed, deadline - time.monotonic()):
                raise SampleTimeout("No sample before deadline")
            if not self._rows:
                return None
            row = self._rows.popleft()
            if self._observations is not None:
                self._observations.increment("samples_delivered")
                self._observations.timing("queue_residence", time.monotonic_ns() - row["_queued_ns"])
            return row

    def get_many(self, most, least, timeout):
        """Up to most rows after waiting up to timeout for least; [] if none came by then."""
        deadline = time.monotonic() + timeout
        with self._condition:
            self._condition.wait_for(lambda: len(self._rows) >= least or self._closed,
                                     deadline - time.monotonic())
            rows = [self._rows.popleft() for _ in range(min(most, len(self._rows)))]
            if not rows and self._closed:
                raise InvalidStateError("Session stream ended")
            if self._observations is not None and rows:
                now = time.monotonic_ns()
                self._observations.increment("samples_delivered", len(rows))
                for row in rows:
                    self._observations.timing("queue_residence", now - row["_queued_ns"])
            if self._rows:
                self._condition.notify_all()
            return rows

    def observation(self, state):
        """Coherent sample dispositions; the separate transport snapshot may lag."""
        with self._condition:
            metrics = self.snapshot(state)
            queue = QueueObservation(self._capacity, len(self._rows), self._high_water,
                                     self._offered, self.delivered, self.dropped, self.discarded)
            return metrics, queue

    def close(self):
        with self._condition:
            self._closed = True
            self.discarded += len(self._rows)
            self._rows.clear()
            self._condition.notify_all()

    def counts(self):
        with self._condition:
            return len(self._rows), self.dropped


class Client:
    """One owned worker generation; no HTTP server or process signal handlers.

    open returns after verified negotiation. close waits at most its timeout.
    Extensions are trusted local code and must honor the Transport contract.
    A worker or output consumer still alive prevents a new generation.

    engine is "python" (the default) or "native": the C++20 runtime then runs the whole
    session. It is chosen once, for every session of this client. ConfigurationError says
    why a configuration or this machine cannot use "native"; there is no fallback. This is
    not the native parser ("data plane") or the capture engine, which have their own choice.
    """
    def __init__(self, config: ClientConfig | None = None, *,
                 transport_factory: Callable[[], Transport] | None = None,
                 sample_capacity: int = 256, engine: str = "python"):
        self.config = config if config is not None else ClientConfig()
        if not isinstance(self.config, ClientConfig):
            raise TypeError("config must be ClientConfig")
        SampleBuffer(sample_capacity)
        if type(engine) is not str or engine not in ("python", "native"):
            raise ConfigurationError("engine must be python or native")
        self._native: NativeSession | None = None
        if engine == "native":
            from . import native_session
            self._native = native_session.NativeSession(self.config, sample_capacity, transport_factory)
        self._capacity = sample_capacity
        self._factory = transport_factory
        self._lock = Guard()
        self._close_gate = Guard()
        self._capture_gate = Guard()
        self._created: list = []  # What the last start_capture created, even if interrupted.
        self._abandoned = None  # A capture that start_capture had finished and then did not return.
        self._capture: CaptureHandle | None = None
        self._phase = "closed"
        self._generation = 0
        self._worker = None
        self._state = None
        self._buffer = None
        self._directory = None
        self._stop = Event()
        self._startup_done = Event()
        self._startup_done.set()
        self._failure = None
        self._cleanup_errors = []
        self._observations = ObservationStore(str(uuid.uuid4()), 0)

    @property
    def engine(self) -> str:
        """The engine that runs the sessions of this client: "python" or "native"."""
        return "python" if self._native is None else "native"

    def _alive(self):
        worker = self._worker
        return (self._capture is not None and self._capture.status().writer_alive) or (worker is not None and (
            worker.is_alive() or
            (worker.output_thread is not None and worker.output_thread.is_alive()) or
            bool(worker.pending_cleanup) or not worker.outputs_closed))

    def open(self, timeout: float = 5) -> "Client":
        _duration(timeout)
        if self._native is not None:
            self._native.open(timeout)
            return self
        begun = False
        failure: BaseException | None = None
        try:
            startup_done = Event()
            try:
                with self._lock:
                    if self._phase != "closed" or self._alive():
                        raise InvalidStateError("Previous session generation is still active")
                    generation = self._generation + 1
                    observations = ObservationStore(str(uuid.uuid4()), generation)
                    observations.event("session_starting", reason="opening")
                    stop, previous = Event(), self._observations
                    # No call from here to the last assignment: Ctrl-C finds the old state or the new one.
                    self._worker = self._state = self._buffer = self._failure = None
                    self._cleanup_errors = []
                    self._stop, self._startup_done = stop, startup_done
                    self._observations, self._generation, self._phase = observations, generation, "opening"
                    begun = True
                    previous.close()
                worker = self._start_worker(generation, observations, stop)
            except BaseException as error:
                failure = error
                raise
            finally:
                # This event belongs to the initiating generation, never its successor.
                startup_done._flag = True  # Not a call, so Ctrl-C cannot come first: close waits for it.
                startup_done.set()
            if not self._negotiated(worker, stop, time.monotonic() + timeout):
                failure = worker.failure
                raise ConnectionError("Connection negotiation failed or timed out") from failure
            with self._lock:
                if (self._generation == generation and self._worker is worker
                        and self._phase == "opening" and not stop.is_set()):
                    self._phase = "open"
                    observations.event("session_active", reason="negotiated")
                    return self
            raise ConnectionError("Startup cancelled")
        except BaseException as error:
            if begun:
                self._record_open_error(generation, failure if isinstance(error, Exception) else error)
                try:
                    self._close_generation(generation)
                except Exception as cleanup:
                    self._record_open_error(generation, cleanup, cleanup=True)
            raise

    @staticmethod
    def _negotiated(worker, stop, deadline):
        while not worker.ready.wait(min(.02, max(0, deadline - time.monotonic()))):
            if not worker.is_alive() or stop.is_set() or time.monotonic() >= deadline:
                return False
        return True

    def _start_worker(self, generation, observations, stop):
        from .app import RunConfig
        from .engine import State
        from .transport import SerialWorker
        directory = tempfile.TemporaryDirectory(prefix="pulsebridge-sdk-")
        with self._lock:
            self._directory = directory
        config = self.config
        args = RunConfig(
            port=config.port, profile=config.profile, baud=config.baud,
            rate=config.rate, warmup_rate=config.warmup_rate,
            threshold=config.threshold, timeout=config.timeout,
            boot_wait=config.boot_wait, board_profile=config.board_profile,
            protocol="3", history=None, device_seed=0, log="off",
            quiet=True, target_us=9000, terminal="tape",
            run_dir=Path(directory.name))
        assert config.rate is not None
        state = State(config.rate, config.threshold)
        buffer = SampleBuffer(self._capacity, generation, observations)
        worker = SerialWorker(state, args, stop)
        worker.observations = observations
        with self._lock:
            self._state, self._buffer, self._worker = state, buffer, worker
        worker.sample_buffer = buffer
        worker.adapter_factory = self._factory or (
            (lambda: SimulatorTransport(config.board_profile, config.timeout))
            if config.backend == "simulator" else
            (lambda: SerialTransport(config.port, config.timeout)))
        if stop.is_set():
            worker.close_outputs()
            raise ConnectionError("Startup cancelled")
        start_thread(worker)
        return worker

    def _record_open_error(self, generation, error, *, cleanup=False):
        text = str(error) if cleanup else None
        with self._lock:
            if self._generation != generation:
                return
            if cleanup:
                self._cleanup_errors.append(text)
            else:
                self._failure = error

    def close(self, timeout: float = 5) -> None:
        _duration(timeout)
        if self._native is not None:
            self._native.close(timeout)
            return
        with self._lock:
            generation = self._generation
        self._close_generation(generation, timeout)

    def _close_generation(self, generation, timeout: float = 5) -> None:
        _duration(timeout)
        deadline = time.monotonic() + timeout
        with self._lock:
            # Check ownership and cancel under the same lock. A stale rollback
            # must never capture and cancel a replacement generation.
            if self._generation != generation:
                return
            if self._phase == "closed" and not self._alive():
                self._observations.close()
                return
            was_closing = self._phase == "closing"
            self._phase = "closing"
            if not was_closing:
                self._observations.event("session_stopping", reason="cancelled")
            self._stop.set()
            worker = self._worker
        if worker is not None and threading.current_thread() in (worker, worker.output_thread):
            raise ShutdownError("Owner thread requested cancellation; external close required")
        # Each gate is taken inside the try that releases it: Ctrl-C can follow the acquire at once.
        try:
            if not self._close_gate.acquire(timeout=max(0, deadline - time.monotonic())):
                raise ShutdownError("Another close is still in progress")
            with self._lock:
                if generation != self._generation or self._phase == "closed":
                    return
            try:
                if not self._capture_gate.acquire(timeout=max(0, deadline - time.monotonic())):
                    raise ShutdownError("Capture startup is still in progress")
                capture = self._created[-1] if self._created else self._capture
                if capture is not None:
                    result = capture.stop(timeout=max(0, deadline - time.monotonic()), cancel=True)
                    if result.writer_alive:
                        raise ShutdownError("Capture writer remains active; restart prohibited")
            finally:
                try:
                    self._capture_gate.release()
                except RuntimeError:
                    pass  # Not acquired.
            if not self._startup_done.wait(max(0, deadline - time.monotonic())):
                raise ShutdownError("Startup extension has not returned")
            worker = self._worker
            if worker is not None:
                if worker.ident is not None:
                    worker.join(max(0, deadline - time.monotonic()))
                else:
                    try:
                        worker.close_outputs()
                    except Exception as cleanup:
                        self._cleanup_errors.append(str(cleanup))
            if worker is not None and not worker.is_alive() and (
                    worker.output_thread is None or not worker.output_thread.is_alive()):
                for resource in list(worker.pending_cleanup):
                    try:
                        resource.close()
                    except Exception as cleanup:
                        self._cleanup_errors.append(str(cleanup))
                    else:
                        worker.pending_cleanup.remove(resource)
                if not worker.outputs_closed:
                    try:
                        worker.close_outputs()
                    except Exception as cleanup:
                        self._cleanup_errors.append(str(cleanup))
            if self._alive():
                raise ShutdownError("Worker resources remain active; restart prohibited")
            if self._buffer is not None:
                self._buffer.close()
            if worker is not None:
                if self._failure is None:
                    self._failure = worker.failure
                self._cleanup_errors.extend(str(x) for x in worker.cleanup_errors)
            if self._directory is not None:
                try:
                    self._directory.cleanup()
                    self._directory = None
                except OSError as error:
                    self._cleanup_errors.append(str(error))
                    raise ShutdownError("Output directory cleanup incomplete") from error
            with self._lock:
                self._phase = "closed"
                self._observations.event("session_stopped", reason="closed")
                self._observations.close()
        finally:
            try:
                self._close_gate.release()
            except RuntimeError:
                pass  # Not acquired.

    def __enter__(self) -> "Client":
        return self.open()

    def __exit__(self, exc_type, exc, traceback) -> bool:
        try:
            self.close()
        except Exception as cleanup:
            self._cleanup_errors.append(str(cleanup))
            if exc is None:
                raise
        return False

    @property
    def failure(self) -> BaseException | None:
        if self._native is not None:
            return self._native.failure
        with self._lock:
            failure, worker = self._failure, self._worker
        return failure or (worker.failure if worker else None)

    @property
    def status(self) -> SessionStatus:
        if self._native is not None:
            return self._native.status(tuple(self._cleanup_errors))
        with self._lock:
            phase, generation, worker = self._phase, self._generation, self._worker
            failure, cleanup_errors = self._failure, tuple(self._cleanup_errors)
        connected = bool(worker is not None and worker.ready.is_set() and worker.is_alive())
        error = failure or (worker.failure if worker else None)
        return SessionStatus(phase, generation, connected,
                             str(error) if error else None, cleanup_errors)

    def read_sample(self, timeout: float = 1) -> Sample:
        _duration(timeout)
        if self._native is not None:
            rows = self._native.read(1, 1, timeout)
            if not rows:
                raise SampleTimeout("No sample before deadline")
            return rows[0]
        with self._lock:
            if self._phase != "open":
                raise InvalidStateError("Session is not open")
            buffer, state = self._buffer, self._state
        assert buffer is not None and state is not None
        row = buffer.get(timeout)
        if row is None:
            raise InvalidStateError("Session stream ended")
        return Sample.from_row(row, row["_source_kind"], row["_generation"])

    def read_samples(self, max_count: int = 64, timeout: float = 1, *, min_count: int = 1) -> list[Sample]:
        """1 to max_count samples in order, waiting up to timeout for min_count of them.

        At the deadline it returns the samples that came, or raises SampleTimeout if none did.
        If the session ends first it returns the rest, then raises InvalidStateError. A larger
        min_count costs latency: the first sample waits for the last one. timeout 0 never waits.
        """
        if type(max_count) is not int or not 1 <= max_count <= 65536:
            raise ValueError("max_count must be an integer in 1..65536")
        if type(min_count) is not int or not 1 <= min_count <= max_count or min_count > self._capacity:
            raise ValueError("min_count must be an integer in 1..max_count, at most the sample capacity")
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout < 0:
            raise ValueError("timeout must be nonnegative and finite")
        if self._native is not None:
            samples = self._native.read(min(max_count, self._capacity), min_count, timeout)
        else:
            with self._lock:
                if self._phase != "open":
                    raise InvalidStateError("Session is not open")
                buffer = self._buffer
            assert buffer is not None
            samples = [Sample.from_row(row, row["_source_kind"], row["_generation"])
                       for row in buffer.get_many(max_count, min_count, timeout)]
        if not samples:
            raise SampleTimeout("No sample before deadline")
        return samples

    def samples(self, timeout: float = 1) -> Iterator[Sample]:
        # A native read checks the state itself; asking for it costs as much as the read.
        while self._native is not None or self.status.state == "open":
            try:
                yield self.read_sample(timeout)
            except InvalidStateError:
                return

    def metrics(self) -> Metrics:
        if self._native is not None:
            return self._native.metrics()
        with self._lock:
            state, buffer = self._state, self._buffer
        if state is None or buffer is None:
            return Metrics(0, 0, 0, 0, 0, 0)
        return buffer.snapshot(state)

    def observability(self) -> ObservabilitySnapshot:
        """Detached generation snapshot; sample counters cohere, transport timing may skew.

        A concurrent restart may return the captured old generation, never a mixture
        of its counters and a replacement's sample state. No observer callbacks run.
        """
        if self._native is not None:
            return self._native.observability()
        with self._lock:
            observations, phase = self._observations, self._phase
            state, buffer, worker = self._state, self._buffer, self._worker
            failure = self._failure
        if state is None or buffer is None:
            metrics = Metrics(0, 0, 0, 0, 0, 0)
            queue = QueueObservation(self._capacity, 0, 0, 0, 0, 0, 0)
            source = "custom" if self._factory else (
                "software_fixture" if self.config.backend == "simulator" else "physical_usb")
        else:
            metrics, queue = buffer.observation(state)
            source = (worker.observed_source_kind if worker is not None else None) or (
                "custom" if self._factory else "software_fixture" if self.config.backend == "simulator" else "physical_usb")
        alive = worker is not None and worker.is_alive()
        connected = bool(worker is not None and alive and worker.ready.is_set())
        link, age_ns, timeouts = "UNKNOWN", None, 0
        if state is not None:
            with state.lock:
                link = state.link if state.link in ("DISCONNECTED", "CONNECTING", "CONNECTED", "NO VALID DATA", "HARDWARE DISCONNECTED") else "UNKNOWN"
                age_ns = max(0, int((time.monotonic() - state.last_mono) * 1_000_000_000)) if state.last_mono is not None else None
                stale = state.stale_seconds
                timeouts = state.errors.get("timeouts", 0)
        else:
            stale = 0
        if failure is not None or (worker is not None and worker.failure is not None):
            health = "failed"
        elif phase != "open":
            health = {"closed": "stopped", "opening": "starting", "closing": "stopping"}[phase]
        elif not connected:
            health = "reconnecting"
        elif link == "NO VALID DATA" or (age_ns is not None and age_ns > stale * 1_000_000_000):
            health = "degraded"
        else:
            health = "active"
        return observations.snapshot(lifecycle=phase, source_kind=source,
                                     metrics=metrics, queue=queue, health=health,
                                     health_evidence={"connected": connected, "worker_alive": alive,
                                                      "last_activity_age_ns": age_ns, "link": link,
                                                      "timeouts": timeouts})

    def _runtime_snapshot(self, timing=True) -> dict:
        """Internal diagnostic snapshot, version 1 (V8.5 A5). The A6 API will fix a public form.

        Each part is coherent in itself and has its own lock, held for a bounded copy: no part
        waits for a link, a disk or another reader. The parts are read one after the other, so
        a later one may include a sample that an earlier one does not. session_id, generation,
        epoch and snapshot_ns tell an old snapshot from a current one.

        With timing=False the time distributions stay None: they are the larger part of the work,
        and a caller that shows only counters does not need them.
        """
        if self._native is not None:
            return self._native.snapshot(timing)
        from .runtime_observation import SNAPSHOT_VERSION
        with self._lock:
            state, buffer, worker = self._state, self._buffer, self._worker
            capture, generation, phase = self._capture, self._generation, self._phase
            session_id, failure = self._observations._session_id, self._failure
        result: dict = dict(version=SNAPSHOT_VERSION, session_id=session_id, generation=generation, phase=phase,
                      clock="monotonic", failure=None if failure is None else type(failure).__name__,
                      connected=bool(worker is not None and worker.is_alive() and worker.ready.is_set()),
                      last_sample_age_ns=None, last_error=None, data_plane=None, queue=None, epochs=None,
                      timing=None, partial_bytes=None, capture=None)
        if state is not None:
            with state.lock:
                last = state.last_mono
                result["last_error"] = None if state.last_error == "None" else state.last_error
                result["data_plane"] = state.data_plane
            if last is not None:
                result["last_sample_age_ns"] = max(0, int((time.monotonic() - last) * 1e9))
        if buffer is not None:
            with buffer._condition:
                oldest = buffer._rows[0]["_queued_ns"] if buffer._rows and buffer._observations is not None else None
                result["queue"] = dict(capacity=buffer._capacity, queued=len(buffer._rows),
                                       high_water=buffer._high_water, offered=buffer._offered,
                                       delivered=buffer.delivered, dropped=buffer.dropped,
                                       discarded=buffer.discarded, refused=buffer.refused,
                                       oldest_age_ns=None if oldest is None else max(0, time.monotonic_ns() - oldest))
        if worker is not None:
            if worker.epochs is not None and worker.stage_times is not None:
                result["epochs"] = worker.epochs.snapshot()
                result["timing"] = worker.stage_times.snapshot() if timing else None
            result["partial_bytes"] = worker.partial_bytes if worker.data_plane == "python" else None
        if capture is not None and capture.generation == generation:
            status = capture.status()
            result["capture"] = dict(engine=capture.engine, engine_fallback=capture.engine_fallback,
                                     state=status.state, primary_error=status.primary_error,
                                     shutdown_error=status.shutdown_error, cleanup_error=status.cleanup_error,
                                     progress=capture.progress(),
                                     stage_timing=capture.stage_timing() if timing else None,
                                     wake=capture.wake_counters() if timing else None)
        result["snapshot_ns"] = time.monotonic_ns()
        return result

    def start_capture(self, path, *, config=None, engine='auto'):
        """Start one bounded decoded capture without consuming application samples.

        A trusted-local filesystem path is explicit and exclusively created.
        Failure to capture never becomes a transport failure. A live old writer
        must terminate before replacement or acquisition restart.

        engine is "auto", "python" or "native". "auto" uses the native engine when
        it is installed and compatible, else the Python one; the handle's engine and
        engine_fallback say which and why. "native" raises CaptureError instead of
        falling back. Both write the same format with the same accounting. A client with
        engine="native" writes its captures in the session runtime and refuses "python".
        """
        if self._native is not None:
            return self._native.start_capture(path, config, engine)
        from .capture_selection import open_capture
        created: list = []
        try:
            with self._capture_gate:
                with self._lock:
                    if self._phase != "open":
                        raise InvalidStateError("Capture requires an open session")
                    abandoned = self._created[-1] if self._created else self._capture
                    if abandoned is self._capture and abandoned is not self._abandoned:
                        abandoned = None
                    if abandoned is None and self._capture is not None and self._capture.status().writer_alive:
                        raise InvalidStateError("Previous capture writer remains active")
                    generation = self._generation
                    session_id = self._observations._session_id
                    buffer = self._buffer
                if abandoned is not None and abandoned.stop(timeout=1, cancel=True).writer_alive:
                    raise InvalidStateError("Previous capture writer remains active")
                self._created = created
                capture = open_capture(path, session_id=session_id, generation=generation, config=config,
                                       engine=engine, created=created)
                with self._lock:
                    stale = self._phase != "open" or self._generation != generation
                    # Retain ownership even if close overtook filesystem startup.
                    # A timed-out cleanup must still prohibit restart.
                    self._capture = capture
                    if not stale:
                        assert buffer is not None
                        with buffer._condition:
                            buffer._capture = capture
                if stale:
                    capture.stop(cancel=True)
                    raise InvalidStateError("Session stopped during capture startup")
                return capture
        except BaseException:
            # Ctrl-C can arrive when the writer already runs. Without its handle nobody
            # could stop it, so it ends here, or in the next call if Ctrl-C comes again.
            # Nothing may come before this assignment, which no signal interrupts.
            if created:
                self._abandoned = created[-1]
                created[-1]._request_stop(True)
            raise

    def events(self, *, capacity: int = 256) -> EventSubscription:
        """Subscribe to bounded recent history and future events of this generation.

        Pull delivery never invokes user code in acquisition. Close the returned
        subscription to release its bounded slot; restart does not reattach it.
        """
        if self._native is not None:
            return self._native.events(capacity)
        with self._lock:
            observations = self._observations
        return observations.subscribe(capacity)

    def diagnostics(self) -> DiagnosticResult:
        status = self.status
        return DiagnosticResult(status.connected and status.fatal_error is None,
                                {"state": status.state, "generation": status.generation,
                                 "fatal_error": status.fatal_error,
                                 "cleanup_errors": status.cleanup_errors})

    def capabilities(self) -> DiagnosticResult:
        from .protocol import PROFILES
        if self._native is not None:
            return DiagnosticResult(True, {"protocol_version": 3,
                                          "profiles": tuple(name for name in PROFILES if name != "compat"),
                                          "backend": self.config.backend, "payload_source": "SYNTHETIC",
                                          "engine": self.engine, "native_capabilities": self._native.capabilities()})
        return DiagnosticResult(True, {"protocol_version": 3,
                                      "profiles": tuple(PROFILES),
                                      "backend": self.config.backend,
                                      "payload_source": "SYNTHETIC"})

    @staticmethod
    def devices() -> tuple[DeviceInfo, ...]:
        from .transport import ports
        return tuple(DeviceInfo(x["device"], x["description"], x["hwid"]) for x in ports())
