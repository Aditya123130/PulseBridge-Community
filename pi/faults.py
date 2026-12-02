"""Opt-in decoded reliability experiments; never mutate original evidence."""
from dataclasses import dataclass, fields
from typing import Callable, cast
from .capture_models import CaptureCancelledError
from .replay import ReplaySession
from .replay_source import ReplaySource
from .fault_models import FaultCampaign, FaultError, FaultEvent, FaultStatus, FaultPlan
from .fault_transform import _PlanBuilder, transform, event_bytes
from .replay_models import ReplayProvenance


@dataclass(frozen=True,slots=True)
class _FaultSource(ReplaySource):
    campaign: FaultCampaign
    replay_id: str

    def _prepare(self,config,cancelled,own,progress):
        original=ReplaySource._prepare(self,config,cancelled,own,progress)
        prepared=_FaultPrepared(original,self.campaign,None)
        own(prepared)
        plan=_PlanBuilder(self.campaign)
        prepared.reader=original.records(cancelled)
        transformed=transform(prepared.reader,self.campaign,cancelled,collect=plan.collect)
        try:
            for record in transformed:
                if event_bytes(record,self.campaign,self.replay_id,original.origin_ns)>config.max_pending_bytes:
                    raise FaultError('derived output exceeds byte budget')
        finally:
            try:
                transformed.close()
            finally:
                prepared.close_reader()
        frozen=plan.freeze()
        if frozen.source_records!=cast(ReplayProvenance,original.provenance).records:
            raise FaultError('source plan mismatch')
        prepared.plan=frozen
        own(prepared)
        return prepared


class _FaultPrepared:
    def __init__(self,original,campaign,plan: FaultPlan | None):
        self.original,self.campaign,self.plan=original,campaign,plan
        self.path,self.provenance,self.origin_ns=original.path,original.provenance,original.origin_ns
        self.visit: Callable | None=None
        self.reader=None
        self.reader_closed=True
        self.original_closed=False

    def records(self,cancelled):
        self.reader=self.original.records(cancelled)
        self.reader_closed=False
        try:
            yield from transform(self.reader,self.campaign,cancelled,visit=self.visit)
        finally:
            self.close_reader()

    def close_reader(self):
        if self.reader is not None:
            self.reader.close()
            self.reader=None
            self.reader_closed=True

    def close(self):
        failed=False
        try:
            self.close_reader()
        except Exception:
            failed=True
        try:
            if not self.original_closed:
                self.original.close()
                self.original_closed=True
        except Exception:
            failed=True
        if failed:
            raise FaultError('fault snapshot cleanup failed')


class FaultSession(ReplaySession):
    """One explicit campaign on one validated source using the replay worker.

    Source visits and experimental output admissions are distinct populations.
    Original provenance is preserved; every exposed event is explicitly derived.
    The private hooks are fixed internal implementations, not plugin callbacks.
    """
    def __init__(self,source,*,campaign,config=None):
        if not isinstance(campaign,FaultCampaign):
            raise TypeError('campaign must be FaultCampaign')
        self._campaign=campaign
        self._plan=None
        self._visits=dict(none=0,omit=0,alter=0,duplicate=0)
        self._last_source=None
        self._duplicates_admitted=0
        ReplaySession.__init__(self,source,config=config)
        self.source=_FaultSource(source.path,campaign,self.replay_id)

    @property
    def campaign(self):
        return self._campaign

    def status(self) -> FaultStatus:
        with self._condition:
            return self._status_locked()

    def _own(self,prepared):
        if isinstance(prepared,_FaultPrepared):
            prepared.visit=self._visit_source
            with self._condition:
                self._plan=prepared.plan
        ReplaySession._own(self,prepared)

    def _visit_source(self,record,action):
        with self._condition:
            if self._cancel.is_set():
                raise CaptureCancelledError('fault owner cancelled')
            self._visits[action]+=1
            self._last_source=record.seq

    def _output_size(self,record):
        return event_bytes(record,self.campaign,self.replay_id,self._origin)

    def _event_locked(self,record):
        return FaultEvent(self.replay_id,1,self.campaign.campaign_id,self.campaign.spec_sha256,
                          f'{self.campaign.campaign_id}/{self.replay_id}/{record.seq}',
                          record.seq,record.original,record.payload,record.logical_ns,
                          record.logical_ns-self._origin,record.copy_index,record.transformation)

    def _admitted_locked(self,record):
        if record.copy_index:
            self._duplicates_admitted+=1

    def _status_locked(self):
        base=ReplaySession._status_locked(self)
        values={f.name:getattr(base,f.name) for f in fields(base)}
        plan=self._plan
        source_count=base.source.records if base.source else None
        values['eligible']=plan.outputs if plan is not None and source_count is not None else None
        values['not_executed']=values['eligible']-base.admitted if values['eligible'] is not None else None
        return FaultStatus(**values,campaign_id=self.campaign.campaign_id,
                           spec_sha256=self.campaign.spec_sha256,source_eligible=source_count,
                           source_unvisited=source_count-sum(self._visits.values()) if source_count is not None else None,
                           source_unmodified=self._visits['none'],source_omitted=self._visits['omit'],
                           source_altered=self._visits['alter'],source_duplicated=self._visits['duplicate'],
                           last_source_sequence=self._last_source,
                           planned_outputs=plan.outputs if plan is not None else None,
                           planned_duplicates=plan.extra_outputs if plan is not None else None,
                           duplicates_admitted=self._duplicates_admitted,
                           plan_decision_sha256=plan.decision_sha256 if plan is not None else None,
                           decisions=plan.decisions if plan is not None else ())
