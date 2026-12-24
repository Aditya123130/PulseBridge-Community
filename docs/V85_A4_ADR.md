# V8.5 stage A4 ADR: capture writer scheduling

Status: **decided by the owner on 2026-12-24** (last addendum). Scope: stage A4 (master plan M08–M09), writer scheduling of the native capture
engine. No ABI struct or symbol, Protocol 3 or capture-format change. The default changed later, in the last addendum.

## Context

- A2-F1: under the default `immediate` policy the native capture adds about 51–55 % process CPU in the closed serial
  loop, above the mandatory 30 %. Loss stays within 15 %.
- Root cause ([A2-F1 root cause](V85_A4_A2F1_ROOT_CAUSE.md)): the per-record wake of a writer sleeping on another CPU,
  paid by the producer (about 34–38 µs per record on this WSL2 host). The writer's own work is about 5.5 points.
- The owner's constraint: preserve `immediate` semantics; never report a batching result as an `immediate` improvement;
  do not weaken durability, ordering or failure behaviour; keep adaptive scheduling opt-in.

## Decision

1. **Add `colocated` (`PB_WAKE_IMMEDIATE_COLOCATED = 3`), explicitly selectable.** One wake per admitted record, the
   queue taken at once, no batching deadline: the `immediate` contract. In addition, before each wait the writer moves to
   the CPU of the last admission (within its own CPU set, at most once per 10 ms), and the producer notifies after
   releasing the engine's mutex. It is A2-F1's corrective candidate.
2. **Keep `immediate` as the native default and unchanged.** Whether `colocated` becomes the default, or whether A2-F1
   is evaluated under it, is an owner decision (it adds an enum value to the unreleased V8.5 wake API and changes thread
   placement).
3. **Keep `batch`, `adaptive` and their parameters as they are.** The Python engine's default stays `batch:64:10000`
   (O2 option B). `adaptive` stays opt-in.
4. **Express the other §7 alternatives through the existing policies**, and reject the ones that add nothing measurable
   (table below; results in the [scheduling comparison](V85_A4_SCHEDULING_COMPARISON.md)).

## The §7 alternatives

| Alternative | Implementation | Disposition |
|---|---|---|
| Per-event | `immediate` (default), and `colocated` | Kept; `colocated` is the corrective candidate |
| Fixed 4, 16, 64 | `batch:4:US`, `batch:16:US`, `batch:64:US` | Compared |
| Timeout | `batch:65536:US`: only the budget, half the queue limit, stop or failure take the queue | Compared |
| Empty-to-nonempty notification | Already what `immediate` does. The writer waits only with an empty queue (it takes the queue at once), and admission notifies only a waiting writer, once per wait (`waiting_` cleared at the notify). So notifies equal the empty-to-nonempty transitions the writer sleeps through; `notifies <= batches` holds in every run | Equivalent to `immediate`; no separate policy |
| Bulk enqueue | Not added. The engine's C ABI admits one sample per call (`pb_engine_offer`); a bulk call is a new ABI symbol, which needs approval. The runtime's acquisition thread produces one event per read cycle, so it has no batch to enqueue, and a producer-side buffer would delay admission, which is batching under another name | Rejected without ABI approval |
| Adaptive | `adaptive` (EWMA of gaps, oldest-age budget, occupancy pressure, hysteresis, dwell): [specification](V85_A4_ADAPTIVE_POLICY_SPECIFICATION.md) | Compared, opt-in |

## Alternatives considered for A2-F1 and rejected

| Option | Why rejected |
|---|---|
| Faster writer (hashing, encoding, I/O) | Whole writer work is about 5.5 points; cannot reach 30 % |
| Notify after unlock alone | No measurable change (49.2 % against 49.5 %) |
| Spin-wait writer | Burns a CPU continuously; raises process CPU by construction |
| Polling writer (no notify, 1 ms) | Not `immediate`: records wait up to 1 ms, the batching trade-off without its bounds |
| Pin the whole process to one CPU | A deployment choice outside the engine; it also slows acquisition when the CPU is busy. Measured for reference only |
| Make a batching policy the native default | Changes `immediate` semantics; prohibited as an `immediate` improvement; needs approval |

## Consequences

- The wake API gains one enum value (additive; `pb_wake_config` and `pb_wake_stats` unchanged; `set_wake` refuses 4 and
  above). Older hosts never pass 3. The Python `CaptureConfig` does not expose it, so Python behaviour is unchanged; it is
  reachable through the C function and the native runtime's `--wake colocated`.
- The writer thread may hold a one-CPU affinity mask while `colocated` is selected. It is restored when another policy is
  selected (at the writer's next wait). A failed affinity call leaves the writer where it is; it never runs outside the
  CPU set it started with.
- On a busy producer CPU the writer competes with the producer for that CPU. The OS scheduler still runs it; latency from
  admission to write can grow. Measured: 6.2 ms and a high water of 62 at 10,000 records/s with a fully busy producer CPU,
  against 0.56 ms for `immediate` ([wake analysis](V85_A4_WAKEUP_AND_CONTEXT_SWITCH_ANALYSIS.md); A4-R1).
- The evidence is exploratory (WSL2). On bare metal the cross-CPU wake is usually cheaper, so the gain may be smaller.

## Addendum: owner decisions and the corrective campaign

- **Approved by the owner (2026-12-22):** `PB_WAKE_IMMEDIATE_COLOCATED = 3`; `immediate` stays the default; `colocated` is an
  explicit opt-in, also through Python `CaptureConfig`. A2-F1 stays open until a defensible resolution is demonstrated.
- **Python exposure (`c45de99`).** Native engine only. The Python engine cannot place its writer, so it refuses the value with
  `ValueError` and never substitutes another policy. This replaces the statement above that Python does not expose it.
- **Adaptive controller replaced (`94732a0`)**: [specification](V85_A4_ADAPTIVE_POLICY_SPECIFICATION.md). Wake, take and linger
  rules are unchanged.
- **ABI.** Between `b0cd7e4` and `94732a0` only comments changed in `native/pb_capture.h`; the set of declared `pb_*` functions is
  identical, and the interface tests pass. No format, protocol or default changed.
- **Rejected on measurement:** other wake primitives, cache-line separation, two starvation guards, a merged writer lock, a
  shorter interpreter switch interval, and releasing the interpreter lock per record.

## Addendum: final architecture selection (proposed, awaiting the owner)

- **Decision proposed:** keep the existing engine and its policies. Recommend `batch:16:2000` for sustained capture; leave the default at `immediate`.
- **Alternative measured:** commit points, where the acquisition thread hashes and frames and the writer wakes only for a file write. It passes the CPU, loss and stall limits but scores
  80.4 against 87.1, adds about 200 lines and a second write path, and changes when a record reaches the writer. It stays on a local prototype branch.
- **Consequence:** no migration, no new policy value, no format or ABI change. A2-F1 stays open until the owner decides which policy has to meet the 30 % limit.
- Evidence and challenges: [architecture selection](V85_A4_ARCHITECTURE_SELECTION.md).

## Addendum: owner decision (2026-12-24)

- **Accepted:** the existing engine stays. Commit points, BCNA, HONCA and BASSH are not adopted.
- **Default:** `batch:16` on both engines and in the C interface and runtime. `batch:64` is the supported CPU-saving choice, `immediate` an optional
  latency-sensitive one, `colocated` a supported alternative. This replaces every earlier statement here that `immediate` or `batch:64` is a default.
- **Requirement amendment:** the 30 % CPU limit applies to `batch:16`, `batch:64` and `colocated`. `immediate` is a documented exception and keeps its failed 47.7 %.
- **Implemented in `2095c1d`, final candidate `0a26226`.** No format, structure or symbol change, and no switching between policies. Rollback is to set the policy explicitly.
- Record: [A4 closure report](V85_A4_CLOSURE_REPORT.md).
