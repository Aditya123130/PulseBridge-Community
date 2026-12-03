"""Actual SDK experiments and bounded evidence collectors; no live mutation."""
from dataclasses import asdict, fields
import hashlib
import math
import threading
import time
import uuid
from typing import Any
from .capture_models import CaptureSummary
from .diagnostic_inputs import observe
from .diagnostic_models import DiagnosticConfig, DiagnosticObservation
from .diagnostics import DiagnosticEngine
from .fault_models import FaultCampaign, FaultEvent, FaultStatus
from .faults import FaultSession
from .observability import ObservabilitySnapshot
from .replay import ReplaySession
from .replay_models import ReplayConfig, ReplayEvent, ReplayError, ReplayTimeout
from .replay_source import ReplaySource
from .research_models import (ExperimentResult, ResearchError, canonical_json, plain,
                              SOURCE_COUNTS, OUTPUT_COUNTS)
from .version import __version__


def _diagnostics(snapshot: Any) -> dict[str, Any]:
    if snapshot is None:
        return dict(findings=[], accounting={}, fingerprint=None)
    return dict(findings=[{field.name: plain(getattr(finding, field.name))
                           for field in fields(finding)} for finding in snapshot.findings],
                accounting={field.name: getattr(snapshot, field.name) for field in fields(snapshot)
                            if field.name not in ('findings', 'fingerprint')},
                fingerprint=snapshot.fingerprint)


def _metric(value, population, *, unit='ns', clock='host_performance', samples: int | None=1):
    return dict(value=value, unit=unit, population=population, clock_domain=clock, samples=samples)


class ResultCollector:
    """One externally serialized run; actual outputs are hashed, never retained."""
    def __init__(self, campaign=None, *, config=None):
        if campaign is not None and type(campaign) is not FaultCampaign:
            raise ResearchError('invalid_campaign')
        self.campaign: Any = campaign
        self.config = config if config is not None else ReplayConfig()
        if type(self.config) is not ReplayConfig:
            raise ResearchError('invalid_configuration')
        self._hash = hashlib.sha256(b'PulseBridge-experiment-output-v1\0')
        self._observed = 0
        self._run_id = self._source_ids = self._last_key = None

    def add(self, event):
        if type(event) not in (ReplayEvent, FaultEvent):
            raise ResearchError('unsupported_output')
        derived = type(event) is FaultEvent
        if derived != (self.campaign is not None) or derived and (event.campaign_id != self.campaign.campaign_id or event.spec_sha256 != self.campaign.spec_sha256):
            raise ResearchError('campaign_owner_mismatch')
        record = event.original if isinstance(event, FaultEvent) else event.record
        key = (record.seq, event.copy_index if derived else 0)
        identities = (record.capture_id, record.session_id, record.generation)
        if self._run_id is not None and (self._run_id != event.replay_id or self._source_ids != identities):
            raise ResearchError('output_owner_mismatch')
        if self._last_key is not None and key <= self._last_key:
            raise ResearchError('output_order')
        wire = dict(capture_id=record.capture_id, session_id=record.session_id,
                    generation=record.generation, seq=record.seq, kind=record.kind,
                    logical_ns=event.effective_ns if derived else record.logical_ns,
                    copy_index=key[1], payload=plain(event.payload if derived else record.payload))
        encoded = canonical_json(wire, max_bytes=131072)
        self._hash.update(str(len(encoded)).encode('ascii') + b':' + encoded)
        self._observed += 1
        self._run_id, self._source_ids, self._last_key = event.replay_id, identities, key

    def finish(self, status: Any, *, diagnostics=None, measurements=None, cleanup_complete=False):
        if status.source is None:
            raise ResearchError('source_not_validated')
        provenance = status.source
        identities = (provenance.capture_id, provenance.session_id, provenance.generation)
        if self._run_id is not None and (status.replay_id != self._run_id or identities != self._source_ids):
            raise ResearchError('output_owner_mismatch')
        fault = isinstance(status, FaultStatus)
        if fault != (self.campaign is not None):
            raise ResearchError('campaign_owner_mismatch')
        if fault and status.campaign_id != self.campaign.campaign_id:
            raise ResearchError('campaign_owner_mismatch')
        if fault:
            source_counts = dict(eligible=status.source_eligible, unvisited=status.source_unvisited,
                                 unmodified=status.source_unmodified, omitted=status.source_omitted,
                                 altered=status.source_altered, duplicated=status.source_duplicated)
        else:
            source_counts = dict(eligible=provenance.records, unvisited=provenance.records-status.records_read,
                                 unmodified=status.records_read, omitted=0, altered=0, duplicated=0)
        output_counts = {name: getattr(status, name) for name in OUTPUT_COUNTS if name != 'duplicates'}
        output_counts['duplicates'] = status.duplicates_admitted if fault else 0
        source = dict(sha256=provenance.sha256, capture_id=provenance.capture_id,
                      session_id=provenance.session_id, generation=provenance.generation,
                      records=provenance.records, mode='decoded', protocol_version=3,
                      clock_domain='capture_logical_ns', configuration_digest=None,
                      device_provenance='unavailable', workload_id=provenance.sha256)
        execution = {name: getattr(status, name) for name in ('state', 'complete', 'exhausted', 'primary_error', 'shutdown_error', 'cleanup_error')}
        execution['cleanup_complete'] = bool(cleanup_complete)
        parameters = self.campaign.to_dict() if fault else asdict(self.config)
        if fault:
            parameters['replay_config'] = asdict(self.config)
        return ExperimentResult.create(
            experiment_id=status.replay_id, kind='fault' if fault else 'replay', source=source,
            configuration=dict(engine='fault' if fault else 'replay', parameters=parameters),
            source_counts=source_counts, output_counts=output_counts, execution=execution,
            output=dict(sha256=self._hash.hexdigest(), observed=self._observed,
                        complete=bool(status.complete and self._observed == status.delivered)),
            diagnostics=_diagnostics(diagnostics), measurements=measurements or {}, sdk_version=__version__)


class _RunOwner:
    def __init__(self, run):
        self.run = run

    def close(self, timeout=0.5):
        try:
            status = self.run.close(timeout=timeout)
        except Exception:
            return False
        return status.state == 'closed' and not status.worker_alive


def execute_experiment(path, *, campaign=None, cancel_event=None, timeout=20):
    """Finite execution; pending cleanup remains owned through ResearchError.owner."""
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 300:
        raise ResearchError('invalid_timeout')
    if cancel_event is None:
        cancel_event = threading.Event()
    if not isinstance(cancel_event, threading.Event):
        raise ResearchError('invalid_cancellation')
    collector = ResultCollector(campaign)
    run: Any = FaultSession(ReplaySource(path), campaign=campaign) if campaign is not None else ReplaySession(ReplaySource(path))
    owner = _RunOwner(run)
    begin, cpu, deadline = time.perf_counter_ns(), time.process_time_ns(), time.monotonic() + timeout
    error = None
    status = None
    try:
        if cancel_event.is_set():
            raise ResearchError('cancelled')
        run.prepare(timeout=timeout)
        run.start()
        while True:
            if cancel_event.is_set():
                run.cancel()
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ResearchError('experiment_timeout')
            try:
                event = run.read(min(0.1, remaining))
            except ReplayTimeout:
                continue
            if event is None:
                break
            collector.add(event)
        status = run.status()
        if status.primary_error is not None or status.cleanup_error is not None:
            raise ResearchError('experiment_failed')
    except KeyboardInterrupt:
        cancel_event.set()
        run.cancel()
        status = run.status()
        if status.source is None:
            error = ResearchError('cancelled')
    except ResearchError as failure:
        error = failure
    except (ReplayError, OSError, ValueError):
        error = ResearchError('experiment_failed')
    finally:
        try:
            cleaned = owner.close(timeout=min(timeout, 5))
        except KeyboardInterrupt:
            cancel_event.set()
            cleaned = False
        except (ReplayError, OSError):
            cleaned = False
    if not cleaned:
        raise ResearchError('cleanup_pending', owner=owner) from None
    if error is not None:
        raise error
    if status is None:
        raise ResearchError('experiment_failed')
    wall = time.perf_counter_ns() - begin
    used_cpu = time.process_time_ns() - cpu
    engine = DiagnosticEngine(DiagnosticConfig(max_findings=32, max_sources=1))
    stamp = time.monotonic_ns()
    diagnosis = engine.evaluate(observe(status, timestamp_ns=stamp), now_ns=stamp)
    return collector.finish(status, diagnostics=diagnosis, cleanup_complete=True,
                            measurements=dict(wall_ns=_metric(wall, 'prepare_execute_and_cleanup'),
                                              cpu_ns=_metric(used_cpu, 'prepare_execute_and_cleanup', clock='process_cpu')))


def result_from_observation(value: Any, *, workload_id=None):
    """Descriptive observation adapters preserve unknown populations as null."""
    source: dict[str, Any] = dict(sha256=None, capture_id=None, session_id=None, generation=None,
                  records=None, mode='observation', protocol_version=None,
                  clock_domain='host_monotonic', configuration_digest=None,
                  device_provenance='unavailable', workload_id=workload_id)
    src: dict[str, Any] = {name: None for name in SOURCE_COUNTS}
    out: dict[str, Any] = {name: None for name in OUTPUT_COUNTS}
    measurements = {}
    state, complete = 'observed', False
    if isinstance(value, ObservabilitySnapshot):
        kind = 'acquisition'
        source.update(session_id=value.session_id, generation=value.generation,
                      device_provenance={'software_fixture':'simulated', 'physical_usb':'live'}.get(value.source_kind, 'unavailable'))
        for field in fields(value.metrics):
            measurements[field.name] = _metric(getattr(value.metrics, field.name), 'generation_sample_dispositions', unit='records', clock='host_monotonic', samples=None)
        for name, rate in list(sorted(value.rates.items()))[:4]:
            measurements['rate_' + name] = _metric(rate.per_second,
                'generation_' + name + '_window_ns_' + str(rate.window_ns),
                unit='per_second', samples=rate.count)
        for name, timing in list(sorted(value.timings.items()))[:4]:
            measurements['timing_' + name] = _metric(timing.p50_ns,
                'recent_' + name + '_p50_window_ns_' + str(timing.window_ns), samples=timing.count)
        out.update(delivered=value.metrics.delivered, discarded=value.metrics.discarded, pending=value.metrics.queued)
        observation = observe(value)
    elif isinstance(value, CaptureSummary):
        kind = 'capture'
        source.update(capture_id=value.capture_id, session_id=value.session_id, generation=value.generation,
                      records=value.records, mode='decoded' if not value.legacy else 'observation')
        src['eligible'] = value.records
        state, complete = ('verified' if value.complete else 'incomplete'), value.complete
        observation = observe(value, timestamp_ns=time.monotonic_ns()) if value.capture_id is not None else None
    elif isinstance(value, DiagnosticObservation):
        kind = 'diagnostic'
        source.update(session_id=value.identities.get('session_id'), generation=value.generation,
                      device_provenance={'simulated':'simulated', 'live':'live', 'imported':'imported'}.get(value.provenance, 'historical'))
        observation = value
        source['clock_domain'] = value.clock_domain
    else:
        raise ResearchError('unsupported_observation')
    engine = DiagnosticEngine(DiagnosticConfig(max_findings=32, max_sources=1))
    diagnosis = None
    if observation is not None:
        diagnosis = engine.evaluate(observation, now_ns=observation.timestamp_ns if observation.clock_domain == 'logical' else max(time.monotonic_ns(), observation.timestamp_ns))
    return ExperimentResult.create(experiment_id=str(uuid.uuid4()), kind=kind, source=source,
        configuration=None, source_counts=src, output_counts=out,
        execution=dict(state=state, complete=complete, exhausted=False, primary_error=None,
                       shutdown_error=None, cleanup_error=None, cleanup_complete=True),
        output=dict(sha256=None, observed=0, complete=False), diagnostics=_diagnostics(diagnosis),
        measurements=measurements, sdk_version=__version__)
