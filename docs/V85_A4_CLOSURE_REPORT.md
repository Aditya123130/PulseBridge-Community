# V8.5 stage A4: closure report

Status: **GO recommended if hosted CI is green on the published head** (section 9); the owner makes the final decision. Date: 2026-12-24. Published: yes, development branch only. Independent review: **none**.
All measurements come from one laptop under WSL2 with a software device. They are exploratory.

## 1. Final production architecture

The existing capture engine. The thread that offers a record copies it into a bounded queue; one writer thread per capture encodes, hashes and writes it.
Commit points, BCNA, HONCA and BASSH are **not** adopted. The reasons are in the [selection](V85_A4_ARCHITECTURE_SELECTION.md) and the
[topology decision](V85_A4_EXECUTION_TOPOLOGY_DECISION.md).

## 2. Policies

| Policy | Role | Score of 100 | Added CPU | Loss |
|---|---|---|---|---|
| `batch:16` | **Default**, balanced | 87.1 | 10.0 % | 0.8 % |
| `batch:64` | Supported, for low CPU use | 84.2 | 7.6 % | 2.4 % |
| `colocated` | Supported, native engine only | 68.7 | 22.1 % | 7.6 % |
| `immediate` | Optional, latency-sensitive, documented exception | 43.2 | 47.7 % | 11.3 % |
| Commit points | Not adopted | 80.4 | 10.2 % | 3.7 % |

`adaptive` stays experimental and opt-in. The default applies to the Python and native engines, the C interface and `pulsebridge-runtime`. The waiting budget
is 2 ms on the native engine and 10 ms on the Python engine. The desktop and web interfaces and the configuration files have no such setting, so nothing needs migration.
How to choose, and what `batch:64` costs: [CAPTURE.md](CAPTURE.md#writer-wake-policy-and-stage-timing-v85) and
[selection, section 9](V85_A4_ARCHITECTURE_SELECTION.md).

**What changes for existing users**

- A capture without a chosen policy now batches. A record can reach the file up to 2 ms (native) or 10 ms (Python) later than in V8.4.
- A C program that never calls `pb_engine_set_wake` gets the new default as well.
- Python `wake_policy='batch'` without a size means 16 records; unpublished V8.5 commits used 64.
- Chosen policies, the file format, structures, symbols and error handling are unchanged. Old and new files are read by the same readers.

## 3. Acceptance criteria: original and amended

| Criterion | Original | Amended by the owner | Result |
|---|---|---|---|
| Added CPU at most 30 % | Applied to the default, `immediate` | Applies to `batch:16`, `batch:64`, `colocated` | Original: **FAILED**, 47.7 % (46.9–48.3). Amended: **PASS** |
| Loss at most 15 % | Every engine's default | Unchanged | **PASS** |
| Memory growth below 1 MiB/h (E1, one hour) | — | Unchanged | **PASS** |
| Flush deadline, order, accounting, durability, format | — | Unchanged | **PASS** |
| Preferred loss of 10 %; V8.4 comparison figures | Ambitions | Unchanged | Partly met: Python loss and Python p50 miss them |

The amendment is not a retrospective pass of the original requirement. The original plan document is unaltered; the amendment is recorded here, in the
[selection](V85_A4_ARCHITECTURE_SELECTION.md) and in the [plan traceability](V85_MASTER_PLAN_TRACEABILITY_MATRIX.md).

## 4. Defects

| Item | State |
|---|---|
| A2-F1, CPU of `immediate` | Closed by the amendment, not by a correction |
| A4-F3, Python late starts | Corrected by the new default: at most 21 per block, 578 before |
| A4-F6, A4-F7, A4-F10, memory kept by closed clients | Corrected in `0fa4bd3` and `74a1425` |
| A4-F8, flush deadline inside a batch | Corrected in `c8c116c` |
| A4-F9, Windows refuses good captures | Corrected in `2095c1d` and `0a26226`; [analysis](V85_A4_CAPTURE_CORRECTNESS_AND_DURABILITY.md) |
| A4-F11, A4-F12, found while making these changes | Corrected; never published |
| **V85-D22**, Python p50 12 % above V8.4 at 3,000/s | **Not fixed; accepted.** No batch size of 4 or more corrects it; p99 and CPU are better than V8.4 |
| **A4-F2**, Python p99.9 25 % above V8.4 without pacing | **Not fixed; accepted,** and kept for later timing and overload investigation. The correction tried was rejected |
| **A4-F4**, `adaptive` at 29.4 %, upper bound 30.4 % | **Not fixed; accepted only as an experimental, unqualified policy.** It does not satisfy the mandatory CPU limit |
| **A4-R1**, `colocated` can delay a record by up to 17.8 ms when the producer's CPU is busy | **Not fixed; accepted** as a trade-off of an optional policy |
| A4-F13, the hosted ARM64 job outgrew its 30-minute limit | Corrected by splitting the job; same checks, same limit (section 9) |
| A4-F14 and A4-F15, two tests could each miss a planted defect | Corrected: both tests are stricter (section 9) |

The owner accepted the four items on 2026-12-24. **Acceptance is not a fix.** They break no mandatory limit for the default or for `batch:64`.
Smaller open limits (A4-F1, A4-F5, A4-R2, A4-R4) and the full list: [register](V85_A4_DEFECT_AND_RISK_REGISTER.csv).

## 5. Commits

| Commit | Content |
|---|---|
| `0a2622602a0962f2dc4511a42a4568a96beba68a` | **Final code candidate** |
| `2095c1d9f6d9fb402d54d84fa7d6980b950bd2e7` | New default; Windows correction |
| `74a1425`, `c8c116c`, `0fa4bd3`, `f9fdfc8` | Earlier A4 corrections, also unpublished |
| `2a823086b45c064c9a70a2e81a34ab7c9ca33bb7` | First published A4 candidate: the code above plus documents |
| `f42f154` | Published before it |
| `1a7e4892987c917f070d88b6d9c33807908693e5` | Commit points, on the separate local branch `experiment/v8.5-commit-points`; frozen, not merged |

Later commits change documentation, one CI workflow and two tests. They change no product code.

## 6. Verification

Run locally on `0a26226` unless a row names another source. The rules for the last five rows were written before the runs.

| Check | Result |
|---|---|
| Full Python and native suite, ruff, pyright | 1,641 tests, 0 failures, 0 skips; clean |
| ASan with UBSan, and TSan: engine and runtime | Clean; every planted memory error and data race reported |
| Planted defects | Engine 98 of 98, including 4 for the default; runtime 32 of 32; serial 30 of 30 |
| Coverage of the native engine | 762 of 774 lines |
| Windows recovery and replay, Python 3.12.1 and 3.14.7 | 14 tests pass; 150 of 150 real captures recovered on each |
| Loss through the public client, 95 % upper bound, limit 15 % | Default: Python 12.2 %, native 5.1 %. `batch:64`: Python 12.7 %, native 6.6 % |
| CPU in the same runs, 95 % upper bound, limit 30 % | Default: Python 16.7 %, native 8.2 %. `batch:64`: Python 17.2 %, native 8.2 % |
| Runtime in a closed loop | Added CPU / loss: default 9.9 % (8.6–11.5) / 1.1 %; `batch:64` 6.8 % (6.0–8.4) / 2.1 %; `colocated` 22.4 % (22.0–23.2) / 8.3 %. The default equals an explicit `batch:16` within noise |
| Forced kills on ext4 | 2,880 kills, 0 problems, nothing lost once the final sync had begun. Most records lost in one kill: `immediate` 38, `batch:16` 34, `batch:64` 82, `colocated` 19 |
| Memory growth over one hour | Pass for all six series, 1.03 hours each. Upper bounds: 0 for the four native policies, 0.25 MiB/h (native) and 0.07 MiB/h (Python) for repeated captures; limit 1 |

**The first full run failed** one of 1,641 tests: the Windows correction had bypassed a hook that an existing replay test uses. The correction was changed, not
the test, and everything was repeated (A4-F11). In the loss run, one of the 24 rounds of the default had a slow reference and shows a large negative loss; it is kept.

**Reused, because the code it measured is unchanged:** the 912-run comparison (explicit policies), the 2,160 forced kills of that campaign, the A4-F8 benchmark and
the three-hour memory run on `74a1425`.

| Level | State |
|---|---|
| Verified locally | The table above: g++, x86-64, Linux under WSL2 |
| Hosted CI on `2a82308` | Section 9 |
| Later qualification | Physical devices, bare metal, power loss, 24 and 72 hours, independent review |

A forced kill ends the process only. **No power-loss test was made.** Windows ran only the recovery tests and is not a qualified platform.

## 7. Review

The implementing agent reviewed its own production changes and found no further defect. **This is not an independent review.** The
[review package](V85_A4_INDEPENDENT_REVIEW_PACKAGE.md) is ready for one. The tests found both problems of this campaign, not the review.

## 8. Remaining risks and limits

- The four outstanding items of section 4.
- `batch:16` is not the cheapest choice at low rates: it uses 14 % more CPU than `immediate` at 200 records/s.
- A wake may be cheaper outside WSL2. The order of the policies could then differ.
- Timing runs used a memory file system. The kill test used ext4.
- The planted-defect check of the capture engine always compiles with g++, also in the hosted Clang job. The full suite does run with the Clang-built engine.
- The SHA-256 gain needs x86-64 SHA instructions; other CPUs use the portable code.

## 9. Hosted CI

Results for `2a823086b45c064c9a70a2e81a34ab7c9ca33bb7`:

| Run | Result |
|---|---|
| V8.5 development checks, 51549058609 | Success, 17 of 17 jobs: g++ and Clang on x86-64, g++ on ARM64, runtime sanitizers, planted defects, fuzzing |
| Community verification on push, 51549058762 | Success, 10 jobs; `arm64` and `target-firmware` are skipped on a push and are not counted |
| Software qualification, 51549105878 | Success, 22 jobs and the summary: Python 3.10 to 3.14, g++ and Clang, ten differential shards, packages for both architectures. Endurance and release staging were not requested |
| Community verification, full, 51549105716 | **Not green:** 15 jobs passed, `arm64` was cancelled at its 30-minute limit |

**A4-F13, the cancelled job.** Both ARM64 suites (1,641 tests each), the engine sanitizers and the endurance check passed, but ended after 29.9 minutes. The
last step, which takes about ten seconds, no longer fitted. A4 added 162 tests since the last green run, which took 26 minutes. It is not a hang and not a product
failure. The job is now two jobs, `arm64` and `arm64-native`. Every command is kept, and each job keeps the 30-minute limit. The cancelled run stays on record.

**A4-F14, a planted defect that escaped.** On the next head, `87efb38`, run 51557314212 failed: `native-sanitizers` caught 97 of 98 planted defects. The one missed is
"Python: stop waits for a partial batch". The product passed its tests. The test offered its records while the writer could still be finishing the previous batch; they were
then written at once, no partial batch existed at the stop, and the test proved nothing. Pausing the writer at that point reproduces the miss. The test now waits until the
writer holds a record, and catches the defect with and without the pause. No time limit or acceptance limit changed. The failed run stays on record.

**A4-F15, a second one.** On `d1df9f9`, run 51561680519 failed in the same job: "default policy holds the lifecycle record" escaped. That defect holds the first record for up to
2 ms, and the check saw it only indirectly, so a writer thread that started late hid it. Starting the writer 5 ms late in every second capture reproduces the miss. The check
now requires that no wait is a held one, in 50 captures, and catches the defect under the same delay. To look for more of these, all 98 planted defects were then run twice
under CPU contention: 196 of 196 runs detected them. This lowers the risk of another timing-dependent miss; it does not prove that none is left.

The published head must pass all four runs again. Those results belong to that commit and are found under its checks on GitHub; a commit cannot contain its own results.
No Windows job exists.

## 10. Recommendation

**GO for closing A4, on one condition:** all four hosted runs pass on the published head. The owner has accepted V85-D22, A4-F2, A4-F4 and A4-R1 as known
limitations. This is not a release decision and not an independent qualification.

## 11. Readiness for A5

**On hold** until the owner closes A4 and approves the start of A5. No technical obstacle to A5 is known.
Inputs: [recommendations](V85_A5_A9_RECOMMENDATIONS.md).

## 12. Research evidence

The evidence is outside the repository, in the owner's local store (about 1.7 GB). Its file `INVENTORY.md` lists checksums and how to repeat each part. Paths below are inside it.

| Evidence | Place |
|---|---|
| 912-run comparison, scores, all 18 weightings | `w/matched` |
| Synchronization cost and context switches | `a4/wakes.json`, `u/phase`, `v/root` |
| Lock contention | `c/c5`, `u/native` |
| Models and their prediction errors | `v/DECISION_MATRIX_RULES.md`, `v/arch`, `w/V85_ARCHITECTURE_REDESIGN_INTERIM.md` |
| Commit points: code, patch, negative findings | experimental branch, `w/PREDECLARED_COMMIT_POINTS.md`, `w/pilot` |
| Forced kills: 2,160, the earlier busy-machine run, and 2,880 on the candidate | `w/crash2`, `w/crash`, `x/final` |
| Memory growth, including every failed run | `u/leak`, `u/endurance`, `v/mem1`, `v/mem2`, `w/leak`, `w/endure-f8`, `w/e1-long`, `w/e1-fixed`, `x/final` |
| A4-F8 regression runs | `w/f8` |
| Rejected designs: BCNA, HONCA, BASSH, fused | `v/bcna`, `v/honca`, `w/bassh`, `v/arch` |
| Failed and interrupted runs | `w/endure-interrupted`, `c/verify-1-interrupted-shutdown`, `x/verify-1-failed` |
| Upstream research | `research`, `v/upstream`, `w/upstream` |
| Scripts and rules fixed in advance | `scripts`, `PREDECLARED_*` files |

The time-limited research campaign has not been started.
