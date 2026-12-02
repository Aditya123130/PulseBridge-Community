"""Explicit snapshot adapters. Caller timestamps do not authenticate provenance."""
from .diagnostic_models import DiagnosticObservation, VALUE_FIELDS
from .observability import ObservabilitySnapshot
from .capture_models import CaptureStatus, CaptureSummary
from .replay_models import ReplayStatus
from .fault_models import FaultStatus


def observe(value, *, timestamp_ns=None, source_id=None, provenance=None, clock_domain='host_monotonic'):
    """Normalize known snapshots without retaining or modifying the source object."""
    identities={}
    if isinstance(value,ObservabilitySnapshot):
        kind='acquisition';identity=value.session_id;generation=value.generation
        stamp=value.timestamp_ns if timestamp_ns is None else timestamp_ns
        origin={'software_fixture':'simulated','physical_usb':'live'}.get(value.source_kind,'historical')
        values={key:getattr(value.queue,key) for key in ('capacity','occupancy','dropped','discarded')}
        values.update({key:(None if key in value.overflowed_counters else value.counters.get(key)) for key in ('decode_failures','integrity_failures')})
        identities['session_id']=value.session_id
        identities['original_provenance']=value.source_kind
    elif isinstance(value,(FaultStatus,ReplayStatus)):
        kind='fault' if isinstance(value,FaultStatus) else 'replay'
        identity=value.replay_id;generation=value.run_generation;stamp=timestamp_ns
        origin='fault_experiment' if kind=='fault' else 'decoded_replay'
        values={key:getattr(value,key) for key in VALUE_FIELDS[kind]}
        if value.source is not None:
            identities.update(capture_id=value.source.capture_id,session_id=value.source.session_id,
                              source_generation=str(value.source.generation),source_sha256=value.source.sha256)
        if isinstance(value,FaultStatus):
            identities.update(campaign_id=value.campaign_id,spec_sha256=value.spec_sha256)
    elif isinstance(value,CaptureStatus):
        kind='capture';identity=value.capture_id;generation=value.generation;stamp=timestamp_ns;origin='historical'
        values={key:getattr(value,key) for key in VALUE_FIELDS[kind]}
        identities.update(session_id=value.session_id,capture_id=value.capture_id)
    elif isinstance(value,CaptureSummary):
        kind='capture_integrity';identity=value.capture_id;generation=value.generation;stamp=timestamp_ns;origin='historical'
        values=dict(complete=value.complete,integrity_verified=value.integrity_verified)
        if value.capture_id is not None:identities['capture_id']=value.capture_id
        if value.session_id is not None:identities['session_id']=value.session_id
    else:raise ValueError('unsupported snapshot type')
    if stamp is None or identity is None or generation is None:raise ValueError('explicit observation time and source identity required')
    if provenance is not None and provenance!=origin:raise ValueError('adapter provenance cannot be relabeled')
    return DiagnosticObservation(kind,identity if source_id is None else source_id,generation,stamp,
                                 origin,values,identities,clock_domain)
