"""Synchronous SDK lifecycle over the existing acquisition worker."""
from collections import deque
import math
from pathlib import Path
import tempfile
import threading
import time
from typing import Callable, Iterator

from .adapters import Transport, SerialTransport, SimulatorTransport
from .config import ClientConfig
from .errors import ConnectionError, InvalidStateError, SampleTimeout, ShutdownError
from .sdk_models import Sample, DeviceInfo, SessionStatus, Metrics, DiagnosticResult


def _duration(value: float) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError("timeout must be positive and finite")
    return value


class SampleBuffer:
    """Drop new samples on saturation; preserve queued order and count loss."""
    def __init__(self, capacity: int, generation: int = 0):
        if type(capacity) is not int or not 1 <= capacity <= 65536:
            raise ValueError("sample capacity must be an integer in 1..65536")
        self._capacity = capacity
        self._rows = deque()
        self._condition = threading.Condition()
        self._closed = False
        self.dropped = 0
        self.delivered = 0
        self.discarded = 0
        self._generation = generation

    def publish(self, state, row, histories, source_kind):
        # Consistent lock order: buffer Condition -> State.lock.
        # State.add completes before push; no transport or user code runs here.
        with self._condition:
            if self._closed:
                return
            state.add(row, histories)
            self.push(row, source_kind)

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
            if len(self._rows) == self._capacity:
                self.dropped += 1
            else:
                detached = row.copy()
                detached["_generation"] = self._generation
                if source_kind is not None:
                    detached["_source_kind"] = source_kind
                self._rows.append(detached)
                self._condition.notify()

    def get(self, timeout: float):
        deadline = time.monotonic() + _duration(timeout)
        with self._condition:
            while not self._rows:
                if self._closed:
                    return None
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise SampleTimeout("No sample before deadline")
                self._condition.wait(remaining)
            self.delivered += 1
            return self._rows.popleft()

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
    """
    def __init__(self, config: ClientConfig | None = None, *,
                 transport_factory: Callable[[], Transport] | None = None,
                 sample_capacity: int = 256):
        self.config = config if config is not None else ClientConfig()
        if not isinstance(self.config, ClientConfig):
            raise TypeError("config must be ClientConfig")
        SampleBuffer(sample_capacity)
        self._capacity = sample_capacity
        self._factory = transport_factory
        self._lock = threading.Lock()
        self._close_gate = threading.Lock()
        self._phase = "closed"
        self._generation = 0
        self._worker = None
        self._state = None
        self._buffer = None
        self._directory = None
        self._stop = threading.Event()
        self._startup_done = threading.Event()
        self._startup_done.set()
        self._failure = None
        self._cleanup_errors = []

    def _alive(self):
        worker = self._worker
        return worker is not None and (
            worker.is_alive() or
            (worker.output_thread is not None and worker.output_thread.is_alive()) or
            bool(worker.pending_cleanup) or not worker.outputs_closed)

    def open(self, timeout: float = 5) -> "Client":
        _duration(timeout)
        with self._lock:
            if self._phase != "closed" or self._alive():
                raise InvalidStateError("Previous session generation is still active")
            self._phase = "opening"
            self._worker = None
            self._state = None
            self._buffer = None
            self._generation += 1
            self._failure = None
            self._cleanup_errors = []
            self._stop = stop = threading.Event()
            self._startup_done = startup_done = threading.Event()
            generation = self._generation
        startup_error = None
        try:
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
            buffer = SampleBuffer(self._capacity, generation)
            worker = SerialWorker(state, args, stop)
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
            worker.start()
        except BaseException as error:
            startup_error = error
            self._record_open_error(generation, error)
            raise
        finally:
            # This event belongs to the initiating generation, never its successor.
            startup_done.set()
            if startup_error is not None:
                try:
                    self._close_generation(generation)
                except Exception as cleanup:
                    self._record_open_error(generation, cleanup, cleanup=True)
        deadline = time.monotonic() + timeout
        while not worker.ready.wait(min(.02, max(0, deadline - time.monotonic()))):
            if not worker.is_alive() or stop.is_set() or time.monotonic() >= deadline:
                error = worker.failure
                self._record_open_error(generation, error)
                try:
                    self._close_generation(generation)
                except Exception as cleanup:
                    self._record_open_error(generation, cleanup, cleanup=True)
                raise ConnectionError("Connection negotiation failed or timed out") from error
        with self._lock:
            if (self._generation == generation and self._worker is worker
                    and self._phase == "opening" and not stop.is_set()):
                self._phase = "open"
                return self
        self._close_generation(generation)
        raise ConnectionError("Startup cancelled")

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
                return
            self._phase = "closing"
            self._stop.set()
            worker = self._worker
        if worker is not None and threading.current_thread() in (worker, worker.output_thread):
            raise ShutdownError("Owner thread requested cancellation; external close required")
        if not self._close_gate.acquire(timeout=max(0, deadline - time.monotonic())):
            raise ShutdownError("Another close is still in progress")
        try:
            with self._lock:
                if generation != self._generation or self._phase == "closed":
                    return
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
        finally:
            self._close_gate.release()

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
        with self._lock:
            failure, worker = self._failure, self._worker
        return failure or (worker.failure if worker else None)

    @property
    def status(self) -> SessionStatus:
        with self._lock:
            phase, generation, worker = self._phase, self._generation, self._worker
            failure, cleanup_errors = self._failure, tuple(self._cleanup_errors)
        connected = bool(worker is not None and worker.ready.is_set() and worker.is_alive())
        error = failure or (worker.failure if worker else None)
        return SessionStatus(phase, generation, connected,
                             str(error) if error else None, cleanup_errors)

    def read_sample(self, timeout: float = 1) -> Sample:
        _duration(timeout)
        with self._lock:
            if self._phase != "open":
                raise InvalidStateError("Session is not open")
            buffer, state = self._buffer, self._state
        assert buffer is not None and state is not None
        row = buffer.get(timeout)
        if row is None:
            raise InvalidStateError("Session stream ended")
        return Sample.from_row(row, row["_source_kind"], row["_generation"])

    def samples(self, timeout: float = 1) -> Iterator[Sample]:
        while self.status.state == "open":
            try:
                yield self.read_sample(timeout)
            except InvalidStateError:
                return

    def metrics(self) -> Metrics:
        with self._lock:
            state, buffer = self._state, self._buffer
        if state is None or buffer is None:
            return Metrics(0, 0, 0, 0, 0, 0)
        return buffer.snapshot(state)

    def diagnostics(self) -> DiagnosticResult:
        status = self.status
        return DiagnosticResult(status.connected and status.fatal_error is None,
                                {"state": status.state, "generation": status.generation,
                                 "fatal_error": status.fatal_error,
                                 "cleanup_errors": status.cleanup_errors})

    def capabilities(self) -> DiagnosticResult:
        from .protocol import PROFILES
        return DiagnosticResult(True, {"protocol_version": 3,
                                      "profiles": tuple(PROFILES),
                                      "backend": self.config.backend,
                                      "payload_source": "SYNTHETIC"})

    @staticmethod
    def devices() -> tuple[DeviceInfo, ...]:
        from .transport import ports
        return tuple(DeviceInfo(x["device"], x["description"], x["hwid"]) for x in ports())
