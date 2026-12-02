"""Bounded byte transports for the existing acquisition engine.

Implementations are trusted local Python code. They must honor deadlines and
cancellation; Python cannot forcibly terminate a noncompliant extension.
"""
import select
import threading
import time
from typing import Callable, Protocol, runtime_checkable


@runtime_checkable
class Transport(Protocol):
    source_kind: str

    def open(self, stop: threading.Event) -> None: ...
    def read(self, maximum: int, timeout: float, stop: threading.Event) -> bytes:
        """Return up to maximum bytes; empty means timeout, raise OSError on EOF."""
        ...
    def write(self, data: bytes, timeout: float, stop: threading.Event) -> int: ...
    def configure(self, baud: int) -> None: ...
    def reset_input(self) -> None: ...
    def close(self) -> None: ...


def write_all(link: Transport, data: bytes, timeout: float, stop: threading.Event, *,
              _observe_write: Callable[[int], None] | None = None) -> int:
    """Complete a bounded write or raise; never silently truncate a frame."""
    deadline = time.monotonic() + timeout
    offset = 0
    while offset < len(data):
        if stop.is_set():
            raise InterruptedError("Transport cancelled")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Transport write timed out")
        count = link.write(data[offset:], remaining, stop)
        if type(count) is not int or not 0 < count <= len(data) - offset:
            raise OSError("Transport write made invalid progress")
        if _observe_write is not None:
            _observe_write(count)
        offset += count
    return offset


class SerialTransport:
    source_kind = "physical_usb"

    def __init__(self, port: str, timeout: float = .25):
        self.port = port
        self.timeout = timeout
        self._connection = None
        self.cleanup_errors = []

    def open(self, stop: threading.Event) -> None:
        if self._connection is not None:
            raise OSError("Transport already open")
        if stop.is_set():
            raise InterruptedError("Transport cancelled")
        from .transport import choose_port, open_connection
        try:
            self._connection = open_connection(choose_port(self.port), self.timeout)
        except Exception as original:
            self.cleanup_errors.extend(getattr(original, "cleanup_errors", ()))
            pending = getattr(original, "pending_cleanup", ())
            if pending:
                self._connection = pending[0]
            raise

    def _link(self):
        if self._connection is None:
            raise OSError("Transport is closed")
        return self._connection

    def read(self, maximum: int, timeout: float, stop: threading.Event) -> bytes:
        link = self._link()
        deadline = time.monotonic() + timeout
        while not stop.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return b""
            if select.select([link.fileno()], [], [], min(.05, remaining))[0]:
                data = link.read(maximum)
                if not data:
                    raise OSError("Serial endpoint closed")
                return data
        raise InterruptedError("Transport cancelled")

    def write(self, data: bytes, timeout: float, stop: threading.Event) -> int:
        if stop.is_set():
            raise InterruptedError("Transport cancelled")
        link = self._link()
        link.write_timeout = timeout
        count = link.write(data)
        if count is None:
            raise OSError("Serial write returned no progress")
        return count

    def configure(self, baud: int) -> None:
        self._link().baudrate = baud

    def reset_input(self) -> None:
        self._link().reset_input_buffer()

    def close(self) -> None:
        link = self._connection
        if link is not None:
            link.close()
            self._connection = None


class SimulatorTransport(SerialTransport):
    source_kind = "software_fixture"

    def __init__(self, board_profile: int = 1, timeout: float = .25):
        super().__init__("auto", timeout)
        self.board_profile = board_profile
        self._fixture = None

    def open(self, stop: threading.Event) -> None:
        if self._fixture is not None:
            raise OSError("Transport already open")
        from .simulator import ProtocolSimulator
        self._fixture = ProtocolSimulator(threading.Event(), self.board_profile)
        try:
            self.port = self._fixture.start()
            super().open(stop)
        except BaseException:
            try:
                self.close()
            except Exception as cleanup:
                self.cleanup_errors.append(cleanup)
            raise

    def close(self) -> None:
        try:
            super().close()
        finally:
            if self._fixture is not None:
                self._fixture.close()
                self._fixture = None
