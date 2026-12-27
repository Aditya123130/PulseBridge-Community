# V8.5 stage A5: closure report

Status: **GO recommended for closing A5 locally** (section 10); the owner decides. Date: 2026-12-24. Corrected after a second review
(section 8). This file is part of the commit it describes, so it cannot contain that commit's own final results: they are in the evidence
record (section 11). Independent human review: **none**. Hosted CI: see the branch's own runs.
All measurements come from one laptop under WSL2 with a software device. They are exploratory and say nothing about real
hardware, native Linux, ARM64, power loss or hard real time.

## 1. What A5 added

Reports of what already happens: stage times T0 to T5, exact counts of every loss and refusal, queue pressure, connection epochs and
bounded snapshots, for the native runtime, both capture engines and the Python client. The [runtime contract](V85_A5_RUNTIME_CONTRACT.md)
defines each number. Unchanged: Protocol 3, the capture format, both ABI versions, the default `batch:16`, the overload policies and
the architecture chosen in A4. There is no new dependency. `adaptive` stays experimental.

One correction changes behaviour: every Ctrl-C during a recording command asks for a stop, and none interrupts the SDK (A5-F1, A5-L3).
SIGTERM still ends the process at once and leaves a recoverable file.

Baseline: A4 closure `bdac2a55a3bb219ae01f5a6bc6cfea43be6717ad`, tree `d5783b43`; the object check was clean, the A4 worktree is untouched and
PR 19 is not an ancestor. Its full suite passed (1,641 tests, 3 skipped). That run used an unmodified export, but it started after
the first A5 edits.

Other documents: [requirements](V85_A5_REQUIREMENTS_TRACEABILITY.csv), [fault matrix](V85_A5_FAULT_MATRIX.csv),
[defects and risks](V85_A5_DEFECT_AND_RISK_REGISTER.csv), [references and licences](V85_A5_OPEN_SOURCE_REFERENCES.md),
[overload policy](V85_OVERLOAD_AND_RESOURCE_POLICY.md), [resource budget](V85_RESOURCE_BUDGET.md).

## 2. Calibration

`tools/timing_calibration.py`, seven rounds, medians. Nothing is subtracted from any result.

| Operation | Cost |
|---|---|
| Native clock read (resolution 1 ns, clock source `tsc`) | 51 ns |
| Native histogram update; copy of the stages | 2 ns; 37 ns |
| Python clock read | 56 ns |
| Python stage record: every sample; one in 16; off | 2,916 ns; 326 ns; 145 ns |
| Python snapshot | 14.2 µs |

No reading went backwards, on one thread or between threads. The machine was busy with other work (load about 4). An earlier
run gave 1,862 ns, 429 ns and 243 ns for the Python stage record, so read these costs as orders of magnitude.

## 3. Performance

V8.4 (`4898118`), A4 (`bdac2a5`) and A5 (`c314574`) in one campaign: random order in each block, one process for each run, no failed or
excluded run. Values are medians of paired ratios with 95 % bounds.

### Python host path, 10 blocks, `batch:16`

| A5 against A4 | p50 | p99 | p99.9 | CPU for each event |
|---|---|---|---|---|
| Low, 200/s | 1.014 (1.001–1.025) | 1.028 (0.975–1.081) | 1.066 (0.933–1.238) | 1.043 (0.974–1.072) |
| Steady, 3,000/s | 1.017 (1.013–1.025) | 1.009 (0.956–1.025) | 0.983 (0.928–1.043) | 1.004 (1.001–1.011) |
| Bursts of 64, 3,000/s | **1.049** (1.035–1.062) | 0.927 (0.864–1.057) | 0.984 (0.958–0.996) | 1.004 (1.000–1.035) |
| Without pacing (closed loop) | **1.043** (1.038–1.050) | 0.961 (0.856–1.122) | 1.000 (0.972–1.093) | 1.031 (1.022–1.034) |

Without pacing, A5 handles 2.9 % fewer events per second than A4 (0.971, 0.968–0.979). Without a capture, p50 is 1 to 4 % higher
at 3,000/s and above, and **p99.9 in bursts is 13 % higher** (1.133, 1.059–1.183). A later test with 40
blocks, planned before it ran, did not confirm that tail: **1.031 (0.967–1.100)**, so up to 10 % is not excluded. The slow events are forced thread
switches of Python: a burst lasts about its 5 ms switch interval, so a small extra cost makes more bursts reach it. With a 100 ms interval the
tail disappears in both versions. The same 40 blocks confirm a small cost at p50: 1.039 (1.003–1.058), about 1.5 µs (A5-L2).

| A5 against V8.4 | p50 | p99 | p99.9 | CPU for each event |
|---|---|---|---|---|
| Steady, 3,000/s | **1.146** (1.142–1.154) | 0.899 (0.857–0.915) | 0.955 (0.886–1.044) | 0.922 (0.919–0.926) |
| Bursts of 64 | 0.764 (0.753–0.767) | 0.508 (0.453–0.558) | 0.835 (0.777–0.861) | 0.681 (0.674–0.702) |
| Without pacing | 0.719 (0.714–0.733) | 0.761 (0.707–0.806) | **1.130** (1.057–1.162) | 0.624 (0.615–0.630) |

Reading the progress and stages 100 times a second adds 1 to 9 % CPU. It raises p99 without pacing by 19 % (1.186, 1.109–1.232) and p99.9 in
bursts by 10 % (1.103, 1.065–1.134). Read snapshots about once a second when tails matter.

### Native runtime, 12 blocks, 8,000 events, closed loop

| Policy | A5 added CPU | A5 loss of rate | A4 added CPU, same campaign | A5/A4 CPU |
|---|---|---|---|---|
| `batch:16` (default) | **9.8 %** (9.1–10.4) | 0.8 % (0.0–1.4) | 10.4 % | 1.004 (1.000–1.007) |
| `batch:64` | 9.0 % (8.0–9.6) | −0.4 % (−1.0–1.3) | 9.2 % | 1.009 (0.993–1.017) |
| `colocated` | 21.1 % (20.5–21.9) | 7.1 % (6.3–8.0) | 23.0 % | 0.997 (0.992–1.002) |
| `immediate` | **46.8 %** (45.7–49.5) | 10.8 % (10.0–12.2) | 47.4 % | 1.007 (1.002–1.015) |
| `adaptive` | 27.3 % (26.1–28.1) | 6.3 % (5.5–6.6) | 28.3 % | 0.998 (0.992–1.008) |

The limits (CPU 30 %, loss 15 %) hold for the three policies in their scope. `immediate` still fails the CPU limit and stays the documented
exception of A4. One result of `adaptive` below 30 % does not qualify it.

### Cost of the instrumentation

**Proposed budget, not an approved limit, and set after these results were known:** against the version before it, at most 2 % CPU on the
native engine, and at most 5 % on p50 and on CPU in Python. The native engine is inside it. In Python the medians are inside it, but the upper bound of p50 in bursts
(6.2 %) and of CPU at 200/s (7.2 %) are not.

The first version timed every Python sample and cost 12 % on p50 and 11 % on CPU in bursts without a capture. It was replaced by one
sample in 17 (A5-F5). That comparison was stopped after 8 blocks and is kept beside the final one.

## 4. Correctness

| Check | Source | Result |
|---|---|---|
| Full suite, A5 | `c314574` | 1,708 ran, 3 skipped, **1 failed**: a test that timed its own compilation (A5-T2) |
| Full suite, final | `12fd52b` | **1,708 ran, 3 skipped, 0 failed**; `33037b0` then closed one more log file in a test, and its 65 tests pass on Python 3.10 to 3.14 |
| Address, undefined-behaviour and thread sanitizers, capture | `8c931cc`; the native code has since changed only in comments of one header | Clean, 233 contract tests each; the planted controls were found |
| The same, runtime | as above | Clean; the 3 planted controls were found |
| Planted defects, capture; runtime; serial | first runs, then each change | 131 of 132; 41 of 41; 32 of 32 found. The tool reported 132, but one test had only failed to load (A5-R1) |
| Data plane, sanitizers and planted defects | `260dc82` | Clean; 11 of 11 found |
| Early Ctrl-C, 102 attempts | `c107fdc` | No hang; A4 had 1 in 59 |
| Repeated Ctrl-C at random times, 105 attempts | `7ae1afe`; `0c0c10a` | 2 hangs before the correction; none after it |
| Everything above, repeated | the final commit | Evidence record, `final/` |

The skipped tests need a Git checkout, which the exported tree does not have. The Clang run needs hosted CI: there is no Clang here.

## 5. Endurance E1

One hour for each engine with repeated captures at a requested 2,000 records/s, reading a snapshot every 50 ms. Both engines ran at the same time and no other work of this
project did. Limit: upper 95 % bound of memory growth below 1 MiB/h after a warm-up of 20 %.

| Engine | Upper bound, MiB/h | Slope | Memory, first to last | Captures | Forced kills | Sessions reopened | Records | Snapshots | Failures |
|---|---|---|---|---|---|---|---|---|---|
| Python | **0.020** | 0.002 | 35.9 to 36.3 MiB | 1,495 | 166 | 136 | 2,429,385 | 43,934 | 0 |
| Native | **0.063** | 0.005 | 36.5 to 36.8 MiB | 1,488 | 165 | 136 | 2,573,020 | 43,724 | 0 |

Both **pass**. At most 16 records waited, and threads and open files stayed at or below 4 and 16. The bound allows for autocorrelation. Source: `c314574`;
later code commits change only tests. Over the whole hour, with opening, checking and killing captures, about 700 records/s were handled. Other
projects used the computer for part of the hour (load up to 12), which can affect speed but not the memory criterion.

"Reopened" sessions in the run are new client sessions. The link itself did not fail during the hour; link faults are covered by the
[fault matrix](V85_A5_FAULT_MATRIX.csv) (A5-L1). E2 and E3 stay deferred.

## 6. Compatibility

| Item | Result |
|---|---|
| Capture files with V8.3.0 and V8.4.0, both directions, both engines | Pass |
| Python 3.14, full suite | See section 4 |
| Python 3.10, 3.11, 3.12, 3.13, focused tests | Pass on `12fd52b`, 136 tests each, after two corrections of the test runs: Ctrl-C was ignored in background jobs, and 3.10 failed once through an unclosed test file (A5-T3) |
| C ABI | No structure, symbol or value changed; `pb_engine_progress` and `pb_rt_observe` added. `pb_runtime.h` now needs `pb_capture.h` beside it |
| Protocol 3, capture format, defaults, engine selection | Unchanged |
| Windows recovery | Pass on Windows Python 3.12.10 and 3.14.7: complete files verify; files cut inside the footer are recovered to the last record and refused as incomplete |
| Browser | Opened by hand with simulated data, no console error. The automated browser tests need hosted CI |
| Clang, ARM64 | Need hosted CI; physical ARM64 and ESP32 are not qualified |

## 7. Findings from earlier stages

| Finding | State after A5 |
|---|---|
| V85-D22, Python p50 above V8.4 at 3,000/s | **Not fixed.** 14.6 % now, 12.8 % for A4 in the same campaign: A5 adds about 1.7 %. p95, p99 and CPU are better than V8.4. A4 tried and rejected three corrections; A5 removed most of its own cost and tried no fourth |
| A4-F2, Python p99.9 without pacing | **Not fixed.** 13 % above V8.4, the same for A4 in this campaign. It was 25 % in the A4 campaign, which is not directly comparable. Without a capture it is 19 % higher, so the capture is not its only cause. A5 completes 61 % more events per second than V8.4 in this load |
| A4-F4, `adaptive` | Unchanged; experimental and opt-in |
| A4-R1, `colocated` on a busy CPU | Not fixed; the delay is now visible in the oldest age and the time under pressure |
| `batch:16` at 200 records/s | Unchanged; not measured again on the native engine |
| Clang planted defects | Label corrected; the run is still missing |

New in A5: twelve defects, all corrected, and the limits A5-L1, A5-L2 and A5-L4 ([register](V85_A5_DEFECT_AND_RISK_REGISTER.csv)).

## 8. Review

An AI reviewer with separate context read `bdac2a5..8c931cc`. It found one important error, a loss guarantee in the draft contract that
neither engine gives, and nine minor ones; all are corrected. It did **not** see `c107fdc`, `c314574` or the final test corrections, which
only their author checked at that time.

A second AI reviewer, again with separate context, read the whole difference `bdac2a5..0d73f77`. It found no fault in the native code, accounting,
timing or compatibility. It found four serious faults in the Ctrl-C correction and its checks (A5-R1, A5-R2) and several minor ones. All are
corrected except the rare case kept as A5-L4, and every Ctrl-C fault of the recording commands has a planted defect that its test finds. The
same reviewer then checked the corrections and found no new serious fault. Neither review is an independent human review.

For an independent reviewer: read the [contract](V85_A5_RUNTIME_CONTRACT.md), then `git diff bdac2a5..HEAD -- native pi`. Questions:

1. Do the sums in contract section 3 hold on every path of `native/capture_engine.cpp` and `pi/capture.py`?
2. Can a snapshot reader delay the acquisition or writer thread for longer than one bounded piece of work?
3. Is one Python sample in 17 enough, given that a rare slow sample can be missed?
4. Is the Ctrl-C change in `pi/research_cli.py` right when a program installs its own handler?
5. Is the instrumentation budget in section 3 acceptable?

## 9. Gates

| Gate | Result | Basis |
|---|---|---|
| G0 baseline integrity | PASS | Section 1 |
| G1 timing correctness | PASS | Contract section 1; negative and mixed-clock tests |
| G2 instrumentation bounds | PASS | Fixed memory; cost measured. The budget is a proposal |
| G3 overload | PASS | No policy changed; every outcome counted |
| G4 accounting | PASS | Sums checked in every snapshot |
| G5 reconnect and recovery | PASS | Pseudoterminal and injected faults, no physical link |
| G6 slow consumer | PASS | Stalled readers do not stop acquisition or capture |
| G7 performance and compatibility | PASS | Mandatory limits hold; the ambitions of V85-D22 and A4-F2 are missed, as the owner accepted |
| G8 verification | PASS locally; hosted CI is judged on the published commit | Section 4, evidence record |
| G9 endurance and review | PASS | Section 5; AI review only |

## 10. Decisions

| Decision | Recommendation |
|---|---|
| Close A5 locally | **GO** |
| Hosted CI | The owner allowed a normal push once the local gates pass. Browser, Clang, ARM64 and firmware jobs run only there |
| Independent review | **Ready to start**; none has taken place |
| Enter A6 | **NO-GO for now**: needs green hosted CI and the owner's approval |
| Release | **NO-GO**: A6 to A9, independent review and physical qualification are missing |

## 11. Evidence

Raw data, logs, scripts, failed and superseded runs are kept outside Git in the A5 evidence directory of the development machine, with a
SHA-256 manifest. Commits: `babdd26`, `8c931cc`, `1a7335f`, `f9c1a00`, `c107fdc`, `c314574` (last change to a measured path), `260dc82`, `12fd52b`,
`33037b0`, `7ae1afe` (documents), `0c0c10a` (repeated Ctrl-C), `0d73f77` (documents), and the commit of the second review's corrections. The closure
campaign has its own evidence directory: `ctrlc/`, `performance/`, `review/`, `final/` and `hosted/`.

## 12. Recommendations

- **A6:** decide the public form of the snapshot; ship `pb_capture.h` with `pb_runtime.h`; document that Python stage times are sampled.
- **A7:** read snapshots about once a second and label percentiles as upper bounds.
- **A8:** repeat the comparison on a dedicated native Linux machine, and add real link loss to an endurance run.
