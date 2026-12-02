"""Version-one immutable logical replay values; no live acquisition identity."""
from dataclasses import dataclass, field
from .capture_models import ReaderLimits, CaptureRecord, _integer
from .errors import PulseBridgeError


class ReplayError(PulseBridgeError):
    """Invalid replay lifecycle or failed local replay operation."""


class ReplayTimeout(ReplayError, TimeoutError):
    """A finite control or output wait expired; ownership remains retained."""


@dataclass(frozen=True, slots=True)
class ReplayConfig:
    max_pending_records: int = 1024
    max_pending_bytes: int = 8 * 1024 * 1024
    max_records: int = 1_000_000
    max_logical_ns: int = (1 << 64) - 1
    reader_limits: ReaderLimits = field(default_factory=ReaderLimits)

    def __post_init__(self):
        for name, lower, upper in (
            ('max_pending_records', 1, 65536), ('max_pending_bytes', 1, 1 << 28),
            ('max_records', 0, 1 << 32), ('max_logical_ns', 0, (1 << 64) - 1),
        ):
            _integer(name, getattr(self, name), lower, upper)
        if not isinstance(self.reader_limits, ReaderLimits):
            raise ValueError('reader_limits must be ReaderLimits')


@dataclass(frozen=True, slots=True)
class ReplayProvenance:
    sha256: str
    capture_id: str
    session_id: str
    generation: int
    source_complete: bool
    validated_bytes: int
    records: int
    schema_version: int = 1
    mode: str = 'decoded'


@dataclass(frozen=True, slots=True)
class ReplayEvent:
    replay_id: str
    run_generation: int
    elapsed_ns: int
    record: CaptureRecord


@dataclass(frozen=True, slots=True)
class ReplayStatus:
    replay_id: str
    run_generation: int
    state: str
    source: ReplayProvenance | None
    eligible: int | None
    validated: int
    bytes_copied: int
    records_read: int
    not_executed: int | None
    processed: int
    admitted: int
    delivered: int
    discarded: int
    pending: int
    pending_bytes: int
    high_water_records: int
    high_water_bytes: int
    logical_ns: int | None
    origin_ns: int | None
    exhausted: bool
    complete: bool
    worker_alive: bool
    primary_error: str | None
    shutdown_error: str | None
    cleanup_error: str | None
