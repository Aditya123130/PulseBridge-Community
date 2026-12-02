"""Fixed version-one evidence predicates. No executable user rule definitions."""
from dataclasses import dataclass
from .diagnostic_models import RULE_IDS


@dataclass(frozen=True,slots=True)
class Rule:
    rule_id: str
    kinds: tuple[str,...]
    required: tuple[str,...]
    severity: str
    explanation: str
    limitations: str
    action: str
    version: int = 1


ALL=('acquisition','capture','replay','fault','capture_integrity')
CATALOG=(
 Rule('queue_pressure',('acquisition',),('capacity','occupancy'),'warning',
      'Observed queue occupancy meets the configured engineering threshold.',
      'One snapshot does not establish duration, CPU capacity or a device failure.',
      'Inspect consumer progress and repeated queue snapshots.'),
 Rule('loss',('acquisition',),('dropped','discarded'),'warning',
      'Generation totals include dropped or explicitly discarded samples.',
      'Totals do not identify new loss since the previous evaluation or establish insufficient CPU.',
      'Inspect queue policy, lifecycle and consumer accounting.'),
 Rule('protocol_abnormality',('acquisition',),('decode_failures','integrity_failures'),'warning',
      'Generation counters contain decoding or integrity abnormalities.',
      'Counters do not establish electrical interference or a physical root cause.',
      'Inspect bounded protocol evidence and transport logs.'),
 Rule('capture_failure',('capture',),('failed','primary_error','shutdown_error','cleanup_error'),'error',
      'Capture status reports a writer, shutdown or cleanup problem.',
      'Status alone does not identify filesystem or hardware cause; shutdown error is not necessarily timeout.',
      'Preserve the capture and inspect writer and cleanup error codes.'),
 Rule('capture_accounting',('capture',),('offered','admitted','rejected','written','failed','discarded','pending'),'error',
      'A capture disposition equation does not reconcile.',
      'Imported observations may be inconsistent; no original evidence is changed.',
      'Compare a coherent CaptureHandle.status snapshot with its writer evidence.'),
 Rule('replay_failure',('replay','fault'),('state','complete','primary_error','shutdown_error','cleanup_error'),'warning',
      'Replay reports cancellation, incomplete terminal status or an execution/shutdown/cleanup problem.',
      'Cancellation can be intentional and is not physical device failure.',
      'Inspect the explicit control action and owned replay error status.'),
 Rule('replay_accounting',('replay','fault'),('eligible','not_executed','admitted','delivered','discarded','pending','complete'),'error',
      'Replay output/source accounting or successful completion does not reconcile.',
      'Fault planned outputs and original source records are distinct populations.',
      'Compare the coherent status against its separate source/output equations.'),
 Rule('intentional_fault',('fault',),('source_omitted','source_altered','source_duplicated'),'info',
      'The controlled experiment reports intentional decoded transformations.',
      'Experimental disposition is not spontaneous hardware failure or independently detected payload damage.',
      'Compare original evidence and the identified campaign specification.'),
 Rule('integrity_unverified',('capture_integrity',),('integrity_verified',),'warning',
      'Capture integrity is not verified in the supplied summary.',
      'Unverified integrity does not establish corruption; incomplete capture is a separate condition.',
      'Run the strict capture reader and preserve its actual result.'),
 Rule('stale',ALL,(),'info','The observation is older than the configured delivery-age limit.',
      'Delivery age is not time since last device activity; clock domain is caller-declared.',
      'Obtain a fresh coherent observation in the same clock domain.'),
 Rule('counter_reset',ALL,(),'info','A comparable cumulative counter decreased within one generation.',
      'A decrease invalidates continuity; it does not establish recovery or a device restart.',
      'Inspect counter lifecycle and use the new sample as the next comparison baseline.'),
)
assert tuple(rule.rule_id for rule in CATALOG)==RULE_IDS
COUNTERS=frozenset({'dropped','discarded','decode_failures','integrity_failures','offered','admitted',
                    'rejected','written','failed','delivered','source_unmodified','source_omitted',
                    'source_altered','source_duplicated','duplicates_admitted'})
FAULT_SOURCE=('source_eligible','source_unvisited','source_unmodified','source_omitted','source_altered','source_duplicated')


def condition(rule,observation,config,stale,reset):
    """Return True/False for supported complete evidence, None for unknown."""
    name=rule.rule_id;v=observation.values
    if name=='stale':return stale
    if name=='counter_reset':return reset
    if stale or reset or any(k not in v or (v[k] is None and k not in ('primary_error','shutdown_error','cleanup_error')) for k in rule.required):return None
    if name=='queue_pressure':
        if v['capacity']==0 or v['occupancy']>v['capacity']:return None
        return v['occupancy']*1_000_000 >= v['capacity']*config.queue_pressure_ppm
    if name=='loss':return v['dropped']>0 or v['discarded']>0
    if name=='protocol_abnormality':return v['decode_failures']>0 or v['integrity_failures']>0
    if name=='capture_failure':return v['failed']>0 or any(v[k] is not None for k in ('primary_error','shutdown_error','cleanup_error'))
    if name=='capture_accounting':return v['offered']!=v['admitted']+v['rejected'] or v['admitted']!=v['written']+v['failed']+v['discarded']+v['pending']
    if name=='replay_failure':return v['state'] in ('cancelled','failed') or (v['state']=='closed' and not v['complete']) or any(v[key] is not None for key in ('primary_error','shutdown_error','cleanup_error'))
    if name=='replay_accounting':
        mismatch=v['eligible']!=v['not_executed']+v['admitted'] or v['admitted']!=v['delivered']+v['discarded']+v['pending']
        if observation.kind=='fault':
            if any(v.get(k) is None for k in FAULT_SOURCE):return None
            mismatch |= v['source_eligible']!=sum(v[k] for k in FAULT_SOURCE[1:])
            mismatch |= v['complete'] and v['source_unvisited']!=0
        return mismatch or (v['complete'] and (v['not_executed']!=0 or v['pending']!=0 or v['discarded']!=0))
    if name=='intentional_fault':return any(v[k]>0 for k in rule.required)
    return not v['integrity_verified']
