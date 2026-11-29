"""Wire and analysis schemas shared by acquisition and software measurements."""
from typing import TypedDict


class Analysis(TypedDict):
    history_n: int
    mean_pct: float | None
    std_pct: float | None
    z: float | None
    decision: str
    stats_valid: bool


class Packet(TypedDict):
    nonce: int
    request_id: int
    boot_id: str
    sequence: int
    esp_us: int
    symbol_id: int
    symbol: str
    movement_pct: float
    flags: int
    source: str
    protocol_version: int


class Sample(Packet, total=False):
    history_n: int
    mean_pct: float | None
    std_pct: float | None
    z: float | None
    decision: str
    stats_valid: bool
    latency_us: float
    write_us: float
    wait_us: float
    host_us: float
    analysis_us: float
    read_us: float
    poll_wait_us: float
    validate_us: float
    request_started_ns: int
    received_ns: int
    classified_ns: int
    index: int
    received_at: str


class LatencySummary(TypedDict):
    n: int
    avg: float | None
    p50: float | None
    p95: float | None
    p99: float | None


class RecordingTelemetry(TypedDict):
    written: int
    dropped: int
    pending: int
    error: str | None
    cleanup_error: str | None
    shutdown_error: str | None
    writer_alive: bool
    closed: bool
    capacity: int
    max_record_bytes: int
