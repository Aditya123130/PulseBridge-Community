"""Bounded, explicit raw trace recording. Never a source of signal data."""
from collections.abc import Mapping
import json
from pathlib import Path
import queue
import threading


if __package__:
    from .models import RecordingTelemetry
else:
    from models import RecordingTelemetry


class TraceRecorder:
    def __init__(self, path: str | Path, capacity: int = 4096):
        if not isinstance(capacity, int) or isinstance(capacity, bool) or capacity < 1:
            raise ValueError("capacity must be positive")
        self.path = Path(path)
        self._file = self.path.open("x", encoding="utf-8")
        self._queue: queue.Queue[str] = queue.Queue(capacity)
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._closed = False
        self._written = self._dropped = 0
        self._error: str | None = None
        self._cleanup_error: str | None = None
        self._shutdown_error: str | None = None
        self._thread = threading.Thread(target=self._consume, name="raw-trace-writer", daemon=True)
        try:
            self._thread.start()
        except Exception:
            self._file.close()
            raise

    def add(self, row: Mapping[str, object]) -> bool:
        # Serialize before enqueue: callers retain ownership and may reuse rows.
        data = json.dumps(row, allow_nan=False, separators=(",", ":"))
        with self._lock:
            if self._closed or self._error or len(data.encode("utf-8")) > 8192:
                self._dropped += 1
                return False
            try:
                self._queue.put_nowait(data)
            except queue.Full:
                self._dropped += 1
                return False
        return True

    def _write(self, data: str) -> None:
        self._file.write(data + "\n")
        self._file.flush()

    def _consume(self):
        try:
            while not self._done.is_set() or not self._queue.empty():
                try:
                    data = self._queue.get(timeout=.05)
                except queue.Empty:
                    continue
                try:
                    if self._error is None and self._shutdown_error is None:
                        self._write(data)
                        with self._lock:
                            self._written += 1
                    else:
                        with self._lock:
                            self._dropped += 1
                except (OSError, ValueError) as exc:
                    with self._lock:
                        self._error = str(exc)
                        self._dropped += 1
                finally:
                    self._queue.task_done()
        finally:
            try:
                self._file.close()
            except OSError as exc:
                with self._lock:
                    self._cleanup_error = str(exc)
                    if self._error is None:
                        self._error = str(exc)

    def close(self) -> None:
        with self._lock:
            self._closed = True
        self._done.set()
        self._thread.join(5)
        if self._thread.is_alive():
            with self._lock:
                if self._shutdown_error is None:
                    self._shutdown_error = (
                        "Trace writer did not drain within 5 seconds"
                        if self._queue.unfinished_tasks else
                        "Trace writer cleanup did not finish within 5 seconds"
                    )

    def telemetry(self) -> RecordingTelemetry:
        with self._lock:
            return RecordingTelemetry(written=self._written, dropped=self._dropped,
                        pending=self._queue.unfinished_tasks, error=self._error if self._error is not None else self._shutdown_error,
                        cleanup_error=self._cleanup_error,
                        shutdown_error=self._shutdown_error, writer_alive=self._thread.is_alive(),
                        closed=self._closed, capacity=self._queue.maxsize, max_record_bytes=8192)
