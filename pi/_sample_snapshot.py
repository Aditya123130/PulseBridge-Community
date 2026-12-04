"""Private immutable owners for capture-active SDK handoff. Not public models."""
from collections.abc import Mapping
from dataclasses import dataclass

_RAW_FIELDS = ('index', 'request_id', 'sequence', 'boot_id', 'symbol', 'movement_pct',
               'source', 'latency_us', 'request_started_ns', 'received_ns', 'classified_ns', 'nonce')
_ROW_KEYS = _RAW_FIELDS + ('_source_kind', '_generation')
_CAPTURE_KEYS = ('index', 'request_id', 'sequence', 'boot_id', 'symbol', 'source',
                 'request_started_ns', 'received_ns', 'classified_ns', 'nonce',
                 'source_kind', 'movement_micro_pct', 'latency_ns')


@dataclass(frozen=True, slots=True)
class _SampleSnapshot:
    values: tuple
    capture_values: tuple
    capture_valid: bool

    @property
    def generation(self):
        return self.values[-1]


@dataclass(frozen=True, slots=True)
class _CapturePayload:
    snapshot: _SampleSnapshot

    def __len__(self):
        return len(_CAPTURE_KEYS)

    def items(self):
        return zip(_CAPTURE_KEYS, self.snapshot.capture_values)

    def to_dict(self):
        return dict(self.items())


@dataclass(frozen=True, slots=True)
class _QueuedSample(Mapping):
    snapshot: _SampleSnapshot
    queued_ns: int | None

    def __getitem__(self, key):
        if key == '_queued_ns' and self.queued_ns is not None:
            return self.queued_ns
        try:
            return self.snapshot.values[_ROW_KEYS.index(key)]
        except ValueError:
            raise KeyError(key) from None

    def __iter__(self):
        return iter(_ROW_KEYS + (('_queued_ns',) if self.queued_ns is not None else ()))

    def __len__(self):
        return len(_ROW_KEYS) + (self.queued_ns is not None)
