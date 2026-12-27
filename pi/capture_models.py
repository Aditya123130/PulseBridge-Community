"""Immutable capture limits, accounting and validated reader results."""
from collections.abc import Mapping
from dataclasses import dataclass, replace
import math
from types import MappingProxyType

from .errors import PulseBridgeError


class CaptureError(PulseBridgeError):
    """A capture operation could not be completed."""


class CaptureCancelledError(CaptureError):
    """Cooperative input validation was cancelled between bounded operations."""


class CaptureFormatError(CaptureError, ValueError):
    """Capture input violates its bounded format contract."""


class CaptureIncompleteError(CaptureFormatError):
    """The input lacks verified termination evidence."""


class CaptureLimitError(CaptureFormatError):
    """An explicit capture or reader resource limit was exceeded."""


def _integer(name, value, lower, upper):
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(f"{name} must be an integer in {lower}..{upper}")


def _duration(name, value, upper):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= upper:
        raise ValueError(f"{name} must be positive, finite and at most {upper}")


# A policy's index is its pb_wake_policy value in native/pb_capture.h. 'colocated' (V8.5 A4,
# PB_WAKE_IMMEDIATE_COLOCATED) is native only: the Python engine refuses it rather than
# substituting another policy.
WAKE_POLICIES = ('immediate', 'batch', 'adaptive', 'colocated')
_PER_RECORD_POLICIES = ('immediate', 'colocated')  # The budget is unused.
_NATIVE_ONLY_POLICIES = ('colocated',)
# Writer wake defaults (owner decision of 2026-12-24): both engines take batches of 16. Each
# keeps the budget its batches were measured with. V8.4 behaved as 'immediate'.
ENGINE_WAKE_DEFAULTS = {'python': ('batch', 16, .010), 'native': ('batch', 16, .002)}
# The adaptive policy's maximum batch, where it is not the engine's default batch.
_ADAPTIVE_RECORDS = {'python': 64}

# Capture stage timing (V8.5 M11), as pb_stage_stats in native/pb_capture.h.
STAGE_NAMES = ('queue_wait', 'write', 'flush')
STAGE_BUCKETS = 65
STAGE_FLUSH_CAPACITY = 4096
# A percentile is reported only from enough samples to contain it.
_STAGE_PERCENTILES = (('p50', .5, 1), ('p95', .95, 20), ('p99', .99, 100), ('p999', .999, 1000))


def summarize_stages(raw):
    """Summary of raw stage timing from either engine.

    Percentiles come from bit-length buckets, so each is an upper bound: the
    largest duration in the bucket that holds the rank. A value that was not
    measured is None, never zero: a stage with too few records for a
    percentile, durability without fsync, and every stage while timing is off.
    """
    stages = {}
    for name in STAGE_NAMES:
        count, total, longest, buckets = (raw[name][key] for key in ('count', 'sum_ns', 'max_ns', 'buckets'))
        stage = dict(count=count, mean_ns=total / count if count else None, max_ns=longest if count else None,
                     min_ns=raw[name].get('min_ns') if count else None)
        for label, fraction, needed in _STAGE_PERCENTILES:
            value = None
            if count >= needed:
                rank, seen = max(1, -(-count * fraction // 1)), 0
                for bit, number in enumerate(buckets):
                    seen += number
                    if seen >= rank:
                        value = (1 << bit) - 1
                        break
            stage[f'{label}_upper_ns'] = value
        stage['buckets'] = list(buckets)
        stages[name] = stage
    return dict(enabled=bool(raw['enabled']), clock_resolution_ns=raw['clock_resolution_ns'] or None,
                dropped=raw['dropped'], sync_ns=raw['sync_ns'] if raw['synced'] else None,
                flush_capacity=STAGE_FLUSH_CAPACITY, stages=stages)


PROGRESS_VERSION = 1
# The counters of one progress snapshot, as pb_progress in native/pb_capture.h.
PROGRESS_COUNTERS = (
    'snapshot_ns', 'origin_ns', 'offered', 'admitted', 'rejected', 'written', 'failed', 'discarded', 'pending',
    'pending_bytes', 'high_water_records', 'high_water_bytes', 'refused_closed', 'refused_generation', 'flushed',
    'pressure_episodes', 'pressure_ns', 'clock_anomalies')


def summarize_progress(raw, *, durable, durable_ns, oldest_pending_ns, under_pressure, writer_alive):
    """One coherent progress snapshot from either engine; None is a value that does not exist.

    offered == admitted + rejected, admitted == written + failed + discarded + pending and
    durable <= flushed <= written. "unflushed" records were written to the writer's buffer
    only: after a failure they may or may not be in the file.
    """
    result = dict(version=PROGRESS_VERSION, **{name: raw[name] for name in PROGRESS_COUNTERS})
    result.update(unflushed=raw['written'] - raw['flushed'], durable=durable, durable_ns=durable_ns,
                  oldest_pending_ns=oldest_pending_ns, under_pressure=under_pressure, writer_alive=writer_alive)
    return result


@dataclass(frozen=True, slots=True)
class CaptureConfig:
    max_pending_records: int = 1024
    max_pending_bytes: int = 8 * 1024 * 1024
    max_record_bytes: int = 65536
    max_file_bytes: int = 256 * 1024 * 1024
    max_duration_s: float = 3600
    flush_records: int = 64
    flush_interval_s: float = .05
    fsync: bool = False
    # V8.5 writer wake policy. None takes the engine's default (ENGINE_WAKE_DEFAULTS);
    # "immediate" is the V8.4 behaviour. See CAPTURE.md.
    wake_policy: str | None = None
    wake_batch_records: int | None = None
    wake_budget_s: float | None = None
    # V8.5 capture stage timing (queue wait, write, flush, sync); see CAPTURE.md.
    stage_timing: bool = True

    def __post_init__(self):
        for name, lower, upper in (
            ('max_pending_records', 1, 65536),
            ('max_pending_bytes', 1, 1 << 28),
            ('max_record_bytes', 256, 65536),
            ('max_file_bytes', 1, 1 << 40),
            ('flush_records', 1, 65536),
        ):
            _integer(name, getattr(self, name), lower, upper)
        _duration('max_duration_s', self.max_duration_s, 86400)
        _duration('flush_interval_s', self.flush_interval_s, 60)
        if type(self.fsync) is not bool:
            raise ValueError('fsync must be boolean')
        if type(self.stage_timing) is not bool:
            raise ValueError('stage_timing must be boolean')
        if self.wake_policy is not None and (type(self.wake_policy) is not str or
                                             self.wake_policy not in WAKE_POLICIES):
            raise ValueError(f'wake_policy must be one of {", ".join(WAKE_POLICIES)}')
        if self.wake_batch_records is not None:
            _integer('wake_batch_records', self.wake_batch_records, 1, 65536)
        if self.wake_budget_s is not None:
            _duration('wake_budget_s', self.wake_budget_s, 60)
        # A held record waits up to the budget, then up to a flush interval in
        # the file buffer; this keeps admission to flush within two intervals.
        # With the policy unset the rule is applied when an engine resolves it.
        if (self.wake_policy not in (None, *_PER_RECORD_POLICIES) and self.wake_budget_s is not None and
                self.wake_budget_s > self.flush_interval_s):
            raise ValueError('wake_budget_s must not exceed flush_interval_s')

    def for_engine(self, engine):
        """This configuration with unset wake fields set to the engine's defaults.

        An unset budget is the engine's default capped at the flush interval. The
        result is validated again, so an explicit budget above the flush interval
        is refused by an engine whose default policy would use it."""
        policy, records, budget = ENGINE_WAKE_DEFAULTS[engine]
        if self.wake_policy == 'adaptive':
            records = _ADAPTIVE_RECORDS.get(engine, records)
        if engine != 'native' and self.wake_policy in _NATIVE_ONLY_POLICIES:
            raise ValueError(f'wake_policy {self.wake_policy} requires the native capture engine')
        return replace(self,
                       wake_policy=policy if self.wake_policy is None else self.wake_policy,
                       wake_batch_records=records if self.wake_batch_records is None else self.wake_batch_records,
                       wake_budget_s=(min(budget, self.flush_interval_s) if self.wake_budget_s is None
                                      else self.wake_budget_s))

    def resolved_wake(self) -> tuple[str, int, float]:
        """Wake policy, batch records and budget of a configuration for_engine() returned."""
        policy, records, budget = self.wake_policy, self.wake_batch_records, self.wake_budget_s
        if policy is None or records is None or budget is None:
            raise ValueError('wake fields are unset; resolve them with for_engine()')
        return policy, records, budget


@dataclass(frozen=True, slots=True)
class ReaderLimits:
    max_file_bytes: int = 1 << 30
    max_record_bytes: int = 65536
    max_metadata_bytes: int = 16384
    max_string_bytes: int = 4096
    max_depth: int = 8
    max_keys: int = 128

    def __post_init__(self):
        for name, upper in (
            ('max_file_bytes', 1 << 40), ('max_record_bytes', 65536),
            ('max_metadata_bytes', 16384), ('max_string_bytes', 4096),
            ('max_depth', 32), ('max_keys', 1024),
        ):
            _integer(name, getattr(self, name), 1, upper)


def _freeze(value, depth=0):
    # Public records must own finite bounded primitive trees, not retain arbitrary
    # mutable objects. A depth cap also rejects cycles without recursive overflow.
    if depth > 32:
        raise ValueError('record nesting exceeds bound or contains a cycle')
    if value is None or type(value) is bool:
        return value
    if type(value) is str:
        if len(value.encode('utf-8')) > 4096:
            raise ValueError('record string exceeds bound')
        return value
    if type(value) is int:
        if not -(1 << 63) <= value < 1 << 64:
            raise ValueError('record integer exceeds bound')
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError('record number must be finite')
        return value
    if isinstance(value, Mapping):
        if len(value) > 1024 or any(type(k) is not str for k in value):
            raise ValueError('record map exceeds bound or has non-string keys')
        return MappingProxyType({_freeze(k, depth + 1): _freeze(v, depth + 1)
                                 for k, v in value.items()})
    if type(value) in (tuple, list):
        if len(value) > 1024:
            raise ValueError('record array exceeds bound')
        return tuple(_freeze(v, depth + 1) for v in value)
    raise TypeError('record values must be bounded primitives')


@dataclass(frozen=True, slots=True)
class CaptureRecord:
    seq: int
    logical_ns: int | None
    kind: str
    payload: Mapping[str, object]
    capture_id: str | None
    session_id: str | None
    generation: int | None

    def __post_init__(self):
        if not isinstance(self.payload, Mapping):
            raise TypeError('record payload must be a mapping')
        object.__setattr__(self, 'payload', _freeze(self.payload))


@dataclass(frozen=True, slots=True)
class CaptureStatus:
    capture_id: str
    session_id: str
    generation: int
    state: str
    offered: int
    admitted: int
    rejected: int
    written: int
    failed: int
    discarded: int
    pending: int
    pending_bytes: int
    high_water_records: int
    high_water_bytes: int
    writer_alive: bool
    complete: bool
    synced: bool
    primary_error: str | None
    shutdown_error: str | None
    cleanup_error: str | None


@dataclass(frozen=True, slots=True)
class CaptureSummary:
    capture_id: str | None
    session_id: str | None
    generation: int | None
    records: int
    complete: bool
    integrity_verified: bool
    legacy: bool
    bytes_read: int
    last_sequence: int


@dataclass(frozen=True, slots=True)
class RecoveryReport:
    records: int
    last_sequence: int
    validated_bytes: int
    reason: str
    missing_completion: bool
    source_sha256: str
    destination: str | None
    complete: bool = False
    integrity_verified: bool = True
