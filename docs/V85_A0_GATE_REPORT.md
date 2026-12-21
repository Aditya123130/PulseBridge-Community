# V8.5 stage A0: gate report

> **Update, 2026-12-21:** the owner approved both open items, and A0 is closed. ARM64 and firmware
> passed at 61be333. See the [final reconciliation](V85_A0_FINAL_GATE_RECONCILIATION.md). The report
> below is unchanged.

**Gate decision: BLOCKED on owner approval.** The engineering work of A0 is done. The plan requires an approved architecture record, budgets and
workloads. They are written and need the owner's decision. A1 has not started.

Status values: PASS, FAIL, BLOCKED, DEFERRED. "Reviewer" is the owner's review, which has not taken
place for any row. The evidence was produced and checked by the implementing agent only.

## Acceptance criteria

| Criterion (revised plan, A0) | Status | Evidence | Reviewer |
|---|---|---|---|
| No unresolved critical or high correctness defect | PASS | [Defect register](V85_DEFECT_REGISTER.md): the open entries are D13 (Low) and D22 (performance). D21 was a test race | Pending |
| All campaign modules accounted for | PASS | [Traceability matrix](V85_MASTER_PLAN_TRACEABILITY_MATRIX.md), M01 to M16; summary below | Pending |
| Regression root cause, or explicit blocking status | PASS, provisional | [D18 findings](V85_A0_O2_D18_FINDINGS.md): no p99 regression at matched load, by a rule declared before the run | Pending |
| Approved architecture record | **BLOCKED** | [Native runtime ADR](V85_A0_NATIVE_RUNTIME_ADR.md) is written and proposed | **Approval needed** |
| Approved workload and resource budgets | **BLOCKED** | Same record, sections "Resource budgets" and "Workloads" | **Approval needed** |
| No new hardware instability | PASS | No Windows hardware-error events and no crash since the confirmatory run; ext4 error count still 1 (November 2026, before this campaign) | Pending |
| Coherent checkpoint, exact source recorded | PASS | [Source map](V85_A0_SOURCE_MAP_AND_RISKS.md); clean tree, linear history, pull request #19 is not an ancestor | Pending |
| Affected tests and full CI | PASS for the jobs that ran | d199f32: 1,369 tests locally and in nine hosted jobs, none skipped (runs 50750464375 and 50750464371). `arm64` and `target-firmware` were skipped, which is not a pass; both are **DEFERRED**. ARM64 last passed at 13ec681, before option B. [Hosted CI report](V85_HOSTED_CI_REPORT.md) | Pending |

## Mandatory performance limits

| Limit | Python engine | Native engine | Status |
|---|---|---|---|
| Capture throughput loss at most 15 % | 14.79 % bound (median 12.48 %) | 12.94 % bound (median 11.98 %) | Provisional exploratory PASS |
| Capture CPU overhead at most 30 % | 17.61 % bound | 17.16 % bound | Provisional exploratory PASS |
| Preferred loss at most 10 % | Not met | Not met | Reported |

- The result comes from one predeclared run of 12 rounds at 67c455f. The margin for Python is 0.21
  percentage points, and 3 of the 12 Python rounds were above 15 %.
- Four earlier runs with option B stay on record: 17.21 % (fail), 16.39 % (fail), 14.41 % (invalid,
  other load on the machine) and 15.22 % (fail).
- Changes to `pi/` after 67c455f affect only the start of a capture and `wake_counters()`. The functions that
  run per record have identical bytecode.
- The formal result on a dedicated host is **DEFERRED** under the existing owner policy.

## Default batching

| Question | Answer | Evidence |
|---|---|---|
| Is the file format unchanged? | Yes. V8.4 and V8.5 each read the other's files as complete and intact | `a0/compat-de2de73.json` |
| Does a killed process lose more? | Not measurably. The oldest lost record was at most 33.8 ms old with batching and 33.3 ms with `immediate`, in 40 kills each. By design the limit is 60 ms against 50 ms | `a0/kill-loss.txt` |
| Are sync and footer rules unchanged? | Yes. No code in those paths changed | Capture contract tests, all policies |
| Can a user get the V8.4 timing? | Yes, with `wake_policy='immediate'` | [CAPTURE.md](CAPTURE.md) |
| Does it cost latency? | Yes, at the median. p50 rises about 12 % (128 to 143 µs) and p99 falls about 20 % (313 to 250 µs) at 3,000 events/s (V85-D22) | `a0/d18-paced-3000-batch/`, `a0/d22-p50/` |

Power loss was not tested. It stays deferred.

## Closure of M01 to M16

| Result | Modules |
|---|---|
| Implemented; hosted qualification passed at 13ec681 | M03, M04, M05, M06, M07, M10, M12, M13, M14 |
| Implemented; performance provisional | M01, M08, M09, M15 |
| Partial, continued in a later stage | M02 (native transport: A1, A2), M11 (joining T0 to T5 per record: A5) |
| Implemented; files and provenance to be rebuilt for a release candidate | M16 |

## Required A0 outputs

| Output | Where |
|---|---|
| Traceability matrix | [V85_MASTER_PLAN_TRACEABILITY_MATRIX.md](V85_MASTER_PLAN_TRACEABILITY_MATRIX.md) |
| Source map, risk register, stage estimates | [V85_A0_SOURCE_MAP_AND_RISKS.md](V85_A0_SOURCE_MAP_AND_RISKS.md) |
| Runtime design, C ABI and ownership proposal, transport feasibility, fused or staged topology, budgets, workloads | [V85_A0_NATIVE_RUNTIME_ADR.md](V85_A0_NATIVE_RUNTIME_ADR.md) |
| Regression analysis | [V85_A0_O2_D18_FINDINGS.md](V85_A0_O2_D18_FINDINGS.md) |
| Defect register | [V85_DEFECT_REGISTER.md](V85_DEFECT_REGISTER.md) |
| Raw data | [Raw evidence manifest](V85_BENCHMARK_RAW_EVIDENCE_MANIFEST.md) |

## A1 implementation readiness

A1 is technically ready to start once the owner approves the design. It has not started.

| Need | State |
|---|---|
| Parser, analysis and capture code to reuse | Ready: C++20, exception-safe C boundary, sanitizer and planted-defect tests exist |
| Lifecycle, control channel, error taxonomy | Specified in the ADR, not approved |
| Compiler and test tools | Ready: g++ locally, g++ and clang++ on hosted runners |
| Canonical capture header without Python | Missing. It is the first technical risk: the bytes must match the Python encoder |
| Build of an executable | Missing. `native/build.py` builds shared libraries only |
| Clean-Linux run without Python | Missing. Needs a new hosted job |

## Decisions for the owner

1. Approve the native runtime ADR, including the new `pb_rt_*` ABI version 1, budgets and workloads.
2. Approve building a native transport next to the Python one. Python stays the default.
3. Accept or reject V85-D22 (p50 cost of batching) as a known trade-off for A4.
4. Still open from before: endurance runs E2 and E3, a file-system check of the Ubuntu disk, and
   every merge, tag, release or wiki step.
