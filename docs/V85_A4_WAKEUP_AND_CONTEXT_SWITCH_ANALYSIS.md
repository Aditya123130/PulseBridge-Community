# V8.5 stage A4: wakeup and context-switch analysis

Status: **exploratory (WSL2).** Two measurements, both on `04e7eba`:

1. **Wake counters through the C interface** (`scripts/a4_wakes.py`, output `a4/wakes.json`, table
   `a4/wakes-table.md` from `scripts/a4_wakes_table.py`). One producer thread offers records at a fixed rate,
   busy-waiting between offers, so its CPU is fully busy. That is the worst case for `colocated`. Seven configurations
   (budget 2 ms) at 200, 1,000, 3,000 and 10,000 records/s. Flush interval 50 ms. These are diagnostic counts, not CPU
   figures.
2. **Context switches of the runtime process** in the closed loop (`ru_nvcsw` and `ru_nivcsw` per event, 20 matched
   blocks; [matched evidence](V85_A4_MATCHED_BENCHMARK_EVIDENCE.md)).

## Invariants checked in all 28 runs

| Invariant | Result |
|---|---|
| `notifies ≤ batches`: at most one notify per writer wait, so no notify storm | Holds in 28 of 28 |
| Complete capture, `written = admitted`, file verifies | 28 of 28 |
| `batched_records ≤ written`, and the difference ≤ high water | 28 of 28. The counters are read before stop, so records still queued then (1–3) are taken after the read |
| No lost wakeup: every record taken within budget + scheduling slack | Largest wait 6.2 ms (`colocated`, 10,000/s); the engine's fault matrix bounds the wait at budget + 500 ms |

## Counters (from `a4/wakes-table.md`)

| Policy | Rate | Notifies per record | Batches per record | Max batch | Max queue wait | Target changes |
|---|---|---|---|---|---|---|
| `immediate` | 200 / 1k / 3k / 10k | 1.00 / 1.00 / 1.00 / 0.95 | 1.00 / 1.00 / 1.00 / 0.98 | 1 / 2 / 1 / 6 | 0.63 / 0.44 / 0.31 / 0.56 ms | 0 |
| `colocated` | same | 1.00 / 1.00 / 1.00 / 0.91 | 1.00 / 1.00 / 1.00 / 0.92 | 1 / 4 / 2 / **62** | 2.8 / 3.3 / 0.29 / **6.2 ms** | 0 |
| fixed 4 | same | 1.00 / 0.00 / 0.25 / 0.25 | 1.00 / 0.33 / 0.25 / 0.25 | 1 / 4 / 4 / 6 | 2.2 / 2.6 / 1.2 / 0.58 ms | 0 |
| fixed 16 | same | 1.00 / 0.00 / 0.00 / 0.06 | 1.00 / 0.33 / 0.14 / 0.06 | 2 / 3 / 8 / 17 | 2.7 / 2.3 / 2.5 / 1.7 ms | 0 |
| fixed 64 | same | 1.00 / 0.00 / 0.00 / 0.00 | 1.00 / 0.33 / 0.14 / 0.05 | 1 / 5 / 9 / 27 | 2.7 / 4.0 / 2.9 / 2.7 ms | 0 |
| timeout | same | 1.00 / 0.00 / 0.00 / 0.00 | 1.00 / 0.33 / 0.14 / 0.05 | 1 / 4 / 8 / 26 | 2.2 / 2.2 / 2.4 / 2.6 ms | 0 |
| adaptive (64, 2 ms) | same | 1.00 / 1.00 / 0.42 / 0.11 | 1.00 / 1.00 / 0.42 / 0.11 | 1 / 1 / 3 / 11 | 0.49 / 0.40 / 0.89 / 1.0 ms | 0 / 0 / **272** / 3 |

## Readings

- **Batching replaces notifies with timed wakes.** At 1,000/s, fixed policies take about 3 records per 2 ms budget,
  with almost no notifies (the writer sleeps to its deadline). The wake count is set by the budget, not by the rate.
- **`colocated` keeps one notify per record**, as `immediate` does. With the producer CPU fully busy, the writer
  competes with it for that CPU. At 10,000/s the writer ran less often: batches of up to 62 records and a wait of up to
  6.2 ms, against 6 records and 0.56 ms for `immediate`. Admission never waited (the queue is bounded and refuses
  explicitly), and every record was written. This is the latency cost of `colocated`. It is largest when the producer
  saturates its CPU. The closed loop, where the producer sleeps on serial reads, did not show it in throughput.
- **Adaptive oscillates at small targets (finding A4-F1).** At 3,000/s with a 2 ms budget, the wanted target
  (B/2 ÷ EWMA gap) sits near 3. The hysteresis band is `max(1, target / 4)`, which is 1 for any target below 8, so a
  wanted value moving between 2 and 4 changes the target at almost every dwell opportunity: 272 changes in 9,000
  admissions, against a dwell bound of 9,000 ÷ 32 = 281. The dwell keeps it bounded, and no starvation or lost wakeup
  followed (all records within 0.89 ms, capture complete). It is still oscillation in the §7 sense, so the
  "no oscillation" requirement is **not met** for `adaptive` at small targets. A proposed remedy is a hysteresis band of
  at least 2, or a relative band, with the collapse to 1 kept. Not implemented in A4: it changes an opt-in policy's
  behaviour after measurement, and is left to the owner.

## Closed-loop context switches (20 blocks, per event)

| Policy | Voluntary | Involuntary |
|---|---|---|
| no capture | 2.01 | 0.000 |
| `immediate` | 3.01 | 0.000 |
| `colocated` | 3.01 | **0.800** |
| fixed 4, 16, 64, timeout | 2.26 | 0.000 |
| adaptive | 2.37 | 0.000 |

- `immediate` and `colocated` add one voluntary switch per event: the writer's wait and wake for each record.
- Batching adds about 0.25 per event. In the closed loop at about 3,000/s with a 2 ms budget, that is the writer's
  timed wakes plus its flushes.
- `colocated` adds about 0.8 involuntary switches per event. The writer and the producer share a CPU, and the scheduler
  preempts one for the other. This is the intended mechanism: a same-CPU handoff instead of a cross-CPU wake, which
  costs the producer less ([root cause](V85_A4_A2F1_ROOT_CAUSE.md)).

## Limits

There is no perf, strace or valgrind on this host. Wakeups are the engine's own counters, which `pb_wake_stats`
documents. Context switches come from `getrusage` of the runtime process. Both are counts, not timings. WSL2 only.

## Corrective campaign: wake counters on `94732a0`

Three repetitions of the same 28 runs, load about 1 (`c/c7/wakes-1.json` to `wakes-3.json`). All 84 captures are complete and
verified, with written = admitted.

| Adaptive (64, 2 ms) | 200/s | 1,000/s | 3,000/s | 10,000/s |
|---|---|---|---|---|
| Target changes, three repetitions | 0 / 0 / 0 | 0 / 0 / 0 | **1 / 1 / 1** (was 272) | 4 / 8 / 4 |
| Notifies per record | 1.00 | 1.00 | 0.51 (was 0.42) | 0.12–0.13 |
| Longest queue wait | 0.65–0.71 ms | 0.32–0.38 ms | 0.55–1.03 ms | 1.0–2.1 ms |

The rule fixed beforehand was at most 10 changes in 9,000 admissions at 3,000/s, in every repetition. **A4-F1 is corrected.** The
price is the higher wake rate at 3,000/s, registered as A4-F4 ([evidence](V85_A4_MATCHED_BENCHMARK_EVIDENCE.md)).

`colocated` with a saturated producer CPU still shows long waits: 3.8–4.7 ms at 3,000/s and 5.5–6.3 ms at 10,000/s, with batches of
up to 63 records, against 0.3–0.6 ms for `immediate`. **A4-R1 is not mitigated.**

In the closed loop, voluntary and involuntary switches per event are unchanged for every policy except adaptive (2.52 voluntary,
was 2.36).

## Upstream-assisted campaign: A4-R1, long `colocated` waits

Five blocks per case on `f9fdfc8` (`u/native/candidate.jsonl`, `u/phase/candidate.jsonl`). Every capture was complete and nothing was
refused. The table gives the range of the longest wait over the five blocks.

| Load | `colocated` | `immediate` | Main cause of the `colocated` wait |
|---|---|---|---|
| Idle for one second, then records | 0.3–0.4 ms | 0.2–0.5 ms | — |
| Paced, 200 to 8,000/s | 0.2–2.2 ms | 0.3–0.5 ms | Occasional delay on a shared CPU |
| Producer busy all the time, 3,000/s | **2.3–17.8 ms** | 0.3–2.7 ms | The policy: writer and producer share one CPU |
| Producer busy all the time, 10,000/s | **5.0–6.7 ms** | 0.4–0.5 ms | The policy |
| Contention that starts and ends (3,000, 10,000, 20,000/s, back to 3,000/s) | 5.6–6.6 ms during, at most 0.3 ms after | 0.4–0.7 ms | The policy; it recovers at once |
| 32 busy processes on 16 CPUs | 4.0–4.9 ms | **10.7–10.8 ms** | The host's scheduler |

- **Architectural part.** While the producer never sleeps, the writer has to wait for its turn on the same CPU. The 4–7 ms fit the
  scheduler's time slice at 250 ticks per second. `immediate` does not have this wait, because its writer runs on another CPU.
- **Host part.** On an overloaded host `immediate` waits longer than `colocated`. That delay is not caused by the wake policy.
- The 17.8 ms is one block of five and is kept. No cause was isolated.

**A shorter scheduler slice** for the writer (0.1 ms, isolated prototype, Linux 6.12 or later, no privilege needed) was measured in the same
blocks:

| | `colocated` | With the short slice |
|---|---|---|
| Longest wait, busy producer, 3,000/s | 2.3–17.8 ms | 0.3–3.8 ms |
| Longest wait, busy producer, 10,000/s | 5.0–6.7 ms | 4.0–4.1 ms |
| Offer p50, paced 3,000/s | 8.8 µs | 22.7 µs |
| CPU per event, paced 3,000/s | 40 µs | 43 µs |
| Offer p99 in bursts of 64 | 31 µs | 65 µs |

It shortens the longest wait but does not remove it, and it makes the ordinary case slower for the producer. A single exploratory block had
suggested the opposite effect on the wait; these five blocks replace it. It is **not adopted**: the result is a trade-off, and it would add an
undocumented scheduling request to an existing policy. **A4-R1 stays open** as a documented limit: do not choose `colocated` when the
producer keeps its CPU fully busy.
