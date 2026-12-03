"""Strict version-one configuration and immutable derived experiment values."""
from dataclasses import dataclass, field, fields
import hashlib
import json
import uuid
from collections.abc import Mapping
from .capture_models import CaptureRecord, _integer, _freeze
from .replay_models import ReplayStatus, ReplayError


class FaultError(ReplayError, ValueError):
    """A bounded decoded experiment cannot be represented safely."""


@dataclass(frozen=True, slots=True)
class FaultCampaign:
    model: str = 'none'
    seed: int = 0
    probability_ppm: int = 1_000_000
    target_sequences: tuple[int, ...] = ()
    first_sequence: int = 1
    last_sequence: int = (1 << 64) - 1
    first_logical_ns: int = 0
    last_logical_ns: int = (1 << 64) - 1
    max_affected: int = 1_000_000
    max_source_records: int = 1_000_000
    max_outputs: int = 1_000_000
    max_history: int = 64
    extra_copies: int = 1
    movement_delta: int = 0
    version: int = 1
    campaign_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    _digest: str = field(init=False, repr=False)
    _targets: frozenset[int] = field(init=False, repr=False)

    def __post_init__(self):
        if type(self.model) is not str or self.model not in ('none', 'omit', 'duplicate', 'alter'):
            raise ValueError('unsupported fault model')
        if type(self.version) is not int or self.version != 1:
            raise ValueError('unsupported campaign version')
        for name, lower, upper in (
            ('seed',0,(1<<64)-1), ('probability_ppm',0,1_000_000),
            ('first_sequence',1,(1<<64)-1), ('last_sequence',1,(1<<64)-1),
            ('first_logical_ns',0,(1<<64)-1), ('last_logical_ns',0,(1<<64)-1),
            ('max_affected',0,1_000_000), ('max_source_records',0,1_000_000),
            ('max_outputs',1,5_000_000), ('max_history',0,1024),
            ('extra_copies',1,4), ('movement_delta',-(1<<63),(1<<63)-1),
        ):
            _integer(name,getattr(self,name),lower,upper)
        if self.first_sequence > self.last_sequence or self.first_logical_ns > self.last_logical_ns:
            raise ValueError('reversed selection range')
        if self.model != 'duplicate' and self.extra_copies != 1:
            raise ValueError('extra_copies applies only to duplication')
        if self.model != 'alter' and self.movement_delta != 0:
            raise ValueError('movement_delta applies only to alteration')
        targets=self.target_sequences
        if type(targets) not in (tuple,list) or len(targets)>1024:
            raise ValueError('targets must be a bounded sequence')
        for value in targets:_integer('target sequence',value,1,(1<<64)-1)
        if len(set(targets))!=len(targets):
            raise ValueError('duplicate selection target')
        object.__setattr__(self,'target_sequences',tuple(sorted(targets)))
        object.__setattr__(self,'_targets',frozenset(targets))
        try:
            if type(self.campaign_id) is not str or str(uuid.UUID(self.campaign_id))!=self.campaign_id:
                raise ValueError
        except (ValueError,AttributeError) as error:
            raise ValueError('campaign_id must be canonical UUID') from error
        raw=json.dumps(self.to_dict(),sort_keys=True,separators=(',',':'),ensure_ascii=True).encode('ascii')
        object.__setattr__(self,'_digest',hashlib.sha256(raw).hexdigest())

    def to_dict(self):
        values={f.name:getattr(self,f.name) for f in fields(self) if f.init}
        values['target_sequences']=list(self.target_sequences)
        return values

    @classmethod
    def from_dict(cls,values):
        allowed={f.name for f in fields(cls) if f.init}
        if type(values) is not dict or any(type(k) is not str or k not in allowed for k in values):
            raise ValueError('unknown or invalid campaign fields')
        return cls(**values)

    @property
    def spec_sha256(self):
        return self._digest


@dataclass(frozen=True, slots=True)
class FaultDecision:
    source_seq: int
    source_logical_ns: int
    action: str
    outputs: int


@dataclass(frozen=True, slots=True)
class FaultPlan:
    source_records: int
    unmodified: int
    omitted: int
    altered: int
    duplicated: int
    outputs: int
    extra_outputs: int
    decision_sha256: str
    decisions: tuple[FaultDecision, ...]


@dataclass(frozen=True, slots=True)
class FaultEvent:
    replay_id: str
    run_generation: int
    campaign_id: str
    spec_sha256: str
    output_id: str
    output_sequence: int
    original: CaptureRecord
    payload: Mapping[str,object]
    effective_ns: int
    elapsed_ns: int
    copy_index: int
    transformation: str | None
    derived: bool = True
    version: int = 1

    def __post_init__(self):
        if not isinstance(self.payload,Mapping):
            raise TypeError('derived payload must be a mapping')
        object.__setattr__(self,'payload',_freeze(self.payload))


@dataclass(frozen=True, slots=True)
class FaultStatus(ReplayStatus):
    campaign_id: str
    spec_sha256: str
    source_eligible: int | None
    source_unvisited: int | None
    source_unmodified: int
    source_omitted: int
    source_altered: int
    source_duplicated: int
    last_source_sequence: int | None
    planned_outputs: int | None
    planned_duplicates: int | None
    duplicates_admitted: int
    plan_decision_sha256: str | None
    decisions: tuple[FaultDecision, ...]
