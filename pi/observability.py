"""Bounded generation-local observations and pull-only event delivery."""

from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
import threading
import time
from types import MappingProxyType

from ._interrupt import Monitor
from .errors import InvalidStateError, PulseBridgeError
from .sdk_models import Metrics


_SCHEMA = 1
_UINT64_MAX = (1 << 64) - 1
_TIMING_CAPACITY = 2000
_MAX_SUBSCRIPTIONS = 8
_MAX_EVENT_CAPACITY = 4096
_EVENT_HISTORY = 32
_RATE_BUCKET_NS = 100_000_000
_RATE_BUCKET_COUNT = 10
_COUNTER_NAMES = (
    "bytes_rx", "bytes_tx", "frames_tx", "frames_valid", "decode_failures",
    "integrity_failures", "unsupported_messages", "stale_replies", "duplicate_frames",
    "sequence_gaps", "transport_failures", "timeouts", "connection_attempts",
    "connections", "reconnect_attempts", "disconnections", "requests",
)
_TIMING_NAMES = ("read", "parser", "request_classification", "queue_residence")
_RATE_COUNTERS = ("bytes_rx", "bytes_tx", "frames_tx", "frames_valid")
_SAMPLE_COUNTERS = ("samples_accepted", "samples_delivered")
_ROLLING_COUNTERS = frozenset(_RATE_COUNTERS + _SAMPLE_COUNTERS)
_HEALTH_STATES = frozenset({
    "starting", "active", "degraded", "reconnecting", "stopping", "stopped", "failed",
})
_HEALTH_LINKS = frozenset({
    "DISCONNECTED", "CONNECTING", "CONNECTED", "NO VALID DATA", "HARDWARE DISCONNECTED", "UNKNOWN",
})
_HealthValue = bool | int | str | None
_EVENT_KINDS = frozenset({
    "session_starting", "session_active", "session_stopping", "session_stopped",
    "transport_opening", "transport_opened", "transport_failure",
    "reconnect_started", "reconnect_completed", "worker_failure", "queue_overflow", "operation_failure",
})
_EVENT_COMPONENTS = frozenset({"session", "transport"})
_EVENT_SEVERITIES = frozenset({"info", "warning", "error"})
_EVENT_REASONS = frozenset({
    "", "opening", "negotiated", "io_error", "cancelled", "timeout", "fatal",
    "overflow", "closed", "reconnecting", "invalid_data",
})
_AVAILABILITY = {
    "effective_payload_bytes": "validated payload byte size is not separately observed",
    "invalid_frames": "decoder failures need not identify individual wire frames",
    "unsupported_messages": "parser does not distinguish unsupported messages from format errors",
    "one_way_latency": "no synchronized host and device clock mapping",
    "process_cpu": "no process resource sampling",
    "process_rss": "no process resource sampling",
    "process_threads": "no process resource sampling",
    "process_fds": "no process resource sampling",
    "queue_backpressure": "sample producer does not wait for capacity",
    "timing_p999": "requires at least 10000 observations in one timing population",
}
_LIMITATIONS = (
    "The observation store and sample metrics are captured at separate boundaries.",
    "Lifetime rates cover the complete generation, including reconnects.",
    "Rolling rates include the current and previous nine 100 ms generation buckets.",
    "Timing durations describe host boundaries.",
)


@dataclass(frozen=True, slots=True)
class QueueObservation:
    """Sample handoff counts, including admitted samples later lost to overflow."""

    capacity: int
    occupancy: int
    high_water: int
    offered: int
    delivered: int
    dropped: int
    discarded: int

    def __post_init__(self) -> None:
        for value in (self.capacity, self.occupancy, self.high_water, self.offered,
                      self.delivered, self.dropped, self.discarded):
            if type(value) is not int or value < 0:
                raise ValueError("queue observations require nonnegative integer counts")


@dataclass(frozen=True, slots=True)
class TimingObservation:
    """Nearest-rank statistics of recent host durations and generation totals."""

    count: int
    window_ns: int | None
    min_ns: int | None
    max_ns: int | None
    sum_ns: int
    p50_ns: int | None
    p90_ns: int | None
    p95_ns: int | None
    p99_ns: int | None
    p999_ns: int | None
    lifetime_count: int
    lifetime_min_ns: int | None
    lifetime_max_ns: int | None
    lifetime_sum_ns: int
    lifetime_overflowed: bool


@dataclass(frozen=True, slots=True)
class RateObservation:
    """Selected counter and elapsed generation window used to calculate its rate."""

    count: int
    window_ns: int
    per_second: float | None


@dataclass(frozen=True, slots=True)
class SampleMetricsObservation:
    """Detached copy of the existing SDK sample metric fields."""

    accepted: int
    queued: int
    dropped: int
    requests: int
    errors: int
    reconnects: int
    delivered: int
    discarded: int


@dataclass(frozen=True, slots=True)
class ObservabilitySnapshot:
    """Detached generation observations with separately captured sample metrics."""

    session_id: str
    generation: int
    schema_version: int
    timestamp_ns: int
    lifecycle: str
    source_kind: str
    health: str
    health_evidence: Mapping[str, _HealthValue]
    counters: Mapping[str, int]
    overflowed_counters: frozenset[str]
    timings: Mapping[str, TimingObservation]
    rates: Mapping[str, RateObservation]
    rolling_rates: Mapping[str, RateObservation]
    metrics: SampleMetricsObservation
    queue: QueueObservation
    availability: Mapping[str, str]
    limitations: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class StructuredEvent:
    """Generation-local event, ordered by sequence with monotonic logical time."""

    schema_version: int
    session_id: str
    generation: int
    event_seq: int
    logical_ns: int
    kind: str
    component: str
    severity: str
    reason: str
    details: tuple[tuple[str, int], ...]


@dataclass(frozen=True, slots=True)
class EventSubscriptionStatus:
    """Event dispositions at one point in a subscription's lifetime."""

    capacity: int
    generated: int
    admitted: int
    delivered: int
    dropped: int
    pending: int
    discarded: int
    closed: bool


class EventTimeout(PulseBridgeError, TimeoutError):
    """No event arrived within the specified time budget."""


class EventSubscription:
    """Bounded drop-new queue. Closing the subscription discards pending events."""

    def __init__(self, store: "ObservationStore", capacity: int) -> None:
        self._store = store
        self._capacity = capacity
        self._pending: deque[StructuredEvent] = deque()
        self._delivered = 0
        self._dropped = 0
        self._discarded = 0
        self._cancelled = False

    def __enter__(self) -> "EventSubscription":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def get(self, timeout: float | None = None) -> StructuredEvent:
        """Extract the oldest event, or raise on timeout or closed-and-drained."""
        if timeout is not None and (
            type(timeout) not in (int, float) or not 0 <= timeout <= threading.TIMEOUT_MAX
        ):
            raise ValueError("timeout must be finite, nonnegative and within the platform wait limit")
        with self._store._condition:
            if not self._store._condition.wait_for(self._readable, timeout):
                raise EventTimeout("no observation event arrived before the deadline")
            if not self._pending:
                raise InvalidStateError("observation subscription is closed")
            self._delivered += 1
            return self._pending.popleft()

    def close(self) -> None:
        with self._store._condition:
            if self._cancelled:
                return
            self._store._subscriptions.discard(self)  # First: an interrupted close can be repeated.
            self._cancelled = True
            self._discarded += len(self._pending)
            self._pending.clear()
            self._store._condition.notify_all()

    def status(self) -> EventSubscriptionStatus:
        with self._store._condition:
            pending = len(self._pending)
            admitted = self._delivered + pending + self._discarded
            return EventSubscriptionStatus(
                self._capacity, admitted + self._dropped, admitted, self._delivered,
                self._dropped, pending, self._discarded,
                self._cancelled or self._store._closed_ns is not None,
            )

    def _readable(self) -> bool:
        return bool(self._pending) or self._cancelled or self._store._closed_ns is not None

    def _offer(self, event: StructuredEvent) -> None:
        if len(self._pending) == self._capacity:
            self._dropped += 1
        else:
            self._pending.append(event)


class _Timing:
    def __init__(self) -> None:
        self.recent: deque[tuple[int, int]] = deque(maxlen=_TIMING_CAPACITY)
        self.count = 0
        self.total = 0
        self.minimum: int | None = None
        self.maximum: int | None = None
        self.overflowed = False

    def add(self, timestamp_ns: int, duration_ns: int) -> None:
        self.recent.append((timestamp_ns, duration_ns))
        self.count += 1
        self.total += duration_ns
        if self.count > _UINT64_MAX or self.total > _UINT64_MAX:
            self.overflowed = True
            self.count = min(self.count, _UINT64_MAX)
            self.total = min(self.total, _UINT64_MAX)
        if self.minimum is None or duration_ns < self.minimum:
            self.minimum = duration_ns
        if self.maximum is None or duration_ns > self.maximum:
            self.maximum = duration_ns

    def copy(self) -> tuple[list[tuple[int, int]], int, int | None, int | None, int, bool]:
        return list(self.recent), self.count, self.minimum, self.maximum, self.total, self.overflowed


def _timing_stats(
    recent: list[tuple[int, int]],
    count: int,
    minimum: int | None,
    maximum: int | None,
    total: int,
    overflowed: bool,
) -> TimingObservation:
    durations = sorted(duration for _, duration in recent)
    size = len(durations)

    def percentile(percent: int) -> int | None:
        return durations[(percent * size + 99) // 100 - 1] if size else None

    return TimingObservation(
        size, recent[-1][0] - recent[0][0] if size else None,
        durations[0] if size else None, durations[-1] if size else None, sum(durations),
        percentile(50), percentile(90), percentile(95), percentile(99), None,
        count, minimum, maximum, total, overflowed,
    )


def _event_details(details: tuple[tuple[str, int], ...]) -> tuple[tuple[str, int], ...]:
    if type(details) is not tuple or len(details) > 1:
        raise ValueError("event details must be empty or contain a single count")
    if not details:
        return ()
    entry = details[0]
    if type(entry) is not tuple or len(entry) != 2:
        raise ValueError("event count requires a key and value")
    key, count = entry
    if type(key) is not str or key != "count" or type(count) is not int or not 0 < count <= _UINT64_MAX:
        raise ValueError("event count must be a positive uint64")
    return details


def _health_evidence(evidence: Mapping[str, _HealthValue] | None) -> Mapping[str, _HealthValue]:
    if evidence is None:
        return MappingProxyType({})
    if len(evidence) > 5:
        raise ValueError("too many health evidence fields")
    result: dict[str, _HealthValue] = {}
    for key, value in evidence.items():
        if type(key) is not str:
            raise ValueError("unknown health evidence field")
        if key in ("connected", "worker_alive"):
            valid = type(value) is bool
        elif key == "link":
            valid = type(value) is str and value in _HEALTH_LINKS
        elif key == "last_activity_age_ns" and value is None:
            valid = True
        elif key in ("last_activity_age_ns", "timeouts"):
            valid = type(value) is int and 0 <= value <= _UINT64_MAX
        else:
            valid = False
        if not valid:
            raise ValueError("invalid health evidence field or value")
        result[key] = value
    return MappingProxyType(result)


def _rates(
    counts: Mapping[str, int], overflowed: frozenset[str], window_ns: int,
    idle: bool, availability: dict[str, str], prefix: str,
) -> Mapping[str, RateObservation]:
    rates = {}
    for name, count in counts.items():
        per_second = None
        if idle:
            availability[f"{prefix}.{name}"] = "session not started"
        elif name in overflowed:
            availability[f"{prefix}.{name}"] = "counter overflowed"
        elif not window_ns:
            availability[f"{prefix}.{name}"] = "generation elapsed time is zero"
        else:
            per_second = count * 1_000_000_000 / window_ns
        rates[name] = RateObservation(count, window_ns, per_second)
    return MappingProxyType(rates)


class ObservationStore:
    """Own the fixed counter set, timing rings and event queues for one generation."""

    def __init__(
        self, session_id: str, generation: int, *, clock: Callable[[], int] = time.monotonic_ns,
    ) -> None:
        if (type(session_id) is not str or not 1 <= len(session_id) <= 128
                or len(session_id.encode("utf-8")) > 128):
            raise ValueError("session identity must be a nonempty string of up to 128 UTF-8 bytes")
        if type(generation) is not int or not 0 <= generation <= _UINT64_MAX:
            raise ValueError("generation must be a nonnegative uint64")
        self._session_id = session_id
        self._generation = generation
        self._clock = clock
        self._origin_ns = clock()
        self._latest_ns = self._origin_ns
        self._closed_ns: int | None = None
        self._lock = self._condition = Monitor()
        self._counters: dict[str, int] = dict.fromkeys(_COUNTER_NAMES + _SAMPLE_COUNTERS, 0)
        self._overflowed: set[str] = set()
        self._timings = {name: _Timing() for name in _TIMING_NAMES}
        self._rate_buckets: list[tuple[int, dict[str, int]]] = [
            (-1, {}) for _ in range(_RATE_BUCKET_COUNT)
        ]
        self._event_seq = 0
        self._event_history: deque[StructuredEvent] = deque(maxlen=_EVENT_HISTORY)
        self._subscriptions: set[EventSubscription] = set()

    def increment(self, name: str, count: int = 1) -> None:
        if type(name) is not str or name not in self._counters:
            raise ValueError("unknown observation counter")
        if type(count) is not int or count < 0:
            raise ValueError("counter increment must be a nonnegative integer")
        timestamp_ns = self._clock() if name in _ROLLING_COUNTERS else None
        with self._lock:
            if self._closed_ns is not None:
                return
            previous = self._counters[name]
            if count > _UINT64_MAX - previous:
                self._overflowed.add(name)
                self._counters[name] = _UINT64_MAX
            else:
                self._counters[name] = previous + count
            if timestamp_ns is not None:
                if timestamp_ns > self._latest_ns:  # _advance, inlined
                    self._latest_ns = timestamp_ns
                self._add_rate_count(name, count, self._latest_ns)

    def _add_rate_count(self, name: str, count: int, timestamp_ns: int) -> None:
        index = (timestamp_ns - self._origin_ns) // _RATE_BUCKET_NS
        slot = index % _RATE_BUCKET_COUNT
        stored_index, bucket = self._rate_buckets[slot]
        if stored_index != index:
            bucket.clear()
            self._rate_buckets[slot] = (index, bucket)
        limit = _UINT64_MAX + 1
        bucket[name] = min(bucket.get(name, 0) + min(count, limit), limit)

    def timing(self, name: str, duration_ns: int) -> None:
        if type(name) is not str or name not in self._timings:
            raise ValueError("unknown timing population")
        if type(duration_ns) is not int or not 0 <= duration_ns <= _UINT64_MAX:
            raise ValueError("duration must be a nonnegative uint64 in nanoseconds")
        timestamp_ns = self._clock()
        with self._lock:
            if self._closed_ns is None:
                if timestamp_ns > self._latest_ns:  # _advance, inlined
                    self._latest_ns = timestamp_ns
                self._timings[name].add(self._latest_ns, duration_ns)

    def event(
        self, kind: str, *, component: str = "session", severity: str = "info",
        reason: str = "", details: tuple[tuple[str, int], ...] = (), at_ns: int | None = None,
    ) -> None:
        for field, allowed in (
            (kind, _EVENT_KINDS), (component, _EVENT_COMPONENTS),
            (severity, _EVENT_SEVERITIES), (reason, _EVENT_REASONS),
        ):
            if type(field) is not str or field not in allowed:
                raise ValueError("unknown observation event label")
        details = _event_details(details)
        timestamp_ns = self._clock() if at_ns is None else at_ns
        with self._condition:
            if self._closed_ns is not None or self._event_seq == _UINT64_MAX:
                return
            sequence = self._event_seq + 1
            logical_ns = min(self._advance(timestamp_ns) - self._origin_ns, _UINT64_MAX)
            event = StructuredEvent(
                _SCHEMA, self._session_id, self._generation, sequence, logical_ns,
                kind, component, severity, reason, details,
            )
            self._event_seq = sequence  # Only now: an interrupted call leaves no gap.
            self._event_history.append(event)
            if self._subscriptions:
                for subscription in self._subscriptions:
                    subscription._offer(event)
                self._condition.notify_all()

    def subscribe(self, capacity: int = 256, create: Callable | None = None) -> EventSubscription:
        if type(capacity) is not int or not 1 <= capacity <= _MAX_EVENT_CAPACITY:
            raise ValueError("event capacity must be an integer from 1 to 4096")
        subscription = None
        try:
            with self._condition:
                if self._closed_ns is not None:
                    raise InvalidStateError("observation store is closed")
                if len(self._subscriptions) == _MAX_SUBSCRIPTIONS:
                    raise InvalidStateError("observation subscription limit reached")
                subscription = (create or EventSubscription)(self, capacity)
                for event in self._event_history:
                    subscription._offer(event)
                self._subscriptions.add(subscription)
                return subscription
        except BaseException:
            if subscription is not None:  # Interrupted: nobody has it, so nobody could close it.
                subscription.close()
            raise

    def close(self) -> None:
        timestamp_ns = self._clock()
        with self._condition:
            if self._closed_ns is not None:
                return
            self._closed_ns = self._advance(timestamp_ns)
            self._subscriptions.clear()
            self._event_history.clear()
            self._condition.notify_all()

    def _buckets(self, first, last):
        return [counts.copy() for index, counts in self._rate_buckets if first <= index <= last]

    def snapshot(
        self, *, lifecycle: str, source_kind: str, metrics: Metrics, queue: QueueObservation,
        health: str = "stopped", health_evidence: Mapping[str, _HealthValue] | None = None,
    ) -> ObservabilitySnapshot:
        if type(health) is not str or health not in _HEALTH_STATES:
            raise ValueError("unknown observation health state")
        evidence = _health_evidence(health_evidence)
        timestamp_ns = self._clock()
        with self._condition:
            if self._closed_ns is None:
                end_ns = self._advance(timestamp_ns)
            else:
                end_ns = self._closed_ns
                timestamp_ns = max(timestamp_ns, end_ns)
            counters = self._counters.copy()
            overflowed = frozenset(self._overflowed)
            internal = {"unsupported_messages", *_SAMPLE_COUNTERS}
            for name in internal:
                del counters[name]
            overflowed -= internal
            timing_copies = {name: timing.copy() for name, timing in self._timings.items()}
            event_sequence_exhausted = self._event_seq == _UINT64_MAX
            current_bucket = (end_ns - self._origin_ns) // _RATE_BUCKET_NS
            first_bucket = max(0, current_bucket - _RATE_BUCKET_COUNT + 1)
            bucket_copies = self._buckets(first_bucket, current_bucket)

        idle = self._generation == 0
        window_ns = 0 if idle else end_ns - self._origin_ns
        rolling_window_ns = 0 if idle else window_ns - first_bucket * _RATE_BUCKET_NS
        sample_metrics = SampleMetricsObservation(
            metrics.accepted, metrics.queued, metrics.dropped, metrics.requests, metrics.errors,
            metrics.reconnects, metrics.delivered, metrics.discarded,
        )
        rate_counts = {name: counters[name] for name in _RATE_COUNTERS}
        rate_counts.update(samples_decoded=counters["frames_valid"],
                           samples_accepted=sample_metrics.accepted,
                           samples_delivered=sample_metrics.delivered)
        if "frames_valid" in overflowed:
            rate_overflowed = overflowed | {"samples_decoded"}
        else:
            rate_overflowed = overflowed

        rolling: dict[str, int] = dict.fromkeys(_ROLLING_COUNTERS, 0)
        for bucket in bucket_copies:
            for name, count in bucket.items():
                rolling[name] += count
        rolling["samples_decoded"] = rolling["frames_valid"]
        rolling_overflowed = frozenset(name for name, count in rolling.items() if count > _UINT64_MAX)
        for name in rolling_overflowed:
            rolling[name] = _UINT64_MAX

        availability = _AVAILABILITY.copy()
        if event_sequence_exhausted:
            availability["events"] = "generation event sequence exhausted"
        timings = {}
        for name, data in timing_copies.items():
            timing = _timing_stats(*data)
            timings[name] = timing
            if not timing.count:
                availability[f"timing.{name}"] = "no duration observations"
            if timing.lifetime_overflowed:
                availability[f"timing.{name}.lifetime"] = "lifetime aggregate overflowed"

        rates = _rates(rate_counts, rate_overflowed, window_ns, idle, availability, "rate")
        rolling_rates = _rates(
            rolling, rolling_overflowed, rolling_window_ns, idle, availability, "rolling_rate",
        )
        return ObservabilitySnapshot(
            self._session_id, self._generation, _SCHEMA, max(timestamp_ns, end_ns),
            lifecycle, source_kind, health, evidence, MappingProxyType(counters), overflowed,
            MappingProxyType(timings), rates, rolling_rates, sample_metrics, queue,
            MappingProxyType(availability), _LIMITATIONS,
        )

    def _advance(self, timestamp_ns: int) -> int:
        self._latest_ns = max(timestamp_ns, self._latest_ns)
        return self._latest_ns
