"""Pure bounded transformations; original records remain immutable evidence."""
from dataclasses import dataclass
import hashlib
import json
from .capture_models import CaptureRecord
from .fault_models import FaultError, FaultDecision, FaultPlan

DOMAIN=b'PulseBridge-fault-v1\0'


@dataclass(frozen=True,slots=True)
class _FaultRecord(CaptureRecord):
    original: CaptureRecord
    copy_index: int
    transformation: str | None


def selected(campaign,record,affected):
    if campaign.model=='none' or affected>=campaign.max_affected:
        return False
    if (not campaign.first_sequence<=record.seq<=campaign.last_sequence or
            not campaign.first_logical_ns<=record.logical_ns<=campaign.last_logical_ns or
            (campaign._targets and record.seq not in campaign._targets) or
            (campaign.model=='alter' and record.kind!='sample')):
        return False
    number=int.from_bytes(hashlib.sha256(DOMAIN+campaign.seed.to_bytes(8,'big')+
                                        record.seq.to_bytes(8,'big')).digest()[:8],'big')
    threshold=((1<<64)*campaign.probability_ppm)//1_000_000
    return number<threshold


def event_body(record,campaign,replay_id,origin_ns):
    original=record.original
    return dict(derived=True,version=1,campaign_id=campaign.campaign_id,
                spec_sha256=campaign.spec_sha256,replay_id=replay_id,run_generation=1,
                output_id=f'{campaign.campaign_id}/{replay_id}/{record.seq}',
                output_sequence=record.seq,copy_index=record.copy_index,
                transformation=record.transformation,effective_ns=record.logical_ns,
                elapsed_ns=record.logical_ns-origin_ns,
                original=dict(seq=original.seq,logical_ns=original.logical_ns,kind=original.kind,
                              capture_id=original.capture_id,session_id=original.session_id,
                              generation=original.generation,payload=dict(original.payload)),
                payload=dict(record.payload))


def event_bytes(record,campaign,replay_id,origin_ns):
    return len(json.dumps(event_body(record,campaign,replay_id,origin_ns),sort_keys=True,
                          separators=(',',':'),ensure_ascii=True,allow_nan=False).encode('ascii'))


def transform(records,campaign,cancelled,visit=None,collect=None):
    affected=output_seq=source_count=0
    for record in records:
        if cancelled.is_set():
            from .capture_models import CaptureCancelledError
            raise CaptureCancelledError('fault campaign cancelled')
        source_count+=1
        if source_count>campaign.max_source_records:
            raise FaultError('campaign source limit')
        action=campaign.model if selected(campaign,record,affected) else 'none'
        if action!='none':affected+=1
        count=0 if action=='omit' else 1+campaign.extra_copies if action=='duplicate' else 1
        if output_seq+count>campaign.max_outputs:
            raise FaultError('campaign output limit')
        payload=record.payload
        if action=='alter':
            payload=dict(payload)
            value=payload['movement_micro_pct']+campaign.movement_delta
            if not -(1<<63)<=value<(1<<63):
                raise FaultError('altered movement overflow')
            payload['movement_micro_pct']=value
        if collect is not None:collect(record,action,count)
        if visit is not None:visit(record,action)
        for copy in range(count):
            if cancelled.is_set():
                from .capture_models import CaptureCancelledError
                raise CaptureCancelledError('fault campaign cancelled')
            output_seq+=1
            yield _FaultRecord(output_seq,record.logical_ns,record.kind,payload,
                               record.capture_id,record.session_id,record.generation,
                               record,copy,f'{action}-v1' if action!='none' else None)


class _PlanBuilder:
    def __init__(self,campaign):
        self.campaign=campaign
        self.counts=dict(none=0,omit=0,alter=0,duplicate=0)
        self.outputs=self.extra=0
        self.history=[]
        self.digest=hashlib.sha256()

    def collect(self,record,action,outputs):
        self.counts[action]+=1
        self.outputs+=outputs
        self.extra+=max(0,outputs-1)
        self.digest.update(json.dumps([record.seq,record.logical_ns,action,outputs],separators=(',',':')).encode('ascii')+b'\n')
        if action!='none' and len(self.history)<self.campaign.max_history:
            self.history.append(FaultDecision(record.seq,record.logical_ns,action,outputs))

    def freeze(self):
        c=self.counts
        return FaultPlan(sum(c.values()),c['none'],c['omit'],c['alter'],c['duplicate'],
                         self.outputs,self.extra,self.digest.hexdigest(),tuple(self.history))
