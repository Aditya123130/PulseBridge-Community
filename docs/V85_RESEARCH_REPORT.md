# V8.5 research report (M15): writer wake policies under realistic arrivals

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

Pending. Added after the study run, with the source commit and the raw-evidence manifest.
