# V8.5 stage A4: A2-F1 root cause (added CPU of the `immediate` wake policy)

Status: **root cause identified (exploratory, WSL2).** The owner later amended the requirement and changed the default ([closure report](V85_A4_CLOSURE_REPORT.md)); the result below stands. A2-F1 is the mandatory 30 % CPU limit exceeded by the native
capture under the default `immediate` wake policy: about 51–55 % added process CPU in the A2 and A3 runs. The dominant
cost is the cross-CPU wakeup of the writer for every record, which the producer thread pays. It is not the writer's work
(SHA-256, encoding, write system calls).

## Method

The A2/A3 metric (`tools/serial_baseline.py`, closed loop over the pty software device, 8,000 events, `--queue 65536`),
with the runtime built several times from one exported source. Each build turns off one part of the `immediate` path
with a compile-time switch (`PB_ABL`, applied by `a4_ablate_patch.py` to a copy only; the repository never contained
it). Every build ran in every round, order rotated, 6 rounds per pilot. Source: `7d1964f` (A3 code `5de54c5` plus
documents). No profiler is installed on this host (no perf, strace, ltrace, bpftrace or valgrind), so attribution is by
ablation and `wait4`/`getrusage` accounting only.

| Switch | What the build changes | Valid capture? |
|---|---|---|
| 1 | No notify: the writer polls the queue every 1 ms | yes (timing differs) |
| 2 | No SHA-256 chain | no (timing only) |
| 4 | No write system calls | no (timing only) |
| 8 | The writer does no per-record work (pops and counts) | no (timing only) |
| 16 | The writer waits on the producer's CPU (`sched_getcpu` at admission, affinity in the wait) | yes |
| 64 | The notify is issued after the producer releases the mutex | yes |
| pinned | The whole runtime process on one CPU (`taskset -c 3`), compared with `none` pinned | yes |

## Results (median of 6 paired rounds; evidence `a4/ablation/pilot.json`, `pilot2.json`)

Per event; added CPU and loss are paired with `none` of the same round.

| Variant | Process CPU | Producer (acquire) CPU | Added CPU | Loss | Voluntary switches |
|---|---|---|---|---|---|
| none | 121.7 µs | 106.6 µs | — | — | 2.0 |
| `immediate` | 183.0 µs | 144.7 µs | **50.5 %** | 12.2 % | 3.0 |
| no notify, 1 ms poll (1) | 138.3 µs | 110.5 µs | 13.9 % | 1.3 % | 2.3 |
| no SHA-256 (2) | 178.4 µs | 144.6 µs | 46.8 % | 11.6 % | 3.0 |
| no writes (4) | 180.6 µs | 143.6 µs | 48.5 % | 11.7 % | 3.0 |
| no writer work (8) | 176.5 µs | 144.7 µs | 45.0 % | 11.2 % | 3.0 |
| `batch` (16 records, 2 ms) | 136.7 µs | 109.8 µs | 12.4 % | 1.3 % | 2.3 |
| `immediate`, process pinned to one CPU | 122.2 µs | 88.9 µs | 26.5 % (vs pinned none) | 6.8 % | 4.0 |

Second pilot (same method, switches 16 and 64):

| Variant | Process CPU | Producer CPU | Added CPU | Loss | Voluntary switches |
|---|---|---|---|---|---|
| `immediate` | 180.6 µs | 143.4 µs | 49.5 % | 11.4 % | 3.0 |
| writer on the producer's CPU (16) | 157.3 µs | 119.6 µs | 30.0 % | 9.8 % | 3.8 |
| notify after unlock (64) | 180.3 µs | 143.7 µs | 49.2 % | 10.9 % | 3.0 |
| **both (80)** | 149.3 µs | 116.1 µs | **23.4 %** | **7.3 %** | 3.0 |
| `immediate`, process pinned | 120.0 µs | 87.6 µs | 27.3 % | 7.7 % | 4.0 |

## Attribution

Of about 61 µs added per event under `immediate`:

- **About 34–38 µs is on the producer thread**, and removing the notify removes it (switch 1: producer +4 µs). In a
  WSL2 guest, waking a thread that sleeps on another virtual CPU costs the waker an inter-processor interrupt and
  hypervisor exit. With the whole process on one CPU the producer pays about 9 µs per record for the same notify
  (88.9 against 80.0 µs pinned), against about 38 µs across CPUs, so the price is the cross-CPU path, not the futex
  call.
- **About 6–7 µs is the writer's work** (switch 8 against `immediate`: 5.5 points). SHA-256 is about 4.6 µs (3.7
  points), the write calls about 2.5 µs (2.0 points). Making the writer faster cannot reach 30 %.
- The rest is the writer's own wake and sleep per record (one more voluntary switch per event).

Lock contention is not the cause on its own: issuing the notify after unlock changes nothing by itself (switch 64,
49.2 %). It matters only once the writer runs on the producer's CPU: a writer woken under the lock on the same CPU would
run, block on the mutex and sleep again.

## Consequence for the correction

- Keep one wake per record (the `immediate` contract) and remove the cross-CPU wake: the writer waits on the producer's
  CPU, and the producer notifies after unlocking. This is switch 80, the only valid-capture variant under 30 % that
  keeps `immediate` semantics. Implemented as the explicitly selectable policy `colocated`
  ([corrective implementation](V85_A4_A2F1_CORRECTIVE_IMPLEMENTATION.md)).
- Batching policies avoid the per-record wake by design. They are not `immediate`, and their results are never reported
  as an `immediate` improvement.
- Writer micro-optimisation (hashing, encoding, I/O) is rejected as a route to 30 %: its whole cost is about 5.5 points.

## Limits of this evidence

Exploratory: WSL2 on a laptop, a software pty device, 6 rounds per pilot. The cross-CPU wake cost is a property of this
virtualised host; on bare metal it may be smaller, and so may A2-F1 itself. The formal measurement is the matched
campaign ([evidence](V85_A4_MATCHED_BENCHMARK_EVIDENCE.md)). It confirms the pilots: `immediate` 51.0 % (CI 49.3–52.6),
`colocated` 24.7 % (CI 23.4–26.2), 20 blocks.

## Corrective campaign: can a cheaper wake fix `immediate`?

No. Every wake primitive tried costs the signalling thread about the same when the writer sleeps on another virtual CPU.
Evidence: `c/c2/wake-1.jsonl` (`scripts/c2_wake.cpp`; 5 rounds of 8,000 records; load about 2, exploratory).

| Mechanism | Process CPU per record | Signalling cost |
|---|---|---|
| none | 32.3 µs | 0.2 µs |
| condition variable; after unlock; raw futex | 62.3; 62.9; 63.5 µs | about 20 µs |
| eventfd; pipe with a synchronous wake | 67.3; 69.9 µs | 21.8; 22.6 µs |
| 50 µs bounded spin, then futex | 87.5 µs | 19 µs |
| condition variable, both threads on one CPU | **49.2 µs** | 17 µs |

The cross-CPU modes delivered about 0.6 wakes per record, because records arriving while the writer woke were taken
together. The per-record figures therefore understate the cost of one wake.

**False sharing** was tested by putting the shared fields on separate cache lines (`c/c2/false-sharing.json`, 6 rounds):
`immediate` added 46.5 % CPU with the change and 42.4 % without. No benefit, so it was rejected.

**Conclusion.** Under `immediate`, each record needs one wake of a sleeping thread, and on this host that wake costs more
than the 30 % limit allows unless the writer is placed on the producer's CPU. That placement is `colocated`. A2-F1
therefore stays **open** for `immediate`. The measured alternatives are `colocated` (same semantics, opt-in), `batch` and
`adaptive`.

## Upstream-assisted campaign: what remains possible for `immediate`

New hypotheses only; rejected experiments were not repeated. 20 matched blocks, same method as before
([evidence](V85_A4_MATCHED_BENCHMARK_EVIDENCE.md)), sources in the [research report](V85_A4_UPSTREAM_RESEARCH.md).

| Hypothesis | Result | Decision |
|---|---|---|
| H1: SHA-256 through the CPU's instructions lowers the writer's work | `immediate` 50.2 % → **47.7 %** (46.9–48.4); `colocated` 24.6 % → 21.8 %; `adaptive` 31.7 % → 28.3 % | **Kept.** Not enough for `immediate` |
| H2: the producer encodes, hashes and frames the record; the writer only does disk I/O and is notified when `immediate` would write anyway | **12.7 %** (12.2–13.4), 11.0 % with H1 | Works, but it is **not `immediate`**: isolated prototype |
| Short scheduler slice for a `colocated` writer | CPU 43 instead of 40 µs per event. Longest waits get shorter, ordinary offers slower ([A4-R1](V85_A4_WAKEUP_AND_CONTEXT_SWITCH_ANALYSIS.md)) | No help for A2-F1; not adopted |
| Writer that polls every 1 ms | About 21 ms of CPU per second when idle | Rejected |

### Why 30 % is out of reach for `immediate` on this host

1. `immediate` promises one wake of a sleeping writer per record. At these rates the writer sleeps at 99–100 % of admissions.
2. The producer pays 34–38 of the about 61 µs added per event for that wake. The limit allows about 37 µs in total (30 % of about 124 µs).
3. So even a writer with no work of its own would sit at about the limit. H1 confirms it: a four times faster digest gained 2.5 points.
4. What is left is to wake less often, or to wake on the same CPU. The first changes the policy; the second is `colocated`.

### Best results, and what each option means

| Option | Added CPU | Loss | Change needed | Compatibility |
|---|---|---|---|---|
| `immediate` with H1 | 47.7 % | 11.3 % | None | None. **Fails the limit** |
| `colocated` with H1 | 21.8 % | 7.3 % | None; opt-in today | One wake per record is kept; long waits when the producer saturates its CPU (A4-R1) |
| Producer-side commit (H2 with H1) | 11.0 % | 3.9 % | A new, named policy value | Additive enum value, no format change. The record reaches the operating system by the same 8 KiB, 64-record or 50 ms rule, but until then it waits with the producer: 15 ms at 1,000/s, 50 ms at 200/s. In bursts an admission takes 2.3 µs (median) instead of 0.9 µs, because the producer hashes |
| `batch` 16 with H1 | 10.4 % | 1.5 % | None; opt-in today | Up to 2 ms before the writer takes a record |

**A2-F1 stays OPEN.** No permanent exception is proposed by this report. The owner can keep the limit and leave A4 blocked, authorise
producer-side commit as a new policy, or name the policy that has to meet the limit.

## Architecture campaign: independent challenge of this root cause

The attribution above was tested again with ten competing hypotheses, predictions written first, and minimal programs without capture,
storage, hashing or queue ([method, tables and verdicts](V85_A4_EXECUTION_TOPOLOGY_DECISION.md)). Evidence: `v/root/`.

- **Confirmed:** the cost sits in waking a sleeping thread on another CPU (51.2 µs), not in locks, copies, storage, migration, instrumentation or CPU accounting.
- **Refined:** about half of that wake is the restart of a halted virtual CPU. In the engine, keeping both CPUs awake lowers the added cost from 63.0 to 27.4 µs per record.
- **Corrected:** the environment does not explain the whole failure. In the acceptance benchmark with CPUs kept awake the baseline gets cheaper too, and
  `immediate` still adds 36.9 % (29.9–40.2). A pass on bare metal must not be assumed.
- New figure for `immediate` on `0fa4bd3`: 48.4 % (47.4–49.4). **A2-F1 stays open.**

## Final campaign: what the wakes achieve

At 3,000 records/s `immediate` asks for 1.000 wake per record and makes 0.075 file writes per record. **About 92 % of its wakes write nothing**; they move a record between two
buffers of the same process. Forced kills show no safety gained by that move: commit points, which skips those wakes, loses 0.22 more records on average (0.09–0.36).
`immediate` measured 47.7 % (46.9–48.3). **A2-F1 stays open** ([selection](V85_A4_ARCHITECTURE_SELECTION.md)).
