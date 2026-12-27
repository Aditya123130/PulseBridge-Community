# V8.5 stage A4: executive summary

**The owner kept the existing engine, made `batch:16` the default and limited the 30 % CPU rule to `batch:16`, `batch:64` and `colocated`.** `immediate` failed
the original rule (47.7 %) and stays as a documented exception. Candidate: `0a26226`, published. Four limitations accepted by the owner. Recommendation: GO if hosted CI is green
([closure report](V85_A4_CLOSURE_REPORT.md)). All performance evidence is exploratory (WSL2).

## Architecture selection (`74a1425`), kept as history

**Keep the existing engine. A4 stays NO-GO and A5 stays on HOLD** ([selection](V85_A4_ARCHITECTURE_SELECTION.md), [gate](V85_A4_FINAL_GATE_DECISION.md)).
Code: `74a1425`, local. All performance evidence is exploratory (WSL2).

| Topic | Result |
|---|---|
| Best policy by the fixed weights | `batch:16:2000`, 87.1 of 100: 10.0 % added CPU, 0.8 % loss. First under every weighting tried |
| Commit points, the best new design | 80.4: 10.2 % CPU, 3.7 % loss. Better for readable latency, low rates and unpaced bursts; its 4 µs burst target was missed (4.5) |
| `immediate` | 47.7 % CPU against a limit of 30 %: **open** (A2-F1) |
| Why | One wake of a sleeping writer per record; about 92 % of those wakes write nothing to the file |
| A4-F8 | Corrected, no measurable slowdown |
| Endurance | `c8c116c` **failed** in the Python host (up to 1.30 MiB/h against 1). Cause found: closed clients kept memory (A4-F10). Corrected in `74a1425`: 0.11 and 0.07 MiB/h over three hours, **pass** |
| Verification | 1,496 tests, 0 failures, 0 skips; 156 planted defects detected; sanitizers clean |

## Architecture campaign (`0fa4bd3`), kept as history

**The architecture campaign found no design that meets every requirement, so A4 stays NO-GO** ([gate](V85_A4_FINAL_GATE_DECISION.md)).
It recommends no new architecture: `batch:16:2000` and `colocated` already meet the CPU and loss limits
([topology decision](V85_A4_EXECUTION_TOPOLOGY_DECISION.md)). Code: `0fa4bd3`, local. All performance evidence is exploratory (WSL2).

| Topic | Result |
|---|---|
| Memory defects A4-F6 and A4-F7 | Corrected. The one-hour run on the final code passes in all six series. |
| `immediate` added CPU (limit 30 %) | 48.4 %: **open** |
| Root cause, challenged with ten hypotheses | One wake of a sleeping thread per record, made dearer by WSL2 halting idle CPUs. With CPUs kept awake it is 36.9 %, still not shown to pass |
| `adaptive` added CPU | 29.4 %, upper bound 30.4 %: over the limit by its bound |
| Fused design, hybrid flush, BCNA, HONCA | Rejected on evidence |
| Producer-side commit | 10.5 %; best new opt-in candidate, not `immediate`, not adopted |
| Python adaptive batching | Rejected by its preset rule; default unchanged |
| Verification | 1,482 tests, 0 failures, 0 skips; 153 planted defects detected; sanitizers clean |

## Upstream-assisted campaign (`f9fdfc8`), kept as history

**The upstream-assisted campaign made capture hashing four times faster on common x86-64 CPUs. That lowers the CPU cost of every native
policy and brings `adaptive` under the 30 % limit on those CPUs. It does not bring the default `immediate` policy under the limit
(47.7 %), and it does not correct the Python p50 regression. The A4 gate stays BLOCKED** ([decision](V85_A4_FINAL_GATE_DECISION.md)).
All performance evidence is exploratory (WSL2). Code: `f9fdfc8`, local and not published.

| Finding | Before (`94732a0`, same blocks) | After (`f9fdfc8`) |
|---|---|---|
| A2-F1: `immediate` added CPU (limit 30 %) | 50.2 % | 47.7 %: **open** |
| `colocated` added CPU | 24.6 % | 21.8 %: meets the limit |
| A4-F4: adaptive added CPU | 31.7 % | 28.3 %: meets the limit **on CPUs with SHA instructions** |
| `batch` 16 added CPU | 12.8 % | 10.4 %: meets the limit |
| V85-D22: Python p50 against V8.4 | 1.113 (earlier campaign) | 1.120, no code change: **open** |
| A4-F3: Python late starts per block | 518 (earlier campaign) | 578 with the default; at most 21 with batches of 8 or 16: **owner choice** |
| A4-F2: Python p99.9 without pacing | 1.262 (earlier campaign) | 1.248, no code change: **open** |
| A4-R1: longest `colocated` wait, busy producer | 5.5–6.3 ms at 10,000/s | 5.0–6.7 ms at 10,000/s, one 17.8 ms at 3,000/s: **open** |

- **Research:** the projects, versions, licences and decisions are in the [research report](V85_A4_UPSTREAM_RESEARCH.md). No upstream code was
  copied and no dependency was added. The design is compared in the [architecture audit](V85_A4_ARCHITECTURE_AUDIT.md).
- **Found but not adopted:** letting the producer do the hashing and framing brings an `immediate`-like policy to 11.0 %. It changes when the
  writer sees a record, so it would be a new policy and needs the owner's approval.
- **Verification:** 1,479 tests, 0 failures, 0 skips; 150 planted defects detected; sanitizers clean; one-hour endurance passes for four native policies and **fails the memory criterion** for repeated captures in a Python process (A4-F6), with no record lost.
- **Not done:** hosted CI on this commit, independent review, physical hardware.
- **Later stages:** [recommendations for A5 to A9](V85_A5_A9_RECOMMENDATIONS.md), planning only.

## Corrective campaign (`94732a0`), kept as history

**The corrective campaign fixed the adaptive oscillation and added the approved `colocated` option to Python, and all correctness
checks pass. It did not bring the default `immediate` policy under the 30 % CPU limit, and it did not remove the Python p50
regression. The A4 gate stays BLOCKED** ([decision](V85_A4_FINAL_GATE_DECISION.md)). All performance evidence is exploratory (WSL2).
Code: `94732a0`.

| Finding | Before | After |
|---|---|---|
| A2-F1: `immediate` added CPU (limit 30 %) | 49.6 % | 49.8 %: **open** |
| `colocated` added CPU | 25.0 % | 24.7 %: meets the limit |
| A4-F1: adaptive target changes in 9,000 admissions at 3,000/s | 272 | **1: corrected** |
| A4-F4 (new): adaptive added CPU | 23.3 % | 31.0 %: **over the limit** |
| V85-D22: Python p50 against V8.4 | 1.119 | 1.113: **open**, cause confirmed |
| A4-F2: Python p99.9 at rate 0 | 1.295 | 1.262: **open**, cause supported |
| A4-F3: Python late starts per block (V8.4: 4) | 605 | 518: **open**; smaller batches remove it in a diagnostic |
| A4-R1: longest `colocated` wait, saturated producer CPU | 6.2 ms | 5.5–6.3 ms: **open** |

- **Verification:** 1,479 tests, 0 failures, 0 skips; 145 planted defects detected; sanitizers clean.
- **Native migration:** nothing further was moved to C++. The native engine already covers the capture path, and no single Python
  step explained the regressions ([inventory](V85_A4_PYTHON_P99_REPORT.md)).
- **Not claimed:** production readiness, formal performance qualification, or any physical-hardware result.

## First A4 gate (`562561a`), kept as history


**A4 is implemented and verified, and the A3 gate is closed. A2-F1 has a measured remedy that keeps `immediate`
semantics, but the default policy still fails the 30 % CPU limit. Whether the remedy is accepted is an owner decision,
so the A4 gate is BLOCKED on that decision, not passed.** All performance evidence is exploratory (WSL2). Nothing is
released.

Code: `562561a` on `development/v8.5-low-latency-architecture`, three commits on the A3 documents `7d1964f`. The
measurements ran on `04e7eba`, whose source differs from `562561a` only in one test.
Decision record: [gate decision](V85_A4_FINAL_GATE_DECISION.md).

### What was done

1. **A3 closed.** The A3 diff was reviewed again with no defect found. A3-N1, the owner-accepted refusal at start, was
   verified property by property ([A3 acceptance](V85_A4_A3_FINAL_ACCEPTANCE.md)).
2. **A2-F1 root cause.** Ablations attribute the excess CPU to the per-record wake of a writer sleeping on another CPU.
   The producer pays about 34–38 µs per record on this host. The writer's own work (hashing, encoding, I/O) is about
   5.5 points, so a faster writer cannot reach 30 % ([root cause](V85_A4_A2F1_ROOT_CAUSE.md)).
3. **Remedy: the `colocated` policy**, explicitly selectable. It keeps one wake per record and no batching, the
   `immediate` contract. Before each wait the writer moves to the producer's CPU (within its own CPU set, at most once
   per 10 ms), and the producer notifies after unlocking ([implementation](V85_A4_A2F1_CORRECTIVE_IMPLEMENTATION.md),
   [ADR](V85_A4_ADR.md)).
4. **Scheduling compared**: per-event, fixed 4, 16 and 64, timeout and adaptive. Empty-to-nonempty is equivalent to
   `immediate`. Bulk enqueue is rejected without ABI approval ([comparison](V85_A4_SCHEDULING_COMPARISON.md)).
5. **Faults**: 9 fault types under 7 policy configurations, 63 cells in each of three builds (plain, ASan/UBSan, TSan),
   all pass. Three new planted defects are detected ([matrix](V85_A4_FAULT_INJECTION_MATRIX.md)).

### Key results (20 matched blocks; median, 95 % CI)

| Policy | Added CPU (limit 30 %) | Loss (15 / 10 / 5 %) |
|---|---|---|
| `immediate` (default) | **51.0 %** (49.3–52.6): fails | 11.5 %: meets 15 % only |
| **`colocated`** (`immediate` semantics, opt-in) | **24.7 %** (23.4–26.2): meets | 8.5 % (7.5–9.1): meets 15 % and 10 % |
| fixed 16 (batching, 2 ms) | 12.0 %: meets | 0.7 %: meets all |
| adaptive (64, 2 ms) | 24.1 %: meets | 5.2 %: meets 15 % and 10 % |

([matched evidence](V85_A4_MATCHED_BENCHMARK_EVIDENCE.md))

- **A3-P1 does not reproduce** under matched conditions: A3 − A2 `batch` CPU is −0.23 points (CI −1.53 to 0.50).
  Proposed for closure ([investigation](V85_A4_A3P1_INVESTIGATION.md)).
- **Python p99: no regression** (0.876 × V8.4, upper bound 0.900, matched load). The historical rate-0 regression does
  not reproduce. Python regressions that remain: **p50 +12 % with capture (V85-D22, open)**, **p99.9 +20 % at rate 0
  (A4-F2)** and **more late starts with capture (A4-F3)** ([Python report](V85_A4_PYTHON_P99_REPORT.md)).
- **Adaptive oscillates at small targets (A4-F1)**: 272 target changes in 9,000 admissions at 3,000/s. Bounded, and no
  lost wakeup, but it does not meet the §7 "no oscillation" requirement. Adaptive stays opt-in
  ([wake analysis](V85_A4_WAKEUP_AND_CONTEXT_SWITCH_ANALYSIS.md)).
- **`colocated` cost**: with a fully busy producer CPU at 10,000 records/s, the wait to the writer rose to 6.2 ms
  (`immediate`: 0.56 ms). Every record was still written (A4-R1).
- **Resources**: no new allocation, thread or descriptor. Peak RSS is equal across policies within 0.2 MiB
  ([memory](V85_A4_MEMORY_AND_RESOURCE_IMPACT.md)).
- **Verification**: 1,421 tests, 0 failures, 0 skips; 139 planted defects detected; sanitizers clean
  ([manifest](V85_A4_TEST_AND_SANITIZER_EVIDENCE_MANIFEST.md)). Hosted Software qualification on `04e7eba` failed one
  inherited test: a race in the test, not an engine fault (A4-T1). The test was corrected in `562561a`, and the failed
  run is kept on record.

### Owner decisions requested

1. **A2-F1**: accept `colocated` as A2-F1's remedy while `immediate` stays the default, make `colocated` the native
   default, or keep A2-F1 open.
2. **API**: approve the additive enum value `PB_WAKE_IMMEDIATE_COLOCATED = 3`, and whether to expose it in Python
   `CaptureConfig`.
3. **V85-D22**: accept the Python batching trade-off (p50 +12 % against p99 −12 % and CPU −16 %), or choose otherwise.
4. **A4-F1**: authorise the adaptive hysteresis remedy, or accept the finding for the opt-in policy.
5. **A3-P1**: confirm closure.

### Not claimed

No production readiness, no formal performance qualification, and no bare-metal or physical-hardware result. A5 is
not started.

### Storage

C: free 102.7 GiB at the end (normal band). The A4 evidence store is 117 MiB. The one disposable item, for separately
approved cleanup, is the campaign builds and exported sources in `a4/campaign/build/` (18 MiB). The temporary `/tmp/pb-a4-*`
exports were no longer present at the end. Raw evidence is kept.
