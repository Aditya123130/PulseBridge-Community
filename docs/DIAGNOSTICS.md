# Evidence-driven diagnostics (V8.3 development)

Diagnostics version 1 is an explicit, synchronous, local SDK evaluator. It takes
detached observations, compares fixed versioned predicates and returns immutable
findings. It does not read devices, execute rule expressions, invoke remediation,
start workers or alter acquisition, capture, replay, fault or firmware behavior.
No new runtime dependency or package version change is introduced.

```python
from pulsebridge import DiagnosticEngine, observe

engine = DiagnosticEngine()
# snapshot = client.observability() outside any diagnostic ownership lock
# observation = observe(snapshot)
# result = engine.evaluate(observation, now_ns=host_monotonic_ns)
# for finding in result.findings:
#     print(finding.rule_id, finding.state, finding.evidence, finding.action)
```

Run `python -m pulsebridge.diagnostic_example` for a complete synthetic example.
No finding in this release claims a confirmed root cause or calibrated confidence.
`interpretation='observed_condition'` identifies a predicate on supplied evidence.
Severity is informational (`info`), warning or error, never an automatic action.
There is no critical severity, ML, external LLM, executable plugin or HTTP endpoint.

## Inputs and provenance

`DiagnosticObservation(kind, source_id, generation, timestamp_ns, provenance,
values, identities={}, clock_domain='host_monotonic', version=1)` validates and
copies a fixed flat schema. Counts are strict uint64 (bool is not a count), flags
are bool, missing fields or None are unavailable. Error/state strings and source
identities are printable ASCII, 1–128 characters; at most eight named additional
identities are retained. No arbitrary nested metadata or expression is accepted.
`from_dict` rejects unknown/missing fields, labels all input `imported` and retains
the original asserted provenance through repeated import. Assertions and hashes
are evidence references, not authentication of caller identity or measurement.

`observe()` accepts ObservabilitySnapshot, CaptureStatus, CaptureSummary,
ReplayStatus and FaultStatus. It handles FaultStatus before its replay base class.
Acquisition `software_fixture` is simulated; `physical_usb` is live-source
attribution, not new physical qualification; custom/unknown source is historical
with original source-kind attribution. Capture input defaults historical because
its status lacks source-kind provenance. Replay remains decoded_replay; fault
remains fault_experiment, including original capture/session/generation/hash and
campaign/spec identity separately. A prepared source may be absent: missing
provenance remains missing and rules requiring unavailable counts are skipped.

Observability extraction time can be used as delivery time. It does not establish
time since device activity. Other status types require explicit `timestamp_ns` in
the caller's declared clock domain. `now_ns` is explicit, in the SAME domain.
Host monotonic and replay logical clocks must not be mixed. Future observations,
backward evaluation time, decreasing generation, older same-generation observation
times and contradictory equal-time observations are rejected. Identity/provenance
changes require a different source_id or explicit reset. Legacy summaries without
identity are rejected. Unsupported recorder dictionaries, raw events, recovery
reports and unvalidated file contents are not silently guessed or interpreted.

## Fixed rule catalog

All rules are version 1; their exact kinds, required fields, severity, explanation,
limitations and investigation action are immutable definitions in
`diagnostic_rules.CATALOG`. Config selects a unique subset, evaluated in catalog
order, never caller list order. Empty selection is permitted.

| Rule | Applicable evidence | Predicate | Severity |
|---|---|---|---|
| queue_pressure | acquisition capacity/occupancy | occupancy*1000000 >= capacity*queue_pressure_ppm; capacity>0 and occupancy<=capacity | warning |
| loss | acquisition dropped/discarded | either generation total >0 | warning |
| protocol_abnormality | acquisition decode_failures/integrity_failures | either generation total >0 | warning |
| capture_failure | capture failed and three error fields | failed>0 or known error | error |
| capture_accounting | coherent capture counters | offered != admitted+rejected OR admitted != written+failed+discarded+pending | error |
| replay_failure | replay/fault state, complete, three error fields | failed/cancelled, closed-but-incomplete, or known error | warning |
| replay_accounting | replay/fault output counts and complete; fault source counts | output equations fail; fault source equation fails; complete with pending/discarded/unexecuted output or unvisited source | error |
| intentional_fault | fault visited omission/alteration/duplication counts | any >0 | info |
| integrity_unverified | capture summary integrity_verified | false | warning |
| stale | any accepted observation | now_ns-timestamp_ns > max_age_ns | info |
| counter_reset | same-owner/generation last-known cumulative counters | any comparable count decreases | info |

The pressure default 900000 ppm and delivery-age default 5000000000 ns are
engineering defaults, not empirically established scientific thresholds or SLAs.
Pressure range 0–1000000 is inclusive; zero qualifies any valid nonzero-capacity
queue even when empty. Age range is uint64; the boundary itself is fresh. These
are single-snapshot predicates: no implicit minimum duration, sample window,
rolling ratio, connection-failure frequency or hidden denominator exists.
Zero capacity and missing evidence are insufficient. Unsupported/saturated
protocol counters normalize to unavailable. High-water is not current pressure.

Loss/protocol totals stay positive within a generation even when no new event
occurs; they are not new-event rates. Counter baselines survive missing samples.
A decrease makes substantive rules unknown for that observation, with a reset
finding. Repeating that exact observation preserves its reset disposition. A
later distinct observation is evaluated in the new counter epoch; this does not
prove device recovery. No arbitrary electrical, CPU or transport cause is inferred.
Unverified integrity is not verified corruption. A closed incomplete replay does
not reveal whether cancellation was explicit; the finding says only what is known.

## Finding identity and lifecycle

Identity is SHA256 of kind/source/generation/rule plus provenance, clock domain, evidence
identities and rule version. Observation time is excluded from identity. The
same condition updates one finding; repeated identical input leaves the logical
finding unchanged. first_ns and last_ns are observation timestamps. Stale finding
evidence also records delivery_age_ns and its threshold. Finding explanations,
limitations and actions are fixed text, never interpolated shell instructions.

States: active, unknown, resolved, superseded. Resolution replaces retained
evidence with the fresh contradictory values matching its last observation time;
it does not relabel the earlier triggering values as a new measurement.
Complete fresh applicable evidence
can resolve a retained finding; missing/stale/reset evidence makes it unknown,
never resolved merely because evidence vanished. New generations supersede
unresolved older findings; this is not recovery. There is no wall-clock expiration
worker. Findings persist until contradicted, superseded, evicted or explicitly
reset. Reappearance retains identity/first timestamp while retained. Historical
findings are returned alongside current findings; inspect state and generation.

Public finding constructors also detach bounded pair lists into immutable tuples
and reject nested mutable evidence. Snapshot constructors detach up to1024finding
values and validate nonnegative count types. Each finding retains at most64pairs
per evidence/identity/threshold field, with bounded primitive values; manual
construction does not authenticate any asserted observation.

`snapshot()` gives a coherent detached immutable view. `reset()` forgets all
owners and findings, counts these as eviction and preserves cumulative accounting.
Different engines are independent. A single internal lock orders simultaneous
calls; deterministic logical results require the same explicit call order. There
is no promise of schedule-independent ordering for conflicting concurrent inputs.
No external callback, mutable mapping traversal or IO occurs under that lock.

## Bounds and accounting

Config: at most 11 built-in rules; max_sources 1–64 (default16); max_findings
1–1024 (default64). One last observation and bounded last-known count map per
source; no time-series window. On source-capacity exhaustion a new owner rejects
until reset, rather than silently evicting comparison state. Findings use FIFO
insertion eviction; updates do not change FIFO position. Retention pressure never
means resolution. State scales with configured sources/findings, not input rate;
cumulative Python integer counters grow logarithmically with lifetime operations,
so this is not an exact process-memory ceiling or arbitrary-precision RAM bound.

received=accepted+rejected for attempted evaluate calls. Type/time/order/source
validation failures increment rejected without rule evaluation or finding changes.
evaluations counts selected rules per accepted observation, including separate
not_applicable and skipped/insufficient subsets. generated counts newly inserted
finding occurrences, deduplicated counts true predicates updating retained identity.
retained=generated-evicted; resolved is a transition count, not a disjoint retained
population. Reset evictions are explicit. No unrelated population is combined.
Snapshot fingerprint hashes config and logical retained findings, excluding
cumulative evaluation accounting. Dropped/evicted history cannot be reconstructed
from the bounded snapshot. No claim of exception-atomic recovery from process
memory exhaustion or arbitrary interpreter corruption is made.

## Controlled experiments and compatibility

Intentional omissions, duplications and alterations are identified from explicit
fault disposition status, not inferred as physical errors. This validates honest
attribution, not independent detection of every transformation. A decoded value
alteration may be invisible to acquisition queue/protocol counters. No-fault should
produce no intentional-fault finding. Capture/replay evidence is never rewritten.

Diagnostics run externally when requested; disabled acquisition/replay paths have
no added integration hooks. Additive package exports incur import cost but no
per-sample diagnostic work. Local comparative measurements are not physical latency
claims. Existing capture/fault overhead dispositions remain separately reported;
V8.4 optimization and acceptance are tracked separately. Physical hardware remains
unqualified; changed V8.4 Python requires fresh hosted and ARM64 evidence. Historical
V8.3 qualification is not qualification of changed V8.4 source. This is not a Community
LTS/2.0 qualification or release approval. The delivered Studio is separately
documented in [STUDIO.md](STUDIO.md); unpublished V8.4 status is in [V84_STATUS.md](V84_STATUS.md).
