# V8.5 research report (M15): writer wake policies under realistic arrivals

> **Later change (stage A0, commit 0c4dcbf):** the owner chose option B. The Python engine now defaults to
> `batch` (64 records, 10 ms); the native engine keeps `immediate`. This document describes the
> state before that. See the [O2 findings](V85_A0_O2_D18_FINDINGS.md).

Status: **pre-registered**. Sections 1–7 were committed before any study data was collected.
Results, deviations and conclusions are added below them and do not change them.

## 1. Question

V8.5 adds three capture writer wake policies (M08):

- `immediate`: the V8.4 behaviour, and the default;
- `batch`: a fixed batch size and latency budget;
- `adaptive`: the batch size follows the arrival rate under the same budget.

The question is whether `adaptive` keeps the efficiency of batching at high rates without adding
budget-sized delay at low rates. The study compares it with `immediate` and two fixed `batch`
settings across arrival shapes taken from sensor, robotics and burst telemetry.

## 2. Prior work, and what is claimed

Trading a bounded delay for fewer wakeups is long established:

- **Small-packet coalescing.** Nagle, *Congestion Control in IP/TCP Internetworks*, RFC 896, 1984.
- **Group commit** of log writes. DeWitt et al., *Implementation Techniques for Main Memory
  Database Systems*, SIGMOD 1984.
- **Interrupt mitigation and polling under load.** Mogul and Ramakrishnan, *Eliminating Receive
  Livelock in an Interrupt-Driven Kernel*, ACM TOCS 15(3), 1997. Salim, Olsson and Kuznetsov,
  *Beyond Softnet*, USENIX ALS 2001 (Linux NAPI).
- **Adaptive batch sizing under a latency objective.** Crankshaw et al., *Clipper: A Low-Latency
  Online Prediction Serving System*, NSDI 2017. Clipper uses AIMD.

Supporting methods:

- **Queue occupancy, rate and wait** are related by L = λW. Little, *Operations Research* 9(3), 1961.
- **Williams designs** balance position and first-order carryover. Williams, *Australian Journal of
  Scientific Research* A2, 1949.
- **Open-loop arrivals** avoid coordinated omission: a late producer does not delay the next
  scheduled arrival.

The V8.5 policy is an application of these ideas to one capture writer. Its rate estimate is an
EWMA of admission gaps: batch size = budget/2 ÷ mean gap, with hysteresis and immediate
collapse. **No novelty is claimed.** The contribution is the measured trade-off on this code,
including where it does not help.

## 3. Hypotheses (pre-registered)

The budget is B = 10 ms and the maximum batch is 64 for `adaptive` and for the fixed
`batch:64:10000` arm. Each hypothesis is tested separately for each engine (native, Python).
A hypothesis fails for an engine if its stated condition is not met.

**H1. Fewer wakes and less CPU at rates of 1 kHz or more.** Workloads: `sensor`, `burst`,
`synthetic-market`. Measure the paired ratio adaptive ÷ immediate per round.

- The 95% interval of the median ratio of writer wakes per record lies wholly below 0.5.
- The 95% interval of the median ratio of process CPU per record lies wholly below 0.90.

**H2. Bounded delay.** In every `adaptive` run of every workload except `overload`, the longest
queue wait (`max_queue_wait_ns`, exact) is at most B + 5 ms = 15 ms.

**H3. No budget-sized delay at low rate.** Workload: `low-rate`.

- The median over rounds of the `adaptive` queue-wait p99 upper bound is below 1.05 ms
  (bucket bound 2^20 − 1 ns).
- **Negative control:** the median `batch:64:10000` queue-wait p50 upper bound is at least
  8.39 ms (bucket bound 2^23 − 1 ns). This shows the measurement can see a held record.

**H4. Every record is accounted for.** In every run of every arm:

- offered = admitted + rejected;
- admitted = written + failed + discarded + pending;
- pending is 0 after stop.

A run of `overload` may end with `queue_limit` or `byte_limit`. It may not lose a record that no
counter shows. Offers made after a capture has ended are refused, and the producer counts them
(`refused_offers`). The capture status does not count them, by the M12 contract.

Decision rule: if H1–H3 hold on both engines, the report recommends `adaptive:64:10000` as the
default to the owner. Changing the default stays the owner's decision. If any of them fails, the
default stays `immediate`, and the failure is reported as a result.

## 4. Workloads

All arrival times are generated from the round's seed. Each arm in a round sees the same arrivals.

| Workload | Arrivals | Mean rate | Records |
|---|---|---|---|
| `sensor` | Periodic 1 kHz, uniform jitter ±5% of the period | 1,000/s | 4,000 |
| `robotics` | Two periodic streams, 500 Hz and 200 Hz (offset 0.7 ms), merged | 700/s | 4,200 |
| `burst` | 250 records 50 µs apart, a burst every 250 ms | 1,000/s | 4,000 |
| `mixed` | Periodic 200 Hz + Poisson 300/s + 50 records 100 µs apart every second, for 8 s | about 550/s | about 4,400 |
| `low-rate` | Periodic 20 Hz | 20/s | 200 |
| `overload` | Three bursts of 2,000 back-to-back offers, 1 s apart; record limit 16 | Above writer capacity | 6,000 |
| `synthetic-market` | Log-normal gaps (σ = 1.5), mean 500 µs | 2,000/s | 4,000 |

`synthetic-market` is a labelled synthetic heavy-tailed arrival process. It is not market data.
It implies nothing about trading, and no exchange-grade use is claimed.

Each record is the same 1-sample record the capture benchmark uses (about 550 bytes), offered
through the acquisition path's `_offer_sample`. The producer sleeps until each arrival time.
If it is already late, it offers at once and records the lateness. Every run is a fresh process,
with `fsync` off and the default flush settings.

## 5. Arms

| Arm | Policy |
|---|---|
| `immediate` | V8.4 behaviour (the default) |
| `batch:16:2000` | Fixed 16 records or 2 ms |
| `batch:64:10000` | Fixed 64 records or 10 ms |
| `adaptive:64:10000` | Adaptive, at most 64 records, 10 ms budget |

## 6. Metrics

- **Writer wakes per record:** (`wakes_notified` + `wakes_timed`) ÷ admitted.
- **Process CPU per record:** process CPU time from the first arrival through `stop()` ÷ admitted.
  This includes the producer and the writer thread.
- **Queue wait:** p50 and p99 bucket upper bounds from stage timing (admission to take), and
  the exact longest wait.
- **Producer offer cost:** p50 and p99 per record.
- **Lateness:** the share of arrivals offered more than 1 ms after their scheduled time.
- **Accounting:** all status counters, `complete` and `primary_error`.

## 7. Analysis

- **Order and rounds.** 8 rounds per workload and engine. Each block of 4 rounds orders the
  arms by a Williams Latin square (as in `tools/capture_benchmark.py`), seeded from `--seed`.
- **Paired statistics.** Ratios are paired within a round. The interval is the percentile
  bootstrap of the median over rounds: 4,000 resamples, seed 0, the same estimator as the
  capture acceptance report.
- **Lateness.** Runs with more than 1% late arrivals are flagged as "the host did not hold the
  schedule" and are reported. They are not dropped. Lateness is not evaluated for `overload`.
- **Host.** The host is a WSL2 laptop. All results are provisional host-level evidence, not
  formal performance. Formal performance on a dedicated host is deferred.

## 7a. Pilot, before registration

Three single runs (native, `adaptive:64:10000`, seed 1) checked the generators and the harness.
They are not study data. Two design errors were found and corrected above before this section
was committed:

- With a 256-record limit, `overload` did not overload. The native writer kept up with 2,000
  back-to-back offers. The limit is now 16. A pilot of every engine and three arms then ended with
  `queue_limit`, and the identities held.
- Back-to-back offers are late by design, so lateness is not evaluated for `overload`.

## 8. Results

Sections 1 to 7a were committed (ca6ee95) before the study ran, and are unchanged.
The study ran once, from that commit with a clean `pi/`, `native/` and `tools/`
(`source_dirty: false`): 7 workloads × 2 engines × 4 arms × 8 rounds = 448 runs,
seed 8515, Python 3.14.4, x86_64, WSL2 kernel 6.18.33.2. Every run completed its
arrival schedule; no run was dropped. The raw runs and the report are listed in the
raw-evidence manifest (m15). WSL2 is a shared, unpinned host, so every figure here is
**provisional** in the sense of section 7: it ranks the arms on this host and is not a
performance acceptance.

### 8.1 Hypotheses

| Hypothesis | Native engine | Python engine |
|---|---|---|
| H1 fewer wakes and less CPU per record (sensor, burst, synthetic-market) | **Holds** | **Fails** (burst) |
| H2 adaptive max queue wait ≤ 15 ms outside overload | Holds (largest 10.80 ms, burst) | Holds (largest 10.85 ms, mixed) |
| H3 adaptive collapses at low rate; negative control | Holds (p99 upper 0.52 ms; control 16.8 ms) | Holds, at the boundary (p99 upper 1,048,575 ns against the limit 2^20 = 1,048,576 ns; control 16.8 ms) |
| H4 accounting identities, nothing pending | Holds in all 224 runs | Holds in all 224 runs |

Adaptive ÷ immediate, paired by round, median with 95% bootstrap interval:

| Workload | Engine | Wakes per record | CPU per record | H1 |
|---|---|---|---|---|
| sensor | native | 0.248 [0.25, 0.25] | 0.648 [0.62, 0.66] | holds |
| burst | native | 0.319 [0.31, 0.33] | 0.715 [0.71, 0.72] | holds |
| synthetic-market | native | 0.217 [0.20, 0.23] | 0.594 [0.58, 0.61] | holds |
| sensor | python | 0.233 [0.23, 0.23] | 0.680 [0.67, 0.70] | holds |
| burst | python | **1.128 [1.09, 1.15]** | **1.036 [1.02, 1.05]** | **fails** |
| synthetic-market | python | 0.243 [0.23, 0.25] | 0.699 [0.66, 0.71] | holds |

**Decision.** The registered rule needs H1 to H3 on both engines. H1 fails on the
Python engine, so the study does **not** recommend adaptive as the default. Immediate
remains the default, and adaptive remains opt-in. Changing the default stays the
owner's decision in any case.

### 8.2 The negative result: Python engine, burst workload

Adaptive made 13% more wakes and used 4% more CPU per record than immediate. Every
burst run on the Python engine, in every arm, was flagged late: in each arm the median
share of arrivals offered more than 1 ms after their scheduled time was 43% to 48%. The registered
arrival process (records 50 µs apart) was therefore not achieved there. The Python
producer, which shares the interpreter lock with the Python writer, cannot offer a
record every 50 µs; the bursts arrive stretched. While they do, immediate already
coalesces: its writer, kept busy, finds many records per wake (0.032 wakes per
record). Adaptive adds its linger wakes on top. The same workload on the native engine
met its schedule in every run (no late arrivals), and H1 held there, though with the
smallest CPU saving of the three native cells (ratio 0.715).

Two readings are consistent with this. Either adaptive has no advantage when the
producer, not the writer, is the bottleneck, or the Python engine's result reflects a
harness that cannot generate the workload. The study cannot separate them, and per
the registration flagged runs were kept, so H1 is reported as failed, not excluded.

### 8.3 Other observations (not hypotheses)

- **Low rate.** Adaptive matches immediate (native 1.96 wakes per record for both,
  including the timed flush wake; Python 0.995 for both). Fixed batches cost more at
  20 Hz: up to 2.94 wakes per record and 10.9 ms maximum queue wait, because every
  record waits out the budget alone.
- **Latency cost of batching.** Adaptive's median maximum queue wait was 4.2 to 4.4 ms
  for the periodic workloads (sensor, robotics), close to its target of half the
  10 ms budget, against 10.5 to 10.9 ms for batch:64:10000. For bursty arrivals
  (burst, mixed, synthetic-market) it reached about 10.5 ms, inside the budget.
- **Overload.** All 64 runs ended as the M12 capture policy specifies: the first
  rejection ends the capture with `queue_limit`, exactly one offer rejected, nothing
  pending, identities intact (offered = admitted + rejected; admitted = written +
  failed + discarded + pending). How much was written before the limit was reached
  varied from 0 to 2,044 records with scheduling, in every arm. Wake policy made no
  measurable difference to the overload outcome. The Python engine reported no
  queue-wait percentile for overload runs (not enough observations), shown as
  unavailable, not zero.
- **Synthetic market.** One Python arm (batch:64:10000) was flagged late in all 8
  runs (1.5% of arrivals late); the others were not. The workload is a synthetic
  log-normal arrival process, labelled as such; it says nothing about trading.

### 8.4 Limitations

- One host, WSL2, not CPU-pinned or isolated; CPU per record includes Python
  interpreter work in both engines' producers. A dedicated-host repetition is in the
  deferred-qualification handoff.
- Queue-wait percentiles are bucket upper bounds (powers of two minus one), so H3's
  Python result sits exactly on its bucket edge and would read differently with
  finer buckets.
- The Python burst workload was not generated as registered (8.2).
- Software fixture records only; no serial device, no network transport, no disk
  slower than the host's virtual disk.
- One seed and eight rounds per cell; the intervals describe round-to-round variation
  on this host, not variation across hosts.

## 9. Burst workload repeated in stage A0

The burst workload was run again at de2de73 on an idle machine, with the same design: both engines,
four arms, eight rounds, seed 8515. The rule was set before the run: V85-D13 closes only if no
Python run is flagged late. Section 8 stays as the result of the registered study.

Share of arrivals offered more than 1 ms late, median of 8 runs (range):

| Arm | Python, M15 study | Python, repeated | Native, repeated |
|---|---|---|---|
| immediate | 46 % (37 to 52) | 0.6 % (0.1 to 2.9) | 0 % (at most 0.1) |
| batch:16:2000 | 45 % (40 to 49) | 0.6 % (0.2 to 1.5) | 0 % (at most 0.2) |
| batch:64:10000 (Python default) | 43 % (38 to 46) | 13.9 % (11.7 to 15.6) | 0 % (at most 0.1) |
| adaptive:64:10000 | 48 % (40 to 51) | 9.7 % (8.9 to 10.3) | 0 % (at most 0.1) |

- **V85-D13 stays open.** The Python producer follows the schedule much more closely, because
  admission is cheaper since 0c4dcbf, but not in every run.
- **The arms are now different.** The two arms with a 10 ms budget are later than the other two.
  Their writer takes long runs of records while the burst is still arriving, and it holds the
  interpreter lock for part of that time.
- **H1 for this cell still fails on Python.** Adaptive against immediate: wakes per record 0.636
  (95 % interval 0.58 to 0.66), CPU per record 0.925 (0.91 to 0.93). In the study both were above 1.
  On the native engine H1 holds again: 0.309 and 0.717.
- **Consequence.** A 50 µs arrival process needs a native producer. That becomes possible with the
  runtime proposed for stage A1.
