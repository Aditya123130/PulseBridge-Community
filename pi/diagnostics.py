"""Synchronous bounded comparison owner. No workers, IO, clocks or user callbacks."""
from collections import OrderedDict
from dataclasses import fields, replace
import threading
from .diagnostic_models import (DiagnosticConfig,DiagnosticObservation,DiagnosticFinding,
                                DiagnosticSnapshot,digest,integer)
from .diagnostic_rules import CATALOG, COUNTERS, FAULT_SOURCE, condition


# Finding fields contain only validated immutable scalars and tuples. A direct
# projection preserves JSON/fingerprint bytes without recursively copying each
# retained value on every evaluation. No observation or finding is cached here.
_FINDING_FIELDS = tuple(field.name for field in fields(DiagnosticFinding))


class DiagnosticEngine:
    """Evaluate explicit snapshots. Missing evidence is unknown, not recovery."""
    def __init__(self,config=None):
        if config is not None and type(config) is not DiagnosticConfig:raise ValueError('DiagnosticConfig required')
        self._config=DiagnosticConfig() if config is None else config
        self._lock=threading.Lock()
        self._sources={}
        self._findings=OrderedDict()
        self._counts=dict.fromkeys(('received','accepted','rejected','evaluations','not_applicable',
                                   'skipped','generated','deduplicated','evicted','resolved'),0)
        self._high_water=0

    @property
    def config(self):return self._config

    def evaluate(self,observation,*,now_ns):
        # Public mappings and clocks are validated/detached before taking ownership lock.
        try:
            if type(observation) is not DiagnosticObservation:raise ValueError('DiagnosticObservation required')
            integer('now_ns',now_ns)
            if now_ns<observation.timestamp_ns:raise ValueError('future observation')
            canonical=observation.to_dict();signature=digest(canonical)
        except ValueError:
            with self._lock:self._counts['received']+=1;self._counts['rejected']+=1
            raise
        key=(observation.kind,observation.source_id)
        with self._lock:
            self._counts['received']+=1
            old=self._sources.get(key)
            try:
                if old is None and len(self._sources)>=self.config.max_sources:raise ValueError('source owner limit; reset explicitly')
                if old is not None:
                    prior,old_sig,old_now,baseline,prior_reset,prior_reset_evidence=old
                    if observation.clock_domain!=prior.clock_domain or observation.provenance!=prior.provenance or observation.identities!=prior.identities:
                        raise ValueError('source provenance/clock identity changed; use a new source_id or reset')
                    if observation.generation<prior.generation or now_ns<old_now:raise ValueError('out of order generation/evaluation')
                    if observation.generation==prior.generation and (observation.timestamp_ns<prior.timestamp_ns or (observation.timestamp_ns==prior.timestamp_ns and signature!=old_sig)):
                        raise ValueError('out of order or contradictory equal-time observation')
            except ValueError:
                self._counts['rejected']+=1
                raise
            reset=False
            reset_evidence=()
            baseline={}
            if old is not None:
                prior=old[0]
                if observation.generation>prior.generation:
                    for identity,finding in tuple(self._findings.items()):
                        if identity[:2]==key and finding.state not in ('resolved','superseded'):
                            self._findings[identity]=replace(finding,state='superseded')
                else:
                    baseline=old[3].copy()
                    if signature==old[1]:reset,reset_evidence=old[4],old[5]
                    else:
                        reset_evidence=tuple(pair for name,value in sorted(observation.values.items()) if name in COUNTERS and type(value) is int and name in baseline and value<baseline[name] for pair in ((name+'.previous',baseline[name]),(name+'.current',value)))
                        reset=bool(reset_evidence)
            stale=now_ns-observation.timestamp_ns>self.config.max_age_ns
            baseline.update({name:value for name,value in observation.values.items() if name in COUNTERS and type(value) is int})
            self._sources[key]=(observation,signature,now_ns,baseline,reset,reset_evidence)
            self._counts['accepted']+=1
            for rule in CATALOG:
                if rule.rule_id not in self.config.rules:continue
                self._counts['evaluations']+=1
                if observation.kind not in rule.kinds:
                    self._counts['not_applicable']+=1;continue
                identity=(*key,observation.generation,rule.rule_id)
                previous=self._findings.get(identity)
                result=condition(rule,observation,self.config,stale,reset)
                if result is None:
                    self._counts['skipped']+=1
                    if previous is not None and previous.state!='superseded':self._findings[identity]=replace(previous,state='unknown')
                    continue
                if not result:
                    if previous is not None and previous.state not in ('resolved','superseded'):
                        required=rule.required+(FAULT_SOURCE if rule.rule_id=='replay_accounting' and observation.kind=='fault' else ())
                        evidence=tuple((name,observation.values.get(name)) for name in required)
                        if rule.rule_id=='stale':evidence=(('delivery_age_ns',now_ns-observation.timestamp_ns),)
                        elif rule.rule_id=='counter_reset':evidence=(('reset_detected',False),)
                        self._findings[identity]=replace(previous,state='resolved',last_ns=observation.timestamp_ns,evidence=evidence)
                        self._counts['resolved']+=1
                    continue
                required=rule.required
                if rule.rule_id=='replay_accounting' and observation.kind=='fault':required+=FAULT_SOURCE
                evidence=tuple((name,observation.values.get(name)) for name in required)
                threshold=()
                if rule.rule_id=='queue_pressure':threshold=(('queue_pressure_ppm',self.config.queue_pressure_ppm),)
                elif rule.rule_id=='stale':
                    threshold=(('max_age_ns',self.config.max_age_ns),);evidence=(('delivery_age_ns',now_ns-observation.timestamp_ns),)
                elif rule.rule_id=='counter_reset':
                    evidence=reset_evidence
                finding=DiagnosticFinding(digest([*identity,observation.provenance,observation.clock_domain,dict(observation.identities),rule.version]),rule.rule_id,rule.version,
                    observation.source_id,observation.generation,observation.provenance,observation.clock_domain,tuple(sorted(observation.identities.items())),
                    rule.severity,'observed_condition','active',previous.first_ns if previous else observation.timestamp_ns,
                    observation.timestamp_ns,evidence,threshold,rule.explanation,rule.limitations,rule.action)
                if previous is None:
                    self._counts['generated']+=1
                    if len(self._findings)==self.config.max_findings:
                        self._findings.popitem(last=False);self._counts['evicted']+=1
                else:self._counts['deduplicated']+=1
                self._findings[identity]=finding
                self._high_water=max(self._high_water,len(self._findings))
            return self._snapshot_locked()

    def snapshot(self):
        with self._lock:return self._snapshot_locked()

    def reset(self):
        """Explicitly forget bounded owners/findings, preserving cumulative accounting."""
        with self._lock:
            self._counts['evicted']+=len(self._findings)
            self._findings.clear();self._sources.clear()

    def _snapshot_locked(self):
        findings=tuple(self._findings.values())
        fingerprint=digest({'config':self.config.to_dict(),'findings':[{name:getattr(value,name) for name in _FINDING_FIELDS} for value in findings]})
        return DiagnosticSnapshot(findings,**self._counts,retained=len(findings),sources=len(self._sources),
                                  high_water_findings=self._high_water,fingerprint=fingerprint)
