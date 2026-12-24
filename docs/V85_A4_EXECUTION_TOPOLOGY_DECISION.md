# V8.5 stage A4: execution topology decision

Status: **recommendation for owner review. Nothing here is adopted.** All measurements are exploratory: one laptop (Ryzen 7 5800H,
about 1.95 GHz while measuring), WSL2, a software serial device, captures on a memory file system unless ext4 is named. Prototypes stay
outside the repository. The product code measured is `0fa4bd3`. Labels: **[M]** measured, **[C]** computed from measurements, **[A]** analysis only.

> A later campaign built and measured the best new candidate named here, producer-side commit, as "commit points". It confirms the recommendation to keep the
> existing engine. Current figures and decision: [architecture selection](V85_A4_ARCHITECTURE_SELECTION.md). This document stays as the record of the earlier comparison.

## 1. Decision in brief

- **No design tested meets every mandatory requirement. A4 stays NO-GO.** The blocker is A2-F1: `immediate` adds 48.4 % CPU against a limit of 30 %.
- **Recommended: no new topology in production.** `batch:16:2000` and `colocated` exist, are opt-in and meet the CPU and loss limits.
  A shorter `flush_interval_s` bounds the wait for sparse data at about 5 ms.
- **Best new candidate, if the owner wants a further policy:** producer-side commit (C, or C5 with a 5 ms flush). It cannot count for `immediate`.
- **Rejected:** fused run-to-completion (B), the hybrid flush controller (D), BCNA, every HONCA combination, adaptive Python batching.

## 2. Candidates and results

Closed loop: 20 paired blocks, 180 runs. Open loop: 5 blocks per load, 640 runs. No failed or removed run. [M]

| Id | Topology | Added CPU (95 %) | Loss (95 %) | Added µs per record at 3,000/s | Offer p50 | Gate failed |
|---|---|---|---|---|---|---|
| A0 | `immediate`, current | 48.4 % (47.4–49.4) | 11.7 % (11.2–12.9) | 61.8 | 39.4 µs | **CPU** |
| A3 | `colocated`, current | 22.7 % (22.0–23.2) | 7.6 % (7.2–8.3) | 21.6 | 8.8 µs | none |
| AD | `adaptive`, current | 29.4 % (28.2–**30.4**) | 7.3 % (6.8–7.7) | 34.6 | 10.8 µs | **CPU** (upper bound) |
| P16 | `batch:16:2000`, current | 10.1 % (9.5–11.6) | 1.5 % (1.1–2.0) | 12.2 | 3.3 µs | none |
| B | Fused: the producer also calls `write` | 6.9 % | 2.8 % | 7.1 | 4.9 µs | **Storage stall**: a 100 ms stall blocks an offer for 100.7 ms |
| C | Producer-side commit | 10.5 % (9.6–12.2) | 3.7 % (3.1–4.0) | 12.8 | 4.9 µs | none; not `immediate` |
| C5 | C with a 5 ms flush | 11.1 % (10.3–12.1) | 3.3 % (2.5–3.5) | 13.6 | 4.9 µs | none; not `immediate` |
| D | C with an adaptive 1–5 ms flush | 11.2 % (10.3–12.3) | 3.3 % (2.5–4.1) | 13.2 | 4.9 µs | none; no gain over C5 |

**Visibility.** The 15–50 ms wait for sparse data is the flush interval, not the wake. At 200/s the median record becomes readable after
about 25 ms (longest about 50 ms) under every policy with the 50 ms default, `immediate` included. With 5 ms it is 2.8 ms (`immediate`),
3.1 ms (C5) and 3.0 ms (D). `flush_interval_s` is already public, so this needs no new policy.

**Cost of C, C5 and D.** The producer hashes, so bursts raise late starts (median 21, 102 and 51, against 0 for A0).

## 3. Weighted matrix

Weights, scores and gates were fixed before the campaign's final runs. A failed gate removes a candidate whatever its score.

| | P16 | A3 | C | C5 | D | AD | A0 |
|---|---|---|---|---|---|---|---|
| Total | **90.7** | 89.4 | 84.5 | 83.8 | 83.3 | 79.1 (gate failed) | 74.7 (gate failed) |

**The first place is not robust.** `colocated` leads if correctness weighs 1.5 times, if CPU weighs half, with CPU 10 and latency 30, or with
latency taken at 10,000/s. C5 and D lead with latency taken at 200/s. The exposure rule has a tolerance of 5 %, fixed after the pilot; without it C, C5 and D
drop to 78.5, 77.8 and 77.3 and the leaders do not change.

**Correction: the memory score is not evidence.** The peak memory read by the load program was inherited from the benchmark process that started it, so
every candidate got the same 10 points. It separated nobody. A true reading can only lower a prototype's score by its own extra memory. The endurance
figures use another reading and are not affected.

## 4. Root cause, challenged

Ten explanations were written down with predictions before the probe was compiled. 384 runs, 8 shuffled blocks, 0 failed. [M]

| Step (3,000 records/s, two pinned CPUs) | Added CPU per record |
|---|---|
| Clock reads; lock; lock, copy and queue; notify with nobody waiting | 0.4–0.7 µs |
| Wake system call with nobody waiting | 1.4 µs |
| Interrupt to a running thread on another CPU | 9.6 µs in the call |
| Second thread that wakes **itself** by timer, no notification | 18.7 µs |
| **Wake a sleeping thread on another CPU** | **51.2 µs** |
| The same, the writer's CPU kept awake | 24.8 µs |
| The same, both CPUs kept awake | 19.3 µs |
| Wake a sleeping thread on the **same** CPU | 13.2 µs |

| Hypothesis | Verdict |
|---|---|
| Restart of a halted virtual CPU | **Supported; the largest part of the absolute cost.** Keeping the writer's CPU awake halves the bare wake. In the real engine `immediate` falls from 63.0 to 27.4 µs with both CPUs awake |
| Slow interrupt between virtual CPUs | Contributes, about a fifth |
| Any second sleeping thread costs something | Contributes, about a third: the writer's own sleep and wake |
| CPU accounting artefact | **Rejected.** An independent spinner on both CPUs lost 20.3 µs per record where the CPU clock charged 19.3 |
| Low clock | Real (about 1.95 GHz) and equal in all variants. Raises the microseconds; no evidence that it changes the ranking |
| Cache lines, atomics, lock | **Rejected**, below 1 µs |
| Futex software path or redundant notification | **Rejected**, 1.4 µs |
| Thread migration, SMT sibling | **Rejected.** No migrations; a sibling costs as much as another core. Only the same CPU is cheaper |
| Benchmark instrumentation | **Rejected.** Stage timing on 63.0, off 63.4 µs |
| File system | **Rejected.** B includes every write at 7 µs; the wake costs the same on ext4 and in memory |

On the same laptop under Windows itself, the comparable call takes 3.4 µs instead of 36. This is a different system and primitive, so it shows only that
the hardware does not force the cost. It is not a native Linux result.

**Does this explain the failed limit? Partly.** The acceptance benchmark was repeated with device and runtime on three CPUs, 8 paired blocks. [M]
It is a diagnostic: spinners burn whole CPUs, so it can never count as a pass.

| CPUs | Baseline | `immediate` added | `colocated` added |
|---|---|---|---|
| Normal | 122.9 µs | 61.3 µs, 49.9 % (46.7–50.8) | 27.1 µs, 22.1 % (21.4–23.2) |
| Kept awake | 99.7 µs | 36.3 µs, 36.9 % (29.9–40.2) | 24.8 µs, 25.1 % (24.2–29.9) |

The baseline contains wakes too, so it also gets cheaper. An earlier run with spinners on all 16 CPUs gave 46.4 % (34.4–56.3); the prediction
that it would fall well below 48 % failed, and that run is kept.

- **Immediate cause:** one wake of a sleeping thread per record.
- **Underlying causes:** the `immediate` contract, which demands that wake, and WSL2, which makes it expensive by halting idle virtual CPUs.
- **Contributing:** the inter-CPU interrupt and the writer's own sleep and wake.
- **Not shown:** that `immediate` would pass on bare metal. The interval reaches 29.9 %, but the median stays above the limit.

**Simplest targeted correction.** Keeping the writer's CPU awake needs spinning, which the plan forbids, or a system setting, which is not the
product's to change. Avoiding the other CPU is `colocated`, which exists. No further product change follows from the root cause.

## 5. Cost model

| Part of the closed loop, per record | µs | Label |
|---|---|---|
| Baseline without capture | 122.5 | [M] |
| Allowed by 30 % | 36.8 | [C] |
| Added by `immediate` | 59.4 | [M] |
| of which everything except the handoff (encode, hash, frame, write, bookkeeping) | about 7 | [M], design B, open loop |
| of which the handoff | about 52 | [C] |
| **Reduction needed** | **about 23, or 43 % of the handoff** | [C] |

Removing all work except the handoff would still leave about 52 µs, or 43 %. So no change to hashing, encoding, allocation, queueing or storage can
bring `immediate` under 30 % here. Savings from fewer wakes and from cheaper wakes overlap and must not be added.

## 6. BCNA (completion-driven I/O): rejected

1. **Feasibility.** The kernel supports io_uring. Ext4 refuses non-blocking buffered writes, so the kernel wakes a worker of its own: the wake moves, it does not disappear.
2. **Overlap.** With grouped submission BCNA is design C with another submitter.
3. **Cost model.** To replace the wake, one submission may cost at most half of a wake (rule fixed before the measured runs).
4. **Evidence.** Submission probe only, 232 runs, 0 failed; an engine prototype was not justified. [M]

| Added µs per record at 3,000/s, ext4 | One per record | One per 13 records |
|---|---|---|
| Writer wake (today) | 60.1 | 8.6 |
| io_uring | 117.0 | 13.5 |
| io_uring, deferred completion | 62.6 (30.5–65.3) | 8.5 |
| io_uring, kernel polling thread | 355.6 | not run |
| `write` in the producer | 9.5 | 2.6 |

5. **Compliance.**

| Requirement | Result |
|---|---|
| `immediate` CPU ≤ 30 % | **Fail**: the submission alone costs at least as much as the wake |
| Loss ≤ 15 % | Not measured; no engine prototype |
| `immediate` semantics | Possible per record; lost when grouped [A] |
| Python p50, tail, late starts | No effect expected: the interpreter lock is the cause [A] |
| Bounded memory | Possible with fixed slots [A] |
| Storage stall | Pass in the probe: 0 late starts with asynchronous modes and with today's wake; 740–777 with a direct write |
| Stop, cancel, flush deadline | Need a helper thread or timeout requests [A] |
| Order, integrity | Need one outstanding write or linked requests [A] |
| Durability | Unchanged if the final sync stays [A] |
| Portability | **Fail as the only path**: Linux only, and the default container filter refuses it (`Operation not permitted`) [M] |
| API, ABI, format | No change needed [A] |

6. **Against the strongest existing candidate.** At best about 82 points [A] against 90.7 for `batch` 16, with more code and a mandatory fallback.
7. **Remaining risks.** Kernel differences, container filters, new failure ordering.
8. **Decision: reject** for `immediate`; no reason to investigate the grouped form.

## 7. HONCA (combined hybrid): rejected

1. **Feasibility.** The parts can be combined; three combinations were built and measured (6 closed-loop blocks, 3 open-loop blocks, 0 failed). [M]
2. **Interaction.**

| Combination | Added CPU | Better parent | Loss | Interaction (0 = savings add up) |
|---|---|---|---|---|
| H1: producer preparation + `colocated` | 22.8 % (21.2–24.2) | 22.4 % | 7.3 % | −0.6 (−2.3 to 1.4) |
| H2: producer preparation + `batch` 16 | 10.4 % (8.8–11.8) | 9.9 % | 1.7 % | −0.2 (−3.5 to 1.0) |
| H3: producer-side commit + `colocated` | 7.3 % (5.4–9.1) | 8.7 % | 2.1 % | **+23.5 (21.3–24.6)**: almost full overlap |

| Mechanism | Helps | Duplicates or conflicts |
|---|---|---|
| Fewer wakes (`batch`, C) | CPU, loss | Leaves `colocated` little to save |
| Same-CPU wake (`colocated`) | CPU, offer p50 | A busy producer delays the writer (A4-R1) |
| Preparation by the producer alone | nothing measurable | Lengthens each offer and bursts |
| 5 ms flush | visibility of sparse data | About 1–2 µs per record at 3,000/s, more at low rates |
| SHA instructions | writer work, all policies | Independent; already in |
| Queue memory and logger fixes | memory | Independent; already in |
| Asynchronous storage | nothing (section 6) | Adds its own wake |
| Spinning | the wake | Costs a CPU; rejected earlier |
| Race-free notification, private futex, bounded queue | — | Already in the engine |

3. **Selected:** none beyond what the product has. **Rejected:** all three combinations; none reached the 2-point gain fixed beforehand.
4. **Cost model.** Section 5. HONCA has no part that makes one cross-CPU wake per record cheaper.
5. **Controlled results.** The table above.
6. **Compliance.**

| Requirement | H1 | H2 | H3 |
|---|---|---|---|
| CPU ≤ 30 %, loss ≤ 15 % | pass | pass | pass |
| `immediate` semantics | as `colocated`: one wake per record | **no** | **no** |
| Python p50, tail, late starts | unchanged | unchanged | unchanged |
| Adaptive CPU | not addressed | not addressed | not addressed |
| Storage stall: longest offer | 0.14 ms | 0.12 ms | 0.10 ms |
| Busy producer: longest offer | 0.16 ms | 0.15 ms | 0.11 ms |
| Bursts: late starts, median | 50 | 0 | 0 |
| Order, integrity, format, API, durability | as the producer-side prototype; H cells not separately fault-tested | same | same |
| One-hour endurance | not run: rejected first | same | same |

7. **Against single designs.** No better than `batch` 16 or `colocated` on the acceptance measure. H3 lowered offer p99 at 3,000/s from 55 to 18 µs; three blocks, so an observation only.
8. **Complexity.** More state in one engine: chain ownership, placement and write points together.
9. **Portability.** Placement works on Linux only; elsewhere it falls back.
10. **Recommended:** section 1. 11. **Fallback:** section 9. 12. **Blocker:** A2-F1. 13. **Owner decisions:** section 11.

## 8. Python path

252 runs, 0 failed blocks removed. Paced 3,000 events/s. The Python rows use an in-memory device; the native rows use the runtime's in-process synthetic device. [M]

| Setup | p50 | p99.9 | CPU per event | Late starts per block | p99.9 in bursts |
|---|---|---|---|---|---|
| V8.4 | 129 µs | 400 µs | 343 µs | 19 | — |
| `batch:64` (default) | 145 µs | 370 µs | 291 µs | **554** | 0.97 ms |
| `batch:16` | 146 µs | 373 µs | 297 µs | 7 | 2.19 ms |
| `batch:1` | 127 µs | 397 µs | 351 µs | 1 | 2.05 ms |
| Adaptive batching candidate | 147 µs | 382 µs | 306 µs | 5 | 1.10 ms |
| Native runtime owns the session, `batch` 16 | **70 µs** | **205 µs** | **114 µs** | 0 | not comparable |

- The adaptive candidate **fails its preset rule** (p50 not better, more CPU than `batch:16`, burst p99.9 +22 % over `batch:64`). Rejected.
- No batch size fixes everything. The default stays 64 until the owner decides.
- Letting the existing native runtime own the session is the only option that improves p50, tail and CPU together at a steady rate. In bursts its median was higher
  (117 against 72 µs). It changes how a Python host acquires data, so it is a proposal for a later stage, with the Python path kept as fallback.

## 9. Fallback, migration, rollback

- **Fallback and rollback:** nothing changes, so none is needed. Every existing policy stays selectable.
- **If producer-side commit is approved:** a new opt-in value 4; an older library refuses it at `set_wake`. Before release it needs a bounded flush deadline, defined
  chain ownership when the policy changes during a capture, footer chain checks, fault injection, planted defects, sanitizers and one-hour endurance.
  Rollback is to stop selecting it; files are identical.

## 10. The questions asked

| Question | Answer |
|---|---|
| Can `immediate` meet 30 % without changing its meaning? | **Not on this host.** The handoff alone exceeds the limit |
| Is producer-side commit acceptable in latency and durability? | CPU, loss and stall limits: yes. Records wait in process memory until a write point, as they do today. It is another policy |
| Is a fused design a better foundation? | No. Lowest CPU, but a storage stall stops acquisition |
| Does a hybrid clearly beat fixed policies? | No |
| Can one unified architecture satisfy every requirement? | No, none found |
| Can persistent native execution resolve the Python findings? | At steady rates, yes; it changes ownership and needs approval |
| Best overall balance? | `batch` 16, with `colocated` close behind; the order depends on the weights |
| Simplest design that meets the CPU, loss and stall gates? | `batch:16:2000`, already present |
| Is a requirement limited by the system or the contract? | Yes: `immediate` demands one wake of a sleeping thread per record. The contract sets the count, the system sets the price |

## 11. Changes that need the owner's approval

1. How to resolve A2-F1: keep the limit and measure on bare-metal Linux, approve producer-side commit as a new policy, or name the policy that must meet the limit.
2. The Python default batch size (64 or 16), and V85-D22.
3. Acceptance of A4-F2, A4-F4 and A4-R1 as documented limits. (A4-F8 has since been corrected.)
4. Publication for hosted CI on the exact commit (Clang and ARM64 have not compiled the new code).

## 12. Limits of this evidence

- No bare-metal Linux, ARM64, physical device or power-loss result. Results do not carry over to other hosts.
- Small file reads, small downloads and document writing took place during some timing runs.
- The HONCA cells have 6 and 3 blocks. Burst and overload rows define "late" by a schedule that no Python setup can keep.
- Upstream systems were read, not run ([research](V85_A4_UPSTREAM_RESEARCH.md)); nothing here ranks PulseBridge against them.
