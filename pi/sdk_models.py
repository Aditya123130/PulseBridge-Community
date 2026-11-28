"""Immutable public values detached from acquisition state.

Payload source describes generated content; source_kind describes the physical,
software-fixture or trusted custom connection that delivered it.
"""
from collections.abc import Mapping
from dataclasses import dataclass
import math
from types import MappingProxyType
from typing import cast


_SOURCE_KINDS = ("physical_usb", "software_fixture", "custom")


def _source_kind(value: str) -> None:
    if value not in _SOURCE_KINDS:
        raise ValueError("source_kind must be physical_usb, software_fixture or custom")


def _freeze(value: object, active: set[int]) -> object:
    """Copy JSON-like structures, reject cycles and unsupported live objects."""
    if value is None or type(value) in (str, bool, int):
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError("diagnostic numbers must be finite")
        return value
    if not isinstance(value, (Mapping, list, tuple)):
        raise TypeError("diagnostic values must be JSON-like data")
    identity = id(value)
    if identity in active:
        raise ValueError("diagnostic values cannot contain cycles")
    active.add(identity)
    try:
        if isinstance(value, Mapping):
            result = {}
            for key, item in value.items():
                if type(key) is not str:
                    raise TypeError("diagnostic keys must be strings")
                result[key] = _freeze(item, active)
            return MappingProxyType(result)
        return tuple(_freeze(item, active) for item in value)
    finally:
        active.remove(identity)


@dataclass(frozen=True)
class Sample:
    """One accepted Protocol 3 observation. Timing units are host nanoseconds/us."""
    index: int
    request_id: int
    sequence: int
    boot_id: str
    symbol: str
    movement_pct: float
    source: str
    source_kind: str
    latency_us: float
    request_started_ns: int
    received_ns: int
    classified_ns: int
    nonce: int
    generation: int = 0

    def __post_init__(self) -> None:
        _source_kind(self.source_kind)
        for name in ("index", "request_id", "sequence", "request_started_ns",
                     "received_ns", "classified_ns", "nonce", "generation"):
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                raise ValueError(f"{name} must be a nonnegative integer")
        for name in ("nonce", "request_id", "sequence"):
            if getattr(self, name) > 0xFFFFFFFF:
                raise ValueError(f"{name} must be uint32")
        if not self.request_started_ns <= self.received_ns <= self.classified_ns:
            raise ValueError("Sample timestamps must be monotonic")
        for name in ("boot_id", "symbol", "source"):
            if type(getattr(self, name)) is not str:
                raise TypeError(f"{name} must be a string")
        for name in ("movement_pct", "latency_us"):
            value = getattr(self, name)
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError(f"{name} must be finite")
        if self.latency_us < 0:
            raise ValueError("latency_us must be nonnegative")

    @classmethod
    def from_row(cls, row: Mapping[str, object], source_kind: str,
                 generation: int = 0) -> "Sample":
        """Copy required fields only; malformed rows fail rather than fabricate data."""
        # Runtime checks in __post_init__ validate these untrusted row values.
        return cls(
            index=cast(int, row["index"]),
            nonce=cast(int, row["nonce"]),
            generation=generation,
            request_id=cast(int, row["request_id"]),
            sequence=cast(int, row["sequence"]),
            boot_id=cast(str, row["boot_id"]),
            symbol=cast(str, row["symbol"]),
            movement_pct=cast(float, row["movement_pct"]),
            source=cast(str, row["source"]),
            source_kind=source_kind,
            latency_us=cast(float, row["latency_us"]),
            request_started_ns=cast(int, row["request_started_ns"]),
            received_ns=cast(int, row["received_ns"]),
            classified_ns=cast(int, row["classified_ns"]),
        )


@dataclass(frozen=True)
class DeviceInfo:
    """Serial discovery information; discovery alone does not prove a device identity."""
    port: str
    description: str = ""
    hwid: str = ""
    source_kind: str = "physical_usb"

    def __post_init__(self) -> None:
        _source_kind(self.source_kind)
        for name in ("port", "description", "hwid"):
            if type(getattr(self, name)) is not str:
                raise TypeError(f"{name} must be a string")


@dataclass(frozen=True)
class SessionStatus:
    """Detached lifecycle state; exception text is separate from cleanup errors."""
    state: str
    generation: int
    connected: bool
    fatal_error: str | None = None
    cleanup_errors: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if type(self.state) is not str or type(self.connected) is not bool:
            raise TypeError("state must be a string and connected must be a bool")
        if type(self.generation) is not int or self.generation < 0:
            raise ValueError("generation must be a nonnegative integer")
        if self.fatal_error is not None and type(self.fatal_error) is not str:
            raise TypeError("fatal_error must be a string or None")
        if not isinstance(self.cleanup_errors, (list, tuple)):
            raise TypeError("cleanup_errors must be a list or tuple of strings")
        if any(type(error) is not str for error in self.cleanup_errors):
            raise TypeError("cleanup_errors must contain strings")
        object.__setattr__(self, "cleanup_errors", tuple(self.cleanup_errors))


@dataclass(frozen=True)
class Metrics:
    """Cumulative accepted/dropped counters and current bounded handoff occupancy."""
    accepted: int
    queued: int
    dropped: int
    requests: int
    errors: int
    reconnects: int
    delivered: int = 0
    discarded: int = 0

    def __post_init__(self) -> None:
        for name in ("accepted", "queued", "dropped", "requests", "errors", "reconnects",
                     "delivered", "discarded"):
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                raise ValueError(f"{name} must be a nonnegative integer")


@dataclass(frozen=True)
class DiagnosticResult:
    """Detached diagnostic data; nested maps/lists become immutable maps/tuples."""
    ok: bool
    details: Mapping[str, object]

    def __post_init__(self) -> None:
        if type(self.ok) is not bool:
            raise TypeError("ok must be a bool")
        if not isinstance(self.details, Mapping):
            raise TypeError("diagnostic details must be a mapping")
        object.__setattr__(self, "details",
                           cast(Mapping[str, object], _freeze(self.details, set())))
