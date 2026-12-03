"""Bounded version-one diagnostic values; observations are evidence, not causes."""
from collections.abc import Mapping
from dataclasses import dataclass, fields, field
import hashlib
import json
from types import MappingProxyType

RULE_IDS = ('queue_pressure','loss','protocol_abnormality','capture_failure',
            'capture_accounting','replay_failure','replay_accounting','intentional_fault',
            'integrity_unverified','stale','counter_reset')
COMMON = {'primary_error','shutdown_error','cleanup_error'}
ACQUISITION = {'capacity','occupancy','dropped','discarded','decode_failures','integrity_failures'}
CAPTURE = {'offered','admitted','rejected','written','failed','discarded','pending','complete'} | COMMON
REPLAY = {'eligible','not_executed','admitted','delivered','discarded','pending','complete','state'} | COMMON
FAULT = REPLAY | {'source_eligible','source_unvisited','source_unmodified','source_omitted',
                  'source_altered','source_duplicated','planned_duplicates','duplicates_admitted'}
VALUE_FIELDS = dict(acquisition=ACQUISITION,capture=CAPTURE,replay=REPLAY,fault=FAULT,
                    capture_integrity={'complete','integrity_verified'})
IDENTITY_FIELDS = {'session_id','capture_id','campaign_id','spec_sha256','source_sha256',
                   'source_generation','asserted_provenance','original_provenance'}
PROVENANCES = {'live','simulated','historical','decoded_replay','fault_experiment','recovered','imported'}
UINT64 = (1 << 64)-1


def integer(name, value, low=0, high=UINT64):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{name} outside integer bounds')


def text(name, value, maximum=128):
    if type(value) is not str or not 1 <= len(value) <= maximum or not value.isascii() or not all(32 <= ord(c) < 127 for c in value):
        raise ValueError(f'{name} must be bounded printable ASCII')


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True).encode('ascii')).hexdigest()


@dataclass(frozen=True,slots=True)
class DiagnosticConfig:
    rules: tuple[str,...] = RULE_IDS
    queue_pressure_ppm: int = 900000
    max_age_ns: int = 5_000_000_000
    max_findings: int = 64
    max_sources: int = 16
    version: int = 1

    def __post_init__(self):
        for name,low,high in (('queue_pressure_ppm',0,1_000_000),('max_age_ns',0,UINT64),
                              ('max_findings',1,1024),('max_sources',1,64),('version',1,1)):
            integer(name,getattr(self,name),low,high)
        if type(self.rules) not in (list,tuple) or len(self.rules)>len(RULE_IDS) or any(type(r) is not str or r not in RULE_IDS for r in self.rules) or len(set(self.rules))!=len(self.rules):
            raise ValueError('rules must be a bounded unique built-in selection')
        object.__setattr__(self,'rules',tuple(r for r in RULE_IDS if r in self.rules))

    def to_dict(self):
        return {**{f.name:getattr(self,f.name) for f in fields(self)},'rules':list(self.rules)}

    @classmethod
    def from_dict(cls,values):
        if type(values) is not dict or any(type(k) is not str or k not in cls.__dataclass_fields__ for k in values):
            raise ValueError('unknown diagnostic configuration field')
        return cls(**values)


@dataclass(frozen=True,slots=True)
class DiagnosticObservation:
    kind: str
    source_id: str
    generation: int
    timestamp_ns: int
    provenance: str
    values: Mapping[str,int|bool|str|None]
    identities: Mapping[str,str] = field(default_factory=dict)
    clock_domain: str = 'host_monotonic'
    version: int = 1

    def __post_init__(self):
        if type(self.kind) is not str or self.kind not in VALUE_FIELDS:
            raise ValueError('unsupported observation kind')
        text('source_id',self.source_id)
        integer('generation',self.generation);integer('timestamp_ns',self.timestamp_ns)
        integer('version',self.version,1,1)
        if type(self.provenance) is not str or self.provenance not in PROVENANCES:
            raise ValueError('unsupported provenance')
        if type(self.clock_domain) is not str or self.clock_domain not in ('host_monotonic','logical'):
            raise ValueError('unknown clock domain')
        if self.kind=='fault' and self.provenance not in ('fault_experiment','imported'):
            raise ValueError('fault evidence must remain experimental')
        if not isinstance(self.values,Mapping) or len(self.values)>len(VALUE_FIELDS[self.kind]):
            raise ValueError('values must be a bounded mapping')
        values={}
        for key,value in self.values.items():
            if type(key) is not str or key not in VALUE_FIELDS[self.kind]:raise ValueError('unsupported evidence field')
            if value is not None:
                if key in ('complete','integrity_verified'):
                    if type(value) is not bool:raise ValueError('boolean evidence required')
                elif key in COMMON or key=='state':text(key,value)
                else:integer(key,value)
            values[key]=value
        identities={} if self.identities is None else self.identities
        if not isinstance(identities,Mapping) or len(identities)>len(IDENTITY_FIELDS):raise ValueError('bounded identities required')
        copied={}
        for key,value in identities.items():
            if type(key) is not str or key not in IDENTITY_FIELDS:raise ValueError('unsupported identity')
            text(key,value);copied[key]=value
        object.__setattr__(self,'values',MappingProxyType(values))
        object.__setattr__(self,'identities',MappingProxyType(copied))

    def to_dict(self):
        return {f.name:(dict(getattr(self,f.name)) if f.name in ('values','identities') else getattr(self,f.name)) for f in fields(self)}

    @classmethod
    def from_dict(cls,values):
        if type(values) is not dict or any(type(k) is not str or k not in cls.__dataclass_fields__ for k in values):raise ValueError('unknown observation field')
        if not {'kind','source_id','generation','timestamp_ns','provenance','values'} <= values.keys():raise ValueError('missing observation field')
        copied=values.copy();identities=copied.get('identities',{})
        if type(identities) is not dict:raise ValueError('imported identities must be a dictionary')
        copied['identities']={**identities,'asserted_provenance':identities.get('asserted_provenance',copied.get('provenance','imported'))}
        copied['provenance']='imported'
        return cls(**copied)


@dataclass(frozen=True,slots=True)
class DiagnosticFinding:
    finding_id: str
    rule_id: str
    rule_version: int
    source_id: str
    generation: int
    provenance: str
    clock_domain: str
    identities: tuple[tuple[str,str],...]
    severity: str
    interpretation: str
    state: str
    first_ns: int
    last_ns: int
    evidence: tuple[tuple[str,int|bool|str|None],...]
    threshold: tuple[tuple[str,int],...]
    explanation: str
    limitations: str
    action: str

    def __post_init__(self):
        for name in ('finding_id','rule_id','source_id','provenance','clock_domain','severity','interpretation','state','explanation','limitations','action'):
            text(name,getattr(self,name),1024)
        for name in ('rule_version','generation','first_ns','last_ns'):integer(name,getattr(self,name))
        for name in ('identities','evidence','threshold'):
            sequence=getattr(self,name)
            if type(sequence) not in (tuple,list) or len(sequence)>64:raise ValueError('bounded finding sequence required')
            copied=[]
            for pair in sequence:
                if type(pair) not in (tuple,list) or len(pair)!=2:raise ValueError('finding pairs required')
                key,value=pair;text('evidence key',key)
                if name=='identities':text('identity',value)
                elif name=='threshold':integer('threshold',value)
                elif type(value) not in (int,bool,str,type(None)):raise ValueError('primitive evidence required')
                elif type(value) is str:text('evidence value',value)
                elif type(value) is int:integer('evidence value',value)
                copied.append((key,value))
            object.__setattr__(self,name,tuple(copied))


@dataclass(frozen=True,slots=True)
class DiagnosticSnapshot:
    findings: tuple[DiagnosticFinding,...]
    received: int
    accepted: int
    rejected: int
    evaluations: int
    not_applicable: int
    skipped: int
    generated: int
    deduplicated: int
    retained: int
    evicted: int
    resolved: int
    sources: int
    high_water_findings: int
    fingerprint: str

    def __post_init__(self):
        if type(self.findings) not in (tuple,list) or len(self.findings)>1024 or any(type(value) is not DiagnosticFinding for value in self.findings):
            raise ValueError('bounded immutable findings required')
        object.__setattr__(self,'findings',tuple(self.findings))
        for f in fields(self):
            if f.name in ('findings','fingerprint'):continue
            value=getattr(self,f.name)
            if type(value) is not int or value<0:raise ValueError('nonnegative diagnostic count required')
        text('fingerprint',self.fingerprint)
