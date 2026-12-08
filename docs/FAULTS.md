# Controlled decoded fault campaigns

Fault contract and algorithm version1 are explicitly opt-in local reliability
experiments on complete, strictly validated decoded capture schema1. They do not
touch live acquisition, rewrite source integrity metadata, or simulate physical
USB/UART/electrical failures. Every FaultEvent is derived experimental data.
This delivered V8.3 contract remains unchanged by the unpublished V8.4 work;
see [version-specific status](V84_STATUS.md).

```python
from pulsebridge import FaultCampaign, FaultSession, ReplaySource

campaign = FaultCampaign(model='duplicate', seed=42, probability_ppm=500000,
                         extra_copies=1, max_outputs=100000)
with FaultSession(ReplaySource('recording.jsonl'), campaign=campaign) as session:
    session.start()
    while (event := session.read(5)) is not None:
        print(event.original.seq, event.copy_index, event.output_id,
              event.effective_ns, dict(event.payload))
    result = session.status()
    assert result.complete
    print(result.source_duplicated, result.duplicates_admitted)
```

Run the installed example with `python -m pulsebridge.fault_example INPUT.jsonl`.
It validates a complete capture, runs the same explicit seeded campaign twice and
compares logical projections and decision digests. Independent replay UUIDs are
excluded from reproducibility comparisons. Existing ReplaySession is unchanged
by default; no-fault experiments additionally use a derived envelope but preserve
the original record, payload, sequence, time and relative-time projection.

## Models and selection

Each campaign supports exactly one of `none`, `omit`, `duplicate`, `alter`.
Composition, delay, reordering, synthetic discontinuities, raw-parser injection,
diagnostics and Studio controls are not implemented. Unsupported models, extra
mapping keys and executable expressions are rejected, not interpreted.

The source population is every validated selected capture record, including
lifecycle records. `none` never selects faults. Other models use inclusive source
sequence and original logical-time ranges, plus an optional bounded sequence
target set. Empty targets means all records in range. Target tuples are copied,
sorted, deduplicated by rejection and limited to1024 entries. Alter applies only
to sample records. Eligible selection candidates are visited in original source
order until max_affected selections have applied; later records remain unchanged.

For each candidate compute SHA-256 over ASCII bytes `PulseBridge-fault-v1`, one
zero byte, seed as unsigned64 big-endian8bytes, then original source sequence as
unsigned64 big-endian8bytes. Interpret the first8digest bytes as unsigned big
endian x. Select when `x < floor(2**64 * probability_ppm / 1000000)`. Probability
0 selects none;1000000 selects all candidates within caps. No global random state,
Python random implementation, set iteration order, campaign UUID, OS scheduling or
mutable external callback participates in selection. Algorithm version1 is stable
across supported Python3.10–3.14. A new version would require explicit vectors.

Omit emits zero outputs for selected source records. Duplicate emits the ordinary
copy with copy_index0 plus1–4 extra copies, sharing the immutable original record
identity but distinct output_sequence/output_id. Alter adds movement_delta to
sample movement_micro_pct using checked signed-int64 arithmetic. Overflow rejects
preparation, never clamps. Delta0 is an applied alteration rule with unchanged
value bits, and is still recorded as altered. Lifecycle values are never modified.

## Identity and logical clock

FaultCampaign is immutable and the session's campaign binding is read-only.
campaign_id must be a canonical UUID; default is a new UUID. A canonical sorted
JSON configuration digest includes all explicit defaults and campaign identity.
It identifies the exact specification; changing campaign_id changes that digest
but cannot change fault selection. Mapping input is strict and detached from
caller lists. Multiple rule lists or expression fields are unsupported.

Every output retains original CaptureRecord with capture UUID, acquisition
session UUID, original generation, source sequence, original timestamp and original
payload. FaultEvent also exposes replay UUID/run_generation1, campaign UUID,
configuration digest, unique output sequence/ID, copy index, transformation tag,
immutable derived payload and derived=True/version1. output_id is
`campaign_id/replay_id/output_sequence`; duplicate copies cannot reuse an ID.
Source file SHA-256/full provenance remain in the session's source status. These
records do not claim authenticated authorship or real transport failure.

Effective delivery time equals original logical_ns for all implemented models.
Equal timestamps follow original sequence then copy index. Omitted records do
not create timestamps. elapsed_ns uses the original capture origin, so omitting
early records can make the first emitted elapsed_ns positive. No wall pacing or
delay queue exists. Logical fields remain uint64; alteration never changes clocks.

## Preflight, bounds and lifecycle

The ordinary replay source creates and fully verifies a private owned snapshot.
A bounded preflight transform pass freezes planned counts, a full decision digest
and the first max_history affected decisions, and checks every complete derived
event envelope against the output-byte budget. This includes original+derived
payloads, identifiers, transformation tags, time fields and fixed schema metadata.
No output escapes before all preflight checks finish. Original source bytes are
never changed; no derived capture or fabricated source hash chain is created.

Defaults: max_affected/max_source_records/max_outputs1000000, max_history64,
queue1024records/8MiB from ReplayConfig, and existing ReaderLimits. Configured
limits: max_affected/max_source_records<=1000000, max_outputs<=5000000,
max_history<=1024, duplication extra_copies<=4. ReplayConfig's input limits may
be tighter. A campaign-source or output limit fails preparation rather than
silently truncating. An oversized derived event rejects preparation, preventing
permanent backpressure. There is one fixed bounded rule, no retained full history,
no reordering/delay buffers and no extra execution worker beyond ReplaySession.
One bounded derived record can be staged outside the queue; serialization/parser
temporaries and fixed metadata are separately bounded. Encoded bytes are not an
exact Python heap or RSS ceiling. Preflight work can be substantial within its
bounds; cancellation checks occur between bounded records/outputs and IO calls.

Replay start/step/advance_to/pause/resume/read/cancel/close semantics are inherited.
Step admits one experimental output, potentially visiting multiple omissions.
Advance horizons constrain output admission, not source visitation: omitted or
lookahead records may be visited beyond a horizon without advancing the emitted
clock. All-omission input can finish with no output clock. Queue pressure blocks
admission; it does not silently drop. A timed-out bounded command remains owned.
No user consumer callback executes under internal locks. Consumers use context
cleanup if their own processing raises.

One owner is single-use; replacements have separate UUIDs, queues, snapshots and
campaign state. Cancellation fences source visits and output admission. Failed
iterator and snapshot cleanup are attempted independently, with failed resources
retained for later close retry. Finite waits cannot kill arbitrary filesystem IO.

## Separate conservation equations

After successful preflight, let S be original validated source records and P be
planned experimental outputs:

```text
S = source_unvisited + source_unmodified + source_omitted
    + source_altered + source_duplicated
P = not_executed + admitted
admitted = delivered + discarded + pending
```

Source disposition happens once on a source visit, even if cancellation occurs
before its first output or between duplicates. Planned extras are not admissions:
planned_duplicates reports preflight extra copies; duplicates_admitted counts
actual extra-copy queue admissions. admitted/processed count generated queue
outputs, delivered means returned by read, and discarded means queued outputs
explicitly removed by cancellation/failure. A staged/unvisited output remains
not_executed. No supported model intentionally rejects an output after admission;
preflight invalidity fails before qualification, while runtime failure preserves
the untouched planned suffix and discards pending admitted output. No failed
output population is invented for callbacks that do not exist.

source_eligible is S, not the narrower probability-filter candidate population.
The inherited eligible/not_executed fields describe P in FaultStatus; source
provenance records still describes S. Do not merge those populations. Decisions
are a bounded preflight prefix (not execution history); plan_decision_sha256 hashes
every canonical `[source_seq,original_logical_ns,action,planned_output_count]` JSON
array plus newline in original order. Runtime visit counters show actual progress.

Complete requires exhausted execution, every planned output delivered, no failure
or cancellation, and successful cleanup. Omission is intentional source disposition
and can complete successfully; cancellation is not successful reproduction. Tests
check equations at coherent status boundaries and independent literal oracles.

## Qualification boundaries

Physical devices remain unqualified. Changed V8.4 source requires fresh integrated
hosted CI and ARM64 evidence; historical V8.3 results remain historical. Imported
data is bounded but SHA-256 is not authentication against malicious authorship or
a privileged filesystem. No remote attack simulation, network disruption or new
transport is provided. Current dependency-alert clearance needs separate evidence;
a runtime dependency audit cannot establish inaccessible alert status. Historical
capture-overhead figures remain specific to their recorded source and workload;
V8.4 controlled performance acceptance is unresolved.
