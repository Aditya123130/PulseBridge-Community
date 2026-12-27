# V8.5 stage A4: final gate decision

**Disposition after the owner's decisions of 2026-12-24: GO for closing A4** on code `0a26226`, on condition that hosted CI passes on the published head.
The owner accepted the four remaining limitations; they are not fixed. **A5 stays on HOLD.** This is not a release decision, and there has been no independent review.
Criteria, results and limitations: [closure report](V85_A4_CLOSURE_REPORT.md).

## Fifth A4 gate (`74a1425`), kept as history

**Disposition after the final architecture campaign: BLOCKED. Recommendation for A4 closure: NO-GO.** One mandatory limit is not met: `immediate` adds
47.7 % CPU against 30 % (A2-F1). The memory limit, not met on `c8c116c`, is met on `74a1425` (A4-F10). The architecture recommendation is to
keep the existing engine ([selection](V85_A4_ARCHITECTURE_SELECTION.md)). **A5 stays on HOLD.** This is not a release decision.

| Item | Value |
|---|---|
| Code commit | `74a1425`, on `c8c116c`. CPU, loss, sanitizer and planted-defect results are from `c8c116c`; the later change is in one Python file and its tests. The commit-points prototype is on a separate local branch and is not part of this candidate |
| Published | **No.** Local commits only; hosted CI has not run on them |
| Reviewer status | Self-verified by the implementing agent. **Not independently reviewed** |
| Requirements, limits, defaults, public interfaces, file format | Unchanged |

| Area | Result | Disposition |
|---|---|---|
| `immediate`, added CPU ≤ 30 % (mandatory) | 47.7 % (46.9–48.3) | **FAIL**, A2-F1 |
| `immediate`, loss ≤ 15 % (mandatory) | 11.3 % (10.3–12.0) | **PASS** |
| `colocated`; `batch` 16; `batch` 64 | 22.1 %; 10.0 %; 7.6 % | **PASS** |
| `adaptive`, added CPU ≤ 30 % | Not measured again; last 29.4 % (28.2–30.4) on `0fa4bd3` | **CONDITIONAL**, A4-F4 |
| Endurance (E1), four native policies, one hour on `c8c116c` | Slope 0 | **PASS** |
| Endurance (E1), Python host, three hours on `74a1425` | Upper bounds 0.11 (Python engine) and 0.07 MiB/h (native engine) against 1 | **PASS** |
| The same on `c8c116c`: one hour; three hours | 1.045 and 0.90; 1.26 and 1.30 MiB/h | **FAILED**, kept; cause corrected (A4-F10) |
| A4-F8, flush deadline inside a batch | Corrected in both engines; no workload of 25 measurably worse | **CORRECTED** |
| Functional | 1,496 tests on `74a1425`, 0 failures, 0 skips | **PASS** (local) |
| Sanitizers; planted defects | Clean; 156 of 156 detected | **PASS** (local, g++) |
| Windows | 168 tests of the Python engine tried: 108 pass, 52 fail, 4 time out, 4 skip; most need POSIX tools; one real defect, A4-F9 | **NOT QUALIFIED** |
| Clang; ARM64; native Linux | Not available here | **NOT RUN** |
| Python p50, late starts, p99.9 without pacing | Unchanged | **OPEN**: V85-D22, A4-F3, A4-F2 |
| Hosted CI; independent review | None | **NOT RUN**; **NOT DONE** |
| Physical hardware, bare metal, power loss, 24 h and 72 h | Moved to after V8.6 by the owner; not waived | **DEFERRED** |

Owner decisions: [selection, sections 9 and 11](V85_A4_ARCHITECTURE_SELECTION.md).

## Fourth A4 gate (`0fa4bd3`), kept as history

**Disposition after the architecture campaign: BLOCKED. Recommendation for A4 closure: NO-GO.** `immediate` adds 48.4 % CPU against a
mandatory 30 % (A2-F1), and `adaptive` no longer meets the limit with certainty (A4-F4). No design tested satisfies every requirement
([topology decision](V85_A4_EXECUTION_TOPOLOGY_DECISION.md)). **A5 stays on HOLD.** This is not a release decision.

| Item | Value |
|---|---|
| Code commit | `0fa4bd37e92c9affc8378a11f5f4bf0000ed4624`, on `6bf9d05` |
| Published | **No.** Local commits only; hosted CI has not run on them |
| Reviewer status | Self-verified by the implementing agent. **Not independently reviewed** |
| Requirements, limits, defaults, public interfaces | Unchanged |

| Area | Result on `0fa4bd3` | Disposition |
|---|---|---|
| `immediate`, added CPU ≤ 30 % (mandatory) | 48.4 % (47.4–49.4) | **FAIL**, A2-F1 |
| `immediate`, loss ≤ 15 % (mandatory) | 11.7 % (11.2–12.9) | **PASS** |
| `adaptive`, added CPU ≤ 30 % | 29.4 % (28.2–30.4); 28.3 % (27.8–29.0) one campaign earlier | **CONDITIONAL**, A4-F4: the upper bound is over the limit |
| `colocated`; `batch` 16 | 22.7 %; 10.1 % | **PASS** |
| Memory: capture buffers (A4-F6) and run loggers (A4-F7) | Corrected, with regression tests and planted defects | **CORRECTED** |
| One-hour endurance (E1) | All six series pass on 0fa4bd3: four native policies and both Python-hosted engines, just over one hour each. The largest upper bound is 0.76 MiB/h (Python engine) against a limit of 1. | **PASS** |
| Functional | 1,482 tests, 0 failures, 0 skips | **PASS** (local) |
| Sanitizers; planted defects | Clean; 153 of 153 detected | **PASS** (local, g++) |
| SHA-256 paths | Both match Python's `hashlib` for 600 inputs; also built without the x86 path | **PASS** (x86-64, g++) |
| SHA-256 with Clang or on ARM64 | Not built since the code was added | **NOT RUN** |
| Python p50, late starts, p99.9 without pacing | Unchanged by this campaign | **OPEN**: V85-D22, A4-F3, A4-F2 |
| Hosted CI; independent review | None | **NOT RUN**; **NOT DONE** |
| Physical hardware, bare metal, power loss, 24 h and 72 h | Moved to after V8.6 by the owner; not waived | **DEFERRED** |

Owner decisions: see [section 11 of the topology decision](V85_A4_EXECUTION_TOPOLOGY_DECISION.md).

## Third A4 gate (`f9fdfc8`), kept as history

**Disposition after the upstream-assisted campaign: BLOCKED. Recommendation for A4 closure: NO-GO.** One mandatory limit still fails: the
default `immediate` policy adds 47.7 % CPU against a limit of 30 % (A2-F1). The Python p50 regression (V85-D22) is explained but not
corrected, and repeated captures in a Python process fail the one-hour memory criterion (A4-F6). A documented non-conformance is not a pass. **A5 stays on HOLD.** This is not a release decision.

| Item | Value |
|---|---|
| Code commit | `f9fdfc834ee41a84b5050b318dd632c2535b3baf`, on `f42f154` |
| Published | **No.** Local commit only; hosted CI has not run on it |
| Reviewer status | Self-verified by the implementing agent. **Not independently reviewed** ([review package](V85_A4_INDEPENDENT_REVIEW_PACKAGE.md)) |
| Governing specification | V8.5 Revised Engineering Master Plan. No requirement, limit, default or stage dependency was changed |

## Dispositions by area

| Area | Result on `f9fdfc8` | Disposition |
|---|---|---|
| Native architecture | No structural change. One mutex, one writer and explicit refusal are kept ([audit](V85_A4_ARCHITECTURE_AUDIT.md)) | **PASS with limits** |
| `immediate`, added CPU ≤ 30 % (mandatory) | 47.7 % (46.9–48.4) | **FAIL**, A2-F1 open |
| `immediate`, loss ≤ 15 % (mandatory) | 11.3 % (11.1–11.7); misses the preferred 10 % | **PASS** |
| `adaptive`, added CPU ≤ 30 % | 28.3 % (27.8–29.0), only on x86-64 CPUs with SHA instructions | **CONDITIONAL PASS**, A4-F4 |
| Python late starts | Default `batch:64`: median 578 per block against about 4 to 17 for V8.4. `batch:8` and `batch:16`: at most 21 | **OPEN**, owner choice (A4-F3) |
| Python median latency | p50 1.120 × V8.4 | **OPEN**, V85-D22 |
| Python tail latency | 3,000/s: p99 0.869, p99.9 0.915 (**PASS**). Without pacing: p99.9 1.248 (**OPEN**, A4-F2) | **CONDITIONAL** |
| `colocated` | 21.8 % added CPU. Waits up to 17.8 ms when the producer keeps its CPU busy | **PASS with a documented limit**, A4-R1 open |
| Functional | 1,479 tests, 0 failures, 0 skips | **PASS** (local) |
| Python compatibility | No Python source changed; fallback, defaults and explicit settings unchanged; no compiler needed | **PASS** |
| Native API and ABI | Header unchanged | **PASS** |
| Sanitizers | ASan, UBSan and TSan clean; the planted faults are reported | **PASS** (local, g++) |
| Planted defects | 150 of 150 detected | **PASS** (local) |
| One-hour endurance (E1) | One hour on the final code. Four native policies: flat memory. Capture cycles in a Python process: slope bounds 12.6 (native engine) and 1.21 MiB/h (Python engine) against 1.0; no record lost | **PASS** for the native policies; **FAIL** for the capture cycles, A4-F6 |
| Hosted CI on the exact commit | Not run: publishing needs the owner's approval | **NOT RUN** |
| Independent review | None has taken place | **NOT DONE** |
| Physical hardware, bare metal, power loss, 24 h and 72 h endurance | Moved to after V8.6 by the owner; not waived | **DEFERRED** |
| A4 closure | | **NO-GO** |
| A5 entry | | **HOLD** |

## Results by finding

| Id | Disposition |
|---|---|
| A2-F1 | **Open.** 50.2 % → 47.7 % in matched blocks. Within the meaning of `immediate`, 30 % is out of reach on this host ([why](V85_A4_A2F1_ROOT_CAUSE.md)) |
| V85-D22 | **Open.** Only `batch:1` brings p50 back (1.005), and it gives up the CPU saving (1.019 instead of 0.842) |
| A4-F1 | **Corrected for steady loads.** Bursts of 64 still change the target about twice per burst; bounded, no effect on records or longest wait |
| A4-F2 | **Open.** p99.9 without pacing 1.248 (1.114–1.332) |
| A4-F3 | **Open, owner choice.** Batches of 8 or 16 remove the late starts, but double p99.9 in bursts |
| A4-F4 | **Within the limit on CPUs with SHA instructions only** |
| A4-R1 | **Open.** Caused by sharing one CPU with a busy producer; recovers at once. A shorter scheduler slice helps in part and was not adopted |
| A4-F6 | **Open, new.** A Python process that repeats captures fails E1; live memory is nearly flat, the trigger is not established |
| A4-F7 | **Open, new.** Each opened client keeps one named logger; small; not fixed because it is outside the authorised scope |
| A4-R2, A4-R4 | **Open**, unchanged: WSL2 only; no wake counters in the runtime summary |

### Ambitions of the plan against V8.4 (not acceptance limits)

Python engine at 3,000/s: CPU per event −16 % (target −20 to −40 %), p99 −13 % (−30 to −50 %), p50 **+12 %** (−25 to −40 %). **None is met.**
The native engine was not measured against V8.4 in the same runs, so nothing is claimed for it.

## Owner decisions requested

1. **A2-F1.** (a) Keep the limit on `immediate` and leave A4 blocked; (b) authorise producer-side commit as a new, named opt-in policy
   (11.0 % added CPU as a prototype); or (c) name the existing policy that has to meet the limit. Recommended: (b), with
   `immediate` unchanged. Work under (b) would need its own full verification.
2. **A4-F3.** Python default batch size. Recommended: 16 if evenly paced data matters most; keep 64 if bursts matter most.
3. **V85-D22.** Accept the p50 cost for the CPU saving, or choose `batch:1`.
4. **A4-F4.** Accept closure for CPUs with SHA instructions only, or keep it open.
5. **A4-F2 and A4-R1.** Accept as documented limits, or not.
6. **A4-F6 and A4-F7.** Authorise the logger fix and a further investigation of the memory step, in A4 or in A5, where the plan's memory
   baseline sits. Recommended: in A4, before a new one-hour run.
7. **Publication.** Push the local commits to the development branch and run hosted CI on the exact commit.

## Second A4 gate (`94732a0`), kept as history

**Disposition after the corrective campaign: BLOCKED. A4 is not ready to close.** Correctness, compatibility and API criteria pass.
Two mandatory points do not: the default `immediate` policy still exceeds the 30 % CPU limit (A2-F1), and the Python p50 regression
(V85-D22) is explained but not corrected. **A5 is not started and is not ready to enter.** This is not a release decision.

| Item | Value |
|---|---|
| Code commit | `94732a07cd3d27fb146220e54b12bf9bb09e0e84` (with `c45de99`, on `b0cd7e4`) |
| Branch | `development/v8.5-low-latency-architecture` (pushed without force) |
| Reviewer status | Self-verified by the implementing agent. **Not independently reviewed**; owner review pending |

### Separate decisions

| Area | Decision |
|---|---|
| Native architecture readiness | **Ready with limits.** `colocated` and the batching policies meet the limits; `immediate` and `adaptive` do not meet the CPU limit |
| Functional correctness | **Pass** locally: 1,479 tests, 0 failures, 0 skips; 145 planted defects detected; sanitizers clean |
| Performance acceptance | **Not met**: A2-F1, V85-D22 and A4-F4 |
| Python compatibility | **Pass.** Defaults, API and the pure-Python fallback are unchanged; no compiler is needed; one opt-in value added |
| Native API and ABI compatibility | **Pass.** Same declared functions and structures; enum value 3 approved by the owner |
| Hosted software qualification | **Pass** on `94732a0`: 4 of 4 runs, 66 jobs passed, 0 failed, 4 not requested or skipped ([hosted CI](#hosted-ci-corrective-candidate)) |
| Physical qualification | **Not performed.** WSL2 and a software device only: no bare metal, serial hardware or power loss |
| A4 closure readiness | **Not ready**, pending the owner decisions below |
| A5 entry readiness | **Not ready.** Needs A4 closure and explicit approval |

### Dispositions

| Id | Disposition |
|---|---|
| A2-F1 | **Open.** `immediate` adds 49.8 % (49.2–51.0). No wake primitive tried makes it cheaper; `colocated` (24.7 %) is the opt-in alternative |
| A3-N1 | Closed: accepted by the owner, properties verified |
| A3-P1 | Closed as not reproduced, by owner decision |
| V85-D22 | **Open.** p50 +11 % (1.113). Cause confirmed on a quiet machine; three corrections rejected on measurement |
| A4-F1 | **Corrected** in `94732a0`: 1 target change in 9,000 admissions (was 272) |
| A4-F2 | **Open.** Rate-0 p99.9 1.26 × V8.4. Cause supported: competition with the consumer thread for the interpreter lock |
| A4-F3 | **Open.** Cause supported: 64-record writer batches. `batch:8` removes it in a diagnostic; needs an owner decision |
| A4-F4 | **Open, new.** The corrected adaptive policy adds 31.0 % CPU (30.1–31.9), over the limit; opt-in only |
| A4-R1 | **Open, not mitigated.** Two guards tried and reverted; waits of 5.5–6.3 ms at 10,000/s with a saturated producer CPU |
| A4-T1 | Closed. The corrected test passed 20 of 20 runs, 10 of them beside 12 busy processes, and fails when the byte limit is removed (`c/t1/`) |

### Criteria changed by the corrective campaign

| Id | Criterion | Result on `94732a0` |
|---|---|---|
| A4-04a | Added CPU ≤ 30 % with `immediate` semantics, opt-in `colocated` | **PASS** (exploratory): 24.7 % (24.4–25.2) |
| A4-04b | Added CPU ≤ 30 % under the default `immediate` | **FAIL**: 49.8 % (49.2–51.0); A2-F1 stays open by owner decision |
| A4-09 | Adaptive: no oscillation | **PASS**: at most 1 change in 9,000 admissions at 3,000/s, rule ≤ 10 |
| A4-13 | Python p99 against V8.4 | **PASS** for p99 (0.830, upper 0.857); p50, p99.9 and late starts remain registered regressions |
| A4-16 | Suites, sanitizers and planted defects | **PASS** locally |

Other criteria are unchanged from the first gate below.

### Owner decisions requested

1. **A2-F1:** keep the 30 % limit for `immediate` and leave A4 blocked, or accept `colocated` or `batch` as the way to meet it while
   `immediate` stays the default as a documented non-conformance.
2. **A4-F3 and the Python default:** authorise `batch:8:10000` as the Python default, subject to a full D18 run, or keep `batch:64`.
3. **V85-D22:** accept the p50 trade-off with its cause, or choose `immediate` for Python and give up the CPU saving.
4. **A4-F4:** authorise retuning `adaptive`, or accept it as an opt-in policy that is over the limit at about 3,000/s.
5. **A4-F2 and A4-R1:** accept as documented limitations, or not.

### Hosted CI, corrective candidate

Job lists: `a4/hosted/<run>/`. Skipped jobs are not counted as passes.

| Run | Workflow (event) | Commit | Result | Jobs |
|---|---|---|---|---|
| 51273256959 | V8.5 development checks (push) | `94732a0` | **success** | 17 success |
| 51273256958 | Community verification (push) | `94732a0` | **success** | 10 success, 2 skipped |
| 51273257679 | Community verification (dispatch) | `94732a0` | **success** | 16 success |
| 51273262815 | Software qualification (dispatch) | `94732a0` | **success** | 23 success, 2 skipped |

The documentation commit that adds this record gets its own hosted runs; they are not part of this record.

## First A4 gate (`562561a`), kept as history


**Disposition: BLOCKED on owner decisions.** A4's implementation and correctness criteria pass. The mandatory CPU limit
is met by the new opt-in `colocated` policy, which keeps `immediate` semantics, but not by the default `immediate`
policy. Accepting `colocated` as A2-F1's remedy is the owner's decision, so this record does not claim a PASS for A4.
**A5 is not started.** This is not a release decision.

| Item | Value |
|---|---|
| Code commit | `562561aa36a3847ae46057ae4778a96fc297bd47` |
| Tree | `b58fe479449a3935bffaf5088e16f7cb2f510a0a` |
| Measured source | `04e7eba` (tree `f2ebec00`), identical except one test (A4-T1) |
| Branch | `development/v8.5-low-latency-architecture` (pushed without force) |
| Base | `7d1964f` (A3 documents on A3 source `5de54c5`) |
| Reviewer status | Self-verified by the implementing agent. **Not independently reviewed**; owner review pending |

### Criteria

PASS, FAIL, BLOCKED or DEFERRED. Test identifiers are in the [traceability matrix](V85_A4_TRACEABILITY_MATRIX.csv).

| Id | Criterion | Implementation | Test or evidence | Result | Limits |
|---|---|---|---|---|---|
| A4-01 | A3 gate closed; A3-N1 properties verified | — | [A3 acceptance](V85_A4_A3_FINAL_ACCEPTANCE.md) | **PASS** | Self-review |
| A4-02 | Baseline reconciled (docs-only `7d1964f`, hosted runs, PR 19 ancestry, object integrity) | — | `a4/baseline.txt` | **PASS** | — |
| A4-03 | A2-F1 costs measured by controlled ablation | Temporary builds | [Root cause](V85_A4_A2F1_ROOT_CAUSE.md) | **PASS** | 6-round pilots; WSL2 |
| A4-04a | Added CPU ≤ 30 % with `immediate` semantics (opt-in `colocated`) | `native/capture_engine.cpp` | Campaign: 24.7 % (CI 23.4–26.2) | **PASS** (exploratory) | WSL2; not formal qualification |
| A4-04b | Added CPU ≤ 30 % under the **default** `immediate` | unchanged | Campaign: 51.0 % (CI 49.3–52.6) | **BLOCKED** (A2-F1 open; budget not revised) | Owner decision 1 |
| A4-05 | `immediate` semantics preserved; no batching result reported as `immediate` | `immediate()` helper | `colocated_immediate` | **PASS** | — |
| A4-06 | Defaults and budget unchanged | — | Header and wake-policy tests | **PASS** | — |
| A4-07 | §7 alternatives compared; inferior options rejected with evidence | `--wake POLICY:N:US` | [Comparison](V85_A4_SCHEDULING_COMPARISON.md) | **PASS** | One budget (2 ms) |
| A4-08 | Adaptive: bounded state, no starvation, no lost wakeup | unchanged | Planted defects; matrix; TSan; wake invariants | **PASS** | — |
| A4-09 | Adaptive: no oscillation | unchanged | Wake runs, `target_changes` | **FAIL** (A4-F1, opt-in only) | Owner decision 4 |
| A4-10 | Fixed fallback kept; adaptive opt-in | — | `concurrent_use_with_wake_policies` | **PASS** | — |
| A4-11 | Fault injection (§8 list) under every policy | `faults_under_every_policy` | [Matrix](V85_A4_FAULT_INJECTION_MATRIX.md) | **PASS** | No power loss; no real devices |
| A4-12 | No Protocol 3 or capture-format change | — | [Correctness](V85_A4_CAPTURE_CORRECTNESS_AND_DURABILITY.md) | **PASS** | — |
| A4-13 | Python p99 against V8.4, original definitions, timing on and off | — | [Python report](V85_A4_PYTHON_P99_REPORT.md) | **PASS** for p99; regressions registered (V85-D22, A4-F2, A4-F3) | Owner decision 3 |
| A4-14 | Matched method (paired, rotated, pilot, size from variance, raw data) | campaign scripts | [Evidence](V85_A4_MATCHED_BENCHMARK_EVIDENCE.md) | **PASS** | — |
| A4-15 | Required metrics reported | — | Evidence, wake, memory and Python records | **PASS with limits** | No capture-path percentiles in the closed loop; no wake counters in the runtime summary (A4-R4) |
| A4-16 | Inherited suites, sanitizers, planted defects; no skips counted | — | [Manifest](V85_A4_TEST_AND_SANITIZER_EVIDENCE_MANIFEST.md) | **PASS** | Local g++ |
| A4-17 | Workspace protected; no concurrent heavy work during measurements | — | Load records | **PASS** | — |
| A4-18 | Hosted CI on the exact SHA | — | [Hosted runs](#hosted-ci) | **PASS** on `562561a` (4 of 4); the failure on `04e7eba` is kept (A4-T1) | Hosted results exploratory |

### Hosted CI

Job lists and logs: `a4/hosted/<run>/`. Skipped jobs are listed separately and not counted as passes.

| Commit | Run | Workflow (event) | Result | Jobs |
|---|---|---|---|---|
| `04e7eba` | 51048459261 | V8.5 development checks (push) | success | 17 success |
| `04e7eba` | 51048459252 | Community verification (push) | success | 10 success; arm64 and target-firmware skipped (push event) |
| `04e7eba` | 51048459611 | Community verification (dispatch) | success | 16 success |
| `04e7eba` | 51048466106 | Software qualification (dispatch) | **failure** | 22 success, 1 failure (Suite on Python 3.12, native required: 1 of 1,421 tests, A4-T1); endurance and release staging skipped (not requested) |
| `562561a` | 51056625917 | V8.5 development checks (push) | success | 17 success |
| `562561a` | 51056625768 | Community verification (push) | success | 10 success; arm64 and target-firmware skipped (push event) |
| `562561a` | 51056628700 | Community verification (dispatch) | success | 16 success, including arm64 and 5 target-firmware builds |
| `562561a` | 51056635620 | Software qualification (dispatch, expected commit) | success | 23 success, including Python 3.10 to 3.14 with native required; endurance and release staging skipped (not requested) |

The documentation commit that adds this record gets its own hosted runs; they are not part of this record.

### By level

| Level | Status |
|---|---|
| Implementation | **Complete** for the authorised A4 scope |
| Correctness | **Pass** locally (1,421 tests, 0 failures, 0 skips; 139 planted defects; sanitizers). Hosted: see A4-18 |
| Exploratory performance | `colocated` meets CPU and 10 % loss; `immediate` fails CPU; adaptive oscillates at small targets |
| Formal qualification | **Not performed.** WSL2 only |
| Release readiness | **Not claimed.** No tag, release or merge |

### Owner decisions

1. **A2-F1**: (a) accept `colocated` as the remedy with `immediate` still the default; (b) make `colocated` the native
   default; or (c) keep A2-F1 open. Until then A4-04b stays BLOCKED.
2. **API**: approve `PB_WAKE_IMMEDIATE_COLOCATED = 3` (additive, unreleased V8.5 API), and whether Python
   `CaptureConfig` exposes it.
3. **V85-D22**: accept or reject the Python batching trade-off.
4. **A4-F1**: authorise the adaptive hysteresis remedy, or accept the finding (adaptive stays opt-in).
5. **A3-P1**: confirm closure.

### Open items

[Register](V85_A4_DEFECT_AND_RISK_REGISTER.csv): A2-F1, V85-D22, A4-F1, A4-F2, A4-F3, A4-R1 to A4-R4; A3-P1 proposed
closed; A4-T1 fixed in `562561a`. Carried from A3: V85-D13 (A8).
