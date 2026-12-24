# V8.5 stage A4: architecture redesign and final selection

Status: **recommendation for owner review. Nothing here is adopted; no default, interface, file format or requirement has changed.**
Evidence is exploratory: one laptop, WSL2, a software device, captures on a memory file system unless ext4 is named. No bare-metal, ARM64,
physical-device or power-loss result exists. Performance was measured on `c8c116c`; the later `74a1425` changes only when a closed client's memory is freed. Prototype: `1a7e489` on a separate local branch, not merged.

## 1. Decision

**GO FOR EXISTING ARCHITECTURE RETENTION. The A4 gate stays NO-GO and A5 stays on HOLD.**

| Question | Answer |
|---|---|
| Which architecture wins? | The existing engine. Of its policies, `batch:16:2000` scores highest: 87.1 of 100 with the owner's weights |
| Why? | Lowest loss (0.8 %), added CPU equal to the best new design (10.0 % against 10.2 %), shortest p99 admission, no new code |
| Does commit points win? | **No.** It passes the CPU, loss and stall limits but scores 80.4. The gap is 6.8 points (95 %: 4.6 to 8.3) and `batch:16` leads under all 17 other weightings tried |
| Where is commit points better? | Readable p99 at 3,000/s (−24 %), CPU at 200/s (−61 %) and 1,000/s (−27 %), unpaced bursts (section 5) |
| Can strict `immediate` be satisfied? | **Not by the `immediate` policy on this host:** 47.7 % added CPU against 30 %. `colocated` keeps one wake per record at 22.1 %, with a known limit when the producer's CPU is busy (A4-R1) |
| Is a revised contract justified? | A clarification is: say which policy the 30 % limit applies to (section 9). No new mechanism is needed for that |
| Does the advantage justify migration? | No. Existing policies cover most of it without new code |
| Can the A4 NO-GO be reconsidered? | Only after the owner decides A2-F1. The failed memory run is resolved (section 7) |
| What must happen before A5? | Section 11 |

## 2. What the redesign changed in our understanding

Earlier work asked how to make the writer's wake cheaper. This campaign asked what each wake delivers.

| At 3,000 records/s | Wake requests per record | File writes per record | Context switches per record |
|---|---|---|---|
| `immediate` | 1.000 | 0.075 | 2.00 |
| `colocated` | 0.999 | 0.075 | 2.00 |
| `batch:16` | 0.000 (timed wakes instead) | 0.075 | 1.28 |
| commit points | 0.075 | 0.075 | 1.07 |

**About 92 % of the wakes under `immediate` write nothing.** They move a record from the queue to the writer's own 8 KiB buffer. Both places are memory
of the same process, so a killed process loses the record in either one. The forced-kill test agrees (section 6).

What those wakes do is still real work: hash, frame, count, and free queue space. Hashing and framing can move to the acquisition thread. File writes
cannot, because storage may stall. That gives the design "commit points".

```mermaid
flowchart LR
  D[Device] --> A[Acquisition thread<br/>parse, check, encode]
  subgraph existing [Existing engine]
    A --> Q1[(Bounded queue<br/>bare records)] -->|"wake: per record, or per batch"| W1[Writer: hash, frame, write, sync]
  end
  subgraph prototype [Commit points, prototype only]
    A --> F[Same thread: hash, frame] --> Q2[(Bounded queue<br/>finished lines)] -->|"wake: only when a file write is due"| W2[Writer: write, sync]
  end
```

| Term | Meaning, for every policy |
|---|---|
| Prepared | The record is encoded, chained and framed in memory |
| Accepted | `offer` returned success; the record has a place in the bounded queue |
| Readable | `write` handed the bytes to the operating system; another process can read them |
| Durable | `fsync` succeeded. This happens once, at stop. **No policy makes a record durable earlier** |

## 3. Cost model

Added cost = work + wakes per record × cost of a wake. Inputs measured earlier: baseline 122.5 µs per event, work 8.5 µs, cross-CPU wake 51.2 µs, own timer
18.7 µs, wake on the same CPU 13.2 µs. The limit allows about 36.8 µs. Predictions were written before the run.

| Policy | Predicted | Measured | Difference |
|---|---|---|---|
| `immediate` | 48.7 % | 47.7 % | −1.0 |
| `colocated` | 17.7 % | 22.1 % | **+4.4**: the model leaves out the cost of moving the writer |
| `batch:16` | 9.5 % | 10.0 % | +0.5 |
| Commit points | 9.5 % | 10.2 % | +0.7 |

A design can afford at most **0.55 cross-CPU wakes per record**. `immediate` needs 1.0. Changes to locks, copies, queues or allocation save at most a few
microseconds and cannot close that gap.

## 4. Candidates

| Candidate | Best evidence | Outcome |
|---|---|---|
| Existing policies | `batch:16` 10.0 %, `colocated` 22.1 % | **Keep** |
| Commit points | 10.2 %, passes the CPU, loss and stall limits | **Second; stays a prototype** |
| Unified record (one buffer from parser to file) | Saves about 1 µs of 60 | Rejected: wrong cost |
| Shared reactor; deadline-aware commit | Reduce to commit points once storage is kept apart | Merged into commit points |
| Predictive self-wake, all BASSH forms | 22.2 % even with perfect prediction | Rejected: its ideal costs twice what commit points measured |
| Acquisition thread also writes ("fused") | 5.8 %, but one offer blocked for 100.7 ms in a storage stall | Rejected: fails the stall limit |
| Non-blocking file write from acquisition | Refused by ext4 and by the memory file system here | Rejected |
| Memory-mapped log | A page fault can block acquisition on storage; new file format | Rejected for V8.5 |
| io_uring (BCNA), combined designs (HONCA) | 62.6–355.6 µs per submission; 7.3–22.8 % | Rejected earlier ([topology decision](V85_A4_EXECUTION_TOPOLOGY_DECISION.md)) |
| Hybrid of commit points and a fixed policy | At most +0.3 points | **Not built** (section 5) |
| Native Linux run | No machine available | **BLOCKED** |

## 5. Matched comparison

Source frozen and checksummed before and after. 12 paired closed-loop blocks and 8 paired open-loop blocks over 13 loads: 912 runs, none failed or removed.
Rules, weights and the scoring script were fixed first. Brackets are 95 % intervals.

| Policy | Added CPU (≤ 30 %) | Loss (≤ 15 %) | Longest offer in a 100 ms stall | Limits | Score |
|---|---|---|---|---|---|
| `batch:16:2000` | 10.0 % [8.9, 10.7] | 0.8 % [−0.6, 2.5] | 0.34 ms | pass | **87.1** |
| `batch:64:10000` | 7.6 % [6.7, 7.9] | 2.4 % [1.5, 2.8] | 0.19 ms | pass | 84.2 |
| Commit points, optimised | 10.2 % [9.6, 11.3] | 3.7 % [2.7, 5.1] | 0.13 ms | pass | 80.4 |
| Commit points, original | 10.2 % [9.6, 11.2] | 3.7 % [2.2, 4.9] | 0.18 ms | pass | 80.4 |
| `colocated` | 22.1 % [21.4, 22.8] | 7.6 % [6.7, 8.4] | 0.42 ms | pass | 68.7 |
| Fused | 5.8 % [5.5, 6.2] | 2.3 % [1.2, 3.0] | **100.7 ms** | **FAIL** | 86.1 |
| `immediate` | **47.7 %** [46.9, 48.3] | 11.3 % [10.3, 12.0] | 0.24 ms | **FAIL** | 43.2 |

| Median, µs | `immediate` | `colocated` | `batch:16` | `batch:64` | Commit points |
|---|---|---|---|---|---|
| Offer p50 / p99 / p99.9 at 3,000/s | 39.2 / 79.7 / 146 | 8.5 / 36.8 / 69.5 | **3.2 / 5.4** / 21.0 | 3.2 / 10.2 / **17.5** | 4.7 / 41.3 / 71.7 |
| Readable p50 / p99 at 3,000/s | 2,463 / 5,133 | 2,420 / 5,090 | 3,457 / 6,790 | 7,535 / 14,261 | 2,500 / 5,172 |
| CPU per record at 200/s | 209 | 134 | 240 | 134 | **94** |
| CPU per record at 1,000/s | 81.9 | 45.0 | 42.5 | 30.9 | **30.2** |
| CPU per record at 10,000/s | 57.1 | 48.4 | 26.8 | **23.4** | 27.2 |
| CPU per record, paced bursts of 64 | 8.1 | **6.5** | 9.5 | 9.5 | 8.8 |
| Unpaced burst, CPU added per record | 5.6 | 5.7 | 5.5 | 5.6 | **4.5** |
| Unpaced burst, readable p99 | 131,502 | 132,202 | 129,499 | 131,231 | **1,423** |
| Unpaced burst, deepest queue (records) | 38,027 | 37,877 | 38,010 | 38,003 | **724** |
| Peak memory at 3,000/s, MiB | 7.0 | 7.0 | 7.0 | 7.0 | 7.0 |

CPU figures include the load loop itself, except "added".

**Paired, commit points against `batch:16`:** CPU equivalent (+0.7 points [−0.4, 2.1]); loss 3.3 points higher [2.0, 4.0]; offer p99 7.6 times as long; readable p99 24 % shorter.
**Paired, commit points against `immediate`:** CPU 37.0 points lower [36.3, 38.0]; offer p99 about half; readable p99 0.7–0.9 % longer at 3,000/s; CPU in paced bursts 7 % higher.

**Sensitivity.** Each weight halved and raised by half, equal weights, CPU at 40 and tail at 40: `batch:16` leads every time. It is closest with equal weights (79.1
against 77.6). All five policies that pass the limits are on the Pareto front, so none is worse in every respect.

**Weakness of the score, stated openly.** It compares ratios. Commit points' offer p99 is 36 µs longer and its readable p99 is 1.6 ms shorter, yet the first counts
for more because the ratio is larger. Someone who cares about time to readable data in absolute terms, or about rates below 2,000/s, could
reasonably prefer commit points. The weights were fixed beforehand and are not changed now. Portability was not measured, so every candidate scores 0 there.

**The burst weakness of the original prototype.** 9.6 µs per record. The first explanation (two locks per record) was tested and predicted 3.7 µs; the result was 7.5, so it
was **only part of the cause**. Measurement then showed the writer taking a contended lock and the producer paying 2.3 µs per record to wake it. Accounting once per
64 records brought this to 4.5 µs. **The target of 4 µs was missed.** Nothing further was tuned, by a rule set beforehand.

**Hybrid.** The rule allowed one only if a fixed policy beat commit points by over 10 % in bursts and the model gave a gain above noise. `colocated` does use 27 % less CPU in
paced bursts, but matching it is worth 0.3 points and the noise is about ±2. No hybrid was built.

## 6. Correctness of the prototype

| Topic | Design |
|---|---|
| Ownership | The hash chain has one owner at a time. It passes to the offering side when the writer finds nothing queued, and back when the writer takes the last framed batch. Both happen under the one mutex |
| Linearisation points | Accepted: the push into the queue, under the mutex. Taken: the swap of the two buffers, under the mutex |
| Happens-before | Only the mutex orders data. One relaxed atomic flag lets a long write step end early after a cancel; it carries no data |
| Bounds | The queue limits are unchanged and reserved at start. A step covers at most 64 records or an eighth of the queue |
| Lost wakes | The writer sleeps only with a deadline covering what is queued, or with an empty queue; the first record after that always wakes it |
| Stall | Acquisition never calls the file system. No offer was blocked by a 100 ms stall |
| Cancel and failure | At most one commit point's worth of records is still written, as `immediate` would have; the rest is discarded and counted |

| Check | Result |
|---|---|
| Native check program | 32 of 32 with the prototype compiled in, 31 of 31 without; clean under ASan with UBSan and under TSan |
| Planted defects aimed at the prototype | First run found only **8 of 20**. New tests were written; now **20 of 20**, and the unchanged control passes |
| Forced kills on ext4, 2,160 | Every file recovered to an unbroken prefix. Mean records lost against `immediate`: +0.22 [0.09, 0.36]; `batch:16`: +3.11 [2.72, 3.52]. Most lost in one kill: 22, 21 and 34 |
| One hour (E1) | PASS: slope 0, 122 captures, 4.54 MiB |
| Existing tests of `immediate` | Unchanged and passing; the default engine refuses the new value |
| Full suite on the prototype branch | 1,494 tests, 0 failures, 0 skips; ruff and pyright clean |

A kill of the process is not a power failure. **Power loss was not tested for any policy.**

## 7. Product code: the A4-F8 correction, and a memory defect found and corrected

`c8c116c` corrects A4-F8 ([details](V85_A4_CAPTURE_CORRECTNESS_AND_DURABILITY.md)). Full verification passed: 1,494 tests, sanitizers clean, 156 of 156 planted
defects. Against `0fa4bd3` in 6 paired blocks (300 runs), no CPU or latency figure of 25 workloads is measurably worse.

**The one-hour run on this commit did not pass completely.** The four native policies and the Python host with the native engine pass. The Python host with the Python
engine has a slope of 0.93 MiB/h with an upper bound of **1.045 against the limit of 1: FAIL.** That verdict stands for that commit.

A three-hour run confirmed steady growth in both engines. The cause was a reference cycle in the native data plane's Python wrapper: closed clients kept about 7 KB
each until the garbage collector ran (A4-F10, [details](V85_A4_MEMORY_AND_RESOURCE_IMPACT.md)). `74a1425` corrects it, with regression tests, and the full suite passes (1,496 tests).

| Python-hosted series, 3 hours each | Slope, MiB/h | Upper bound (limit 1) | E1 |
|---|---:|---:|---|
| `c8c116c`, Python engine | 1.23 | 1.258 | **FAIL** |
| `c8c116c`, native engine | 1.27 | 1.298 | **FAIL** |
| `74a1425`, Python engine | 0.10 | **0.112** | **PASS** |
| `74a1425`, native engine | 0.06 | **0.072** | **PASS** |

## 8. Portability, maintenance and later stages

| Topic | Existing engine | Commit points |
|---|---|---|
| Code | Nothing to add | About 200 more lines in the engine, a second path for framed records and a moving chain owner |
| Windows, macOS | Native engine not supported; Python engine used | Same |
| ARM64 | Never run physically | Same; hashing without SHA instructions would lengthen every offer |
| File format, readers, replay, struct sizes | Unchanged | Unchanged; one more policy value |

| Stage | Effect of keeping the existing engine | Extra effect if commit points were adopted |
|---|---|---|
| A1–A3 | None | None on transport; queue bound kept |
| A5 timing | Acceptance, write and sync points stay as defined | "Queue wait" would include waiting for a commit point; the text must say so |
| A5 overload and recovery | Refusal stays explicit. Block and drop policies act at admission | A dropped record must be refused **before** it is chained; refusing the oldest would break the chain |
| A6 C ABI, C++ SDK, Python | No change | One additive value; older libraries refuse it |
| A6 bulk Python | A bulk call can enter one batch | Chaining would then run under the lock for the whole bulk call |
| A7 Studio | Queue counters as today | Counters lag by up to one flush interval at low rates |
| A8 | Repeat A2-F1 on bare metal and ARM64 | Two paths to qualify instead of one |
| A9 | No migration | Needs its own release note and rollback test |

Neither option blocks A5 to A9. The existing engine is the simpler base for them ([recommendations by stage](V85_A5_A9_RECOMMENDATIONS.md)).

## 9. Proposed clarification of the master plan (draft, not applied)

| Item | Text |
|---|---|
| Today | Native capture adds at most 30 % CPU. Reviews have applied this to the default policy, `immediate` |
| Proposed | The limit applies to every policy documented as suitable for sustained capture: `batch:16:2000`, `batch:64:10000` and `colocated`. `immediate` stays available and default, with its measured cost printed next to it as a **known non-conformance** |
| Visible difference | None in behaviour. Users who want low CPU must choose a policy |
| Why | One cross-CPU wake per record costs about 51 µs here and the limit allows about 37 µs |
| Measured | `batch:16` 10.0 %, `batch:64` 7.6 %, `colocated` 22.1 %, all within the loss and stall limits |
| Correctness and compatibility | Nothing changes |
| Migration and rollback | None needed |
| Risks | It accepts that the default misses the target. `batch:16` adds up to 2 ms before a record is taken and costs 14 % more CPU than `immediate` at 200/s and 17 % more in paced bursts; below about 1,000/s `batch:64` or `colocated` is the better choice |

The owner may instead keep the limit on `immediate` and leave A4 blocked until a bare-metal measurement exists. A pass there is **not** to be expected: with both CPUs
kept awake `immediate` still added 36.9 %.

**If the owner wants commit points as well,** it must be a separate opt-in policy with its own name, never `immediate`. A lone record would wait in the queue
until the flush deadline, and status counters would lag. Still needed first: hosted CI, Clang and ARM64 builds, independent review, a public name and
documentation. Rollback is to select another policy; files are identical.

## 10. Challenges to this recommendation

| Challenge | Answer |
|---|---|
| You developed commit points for days and reject it | The scoring script was written before the run. It lost by more than noise |
| `batch:16` wins because tail latency is counted at admission | Partly true. Halving the tail weight leaves the order unchanged |
| `batch:16` is poor at low rates | True: 240 µs per record at 200/s against 209 for `immediate`. Hence the guidance in section 9 |
| The existing tests would have caught a mistake in the prototype | Not at first: 12 of 20 planted defects were missed |
| The first crash campaign favoured commit points | It ran on a busy machine. The repeat on a quiet one shows no advantage over `immediate`, and that result is used |
| A memory file system hides storage cost | It does. The kill test used ext4; the timing runs did not |
| WSL2 makes wakes dear, so the ranking may not hold elsewhere | Possible and untested. Where a wake is cheaper, the gap to `immediate` shrinks |
| The memory failure was only just over the limit | It was still over, and following it up found a real defect. The failed runs stay on record |
| Optimised commit points gained no score over the original | True. It gained only in unpaced bursts, which the weights hardly count |

## 11. Before A5 can begin

1. The owner decides A2-F1: section 9, or keep the limit on `immediate`.
2. The owner accepts the correction of the memory failure (A4-F6, A4-F10).
3. The owner decides the open Python items: default batch size (A4-F3), median latency (V85-D22), p99.9 without pacing (A4-F2).
4. The owner accepts or rejects A4-F4 (`adaptive` just over the limit), A4-R1 (`colocated` with a busy producer) and A4-F9 (Windows recovery).
5. Local commits are published with the owner's approval and hosted CI passes on the exact commit, including Clang and ARM64.
6. The owner approves the start of A5.

## 12. Where each deliverable is

| Deliverable | Place |
|---|---|
| Architecture audit; execution contexts; ownership; timing points | [Audit](V85_A4_ARCHITECTURE_AUDIT.md) |
| Data flow, feasibility, candidates, ranking, rejections, prototype | Sections 2 to 6; earlier designs in the [topology decision](V85_A4_EXECUTION_TOPOLOGY_DECISION.md) |
| Performance decomposition and root cause | [A2-F1 root cause](V85_A4_A2F1_ROOT_CAUSE.md) |
| External research | [Research](V85_A4_UPSTREAM_RESEARCH.md) |
| Benchmark manifest, comparison and statistics | Section 5; [matched evidence](V85_A4_MATCHED_BENCHMARK_EVIDENCE.md) |
| Correctness, failure injection, endurance, memory | Sections 6 and 7; [manifest](V85_A4_TEST_AND_SANITIZER_EVIDENCE_MANIFEST.md), [memory](V85_A4_MEMORY_AND_RESOURCE_IMPACT.md) |
| Portability, later stages, migration, rollback, plan amendment | Sections 8 and 9 |
| Decision record | [ADR](V85_A4_ADR.md) |
| Defects and risks | [Register](V85_A4_DEFECT_AND_RISK_REGISTER.csv) |

Raw data are in the local evidence store under `w/`: `matched`, `crash2`, `endure-f8`, `endure-commit`, `e1-long`, `leak`, `e1-fixed`, `f8`, and the rules in
`PREDECLARED_COMMIT_POINTS.md`, `PREDECLARED_E1_DIAGNOSIS.md` and `PREDECLARED_F10_CONFIRMATION.md`. They are not part of the repository.
