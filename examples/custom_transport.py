"""Trusted deterministic ASCII Protocol 3 transport without file descriptors.

This instructional adapter delivers small chunks and handles partial writes.
Its source is custom software, never physical hardware.
"""
from dataclasses import asdict
import json
import threading
import sys

from pulsebridge import Client, ClientConfig, PulseBridgeError
from pulsebridge.protocol import checked_fields, encode


class MockTransport:
    source_kind = "custom"

    def __init__(self):
        self.pending = bytearray()
        self.output = bytearray()
        self.closed = True
        self.nonce = None
        self.sequence = 0

    def open(self, stop: threading.Event) -> None:
        if stop.is_set():
            raise InterruptedError("Cancelled")
        if not self.closed:
            raise OSError("Already open")
        self.closed = False

    def configure(self, baud: int) -> None:
        if baud != 115200:
            raise OSError("Example supports only compat ASCII")

    def reset_input(self) -> None:
        self.output.clear()

    def write(self, data: bytes, timeout: float, stop: threading.Event) -> int:
        if self.closed or stop.is_set():
            raise OSError("Closed or cancelled")
        count = min(4, len(data))
        self.pending.extend(data[:count])
        while b"\n" in self.pending:
            line, _, remaining = self.pending.partition(b"\n")
            self.pending[:] = remaining
            if not line:
                continue
            fields = checked_fields(bytes(line))
            if fields[:2] == ["H", "3"]:
                self.nonce = fields[2]
                self.output.extend(encode(f"A,3,{self.nonce},A,115200,00000042,1"))
            elif fields[:2] == ["P", "3"]:
                self.sequence += 1
                self.output.extend(encode(
                    f"D,3,{self.nonce},{fields[3]},00000042,{self.sequence},100,0,25,1,0"))
        return count

    def read(self, maximum: int, timeout: float, stop: threading.Event) -> bytes:
        if stop.is_set():
            raise InterruptedError("Cancelled")
        if self.closed:
            raise OSError("Closed")
        if not self.output:
            stop.wait(min(timeout, .01))
            return b""
        count = min(maximum, 3, len(self.output))
        chunk = bytes(self.output[:count])
        del self.output[:count]
        return chunk

    def close(self) -> None:
        self.closed = True
        self.pending.clear()
        self.output.clear()


def main() -> int:
    adapter = MockTransport()
    try:
        with Client(ClientConfig(boot_wait=0), transport_factory=lambda: adapter) as client:
            sample = asdict(client.read_sample(timeout=2))
        print(json.dumps({"sample": sample, "closed": adapter.closed}))
        return 0
    except (PulseBridgeError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
