# V8.5 capture bottleneck analysis and architecture decision (M08/M09)

> **Later change (stage A0, commit 0c4dcbf):** the owner chose option B. The Python engine now defaults to
> `batch` (64 records, 10 ms); the native engine keeps `immediate`. This document describes the
> state before that. See the [O2 findings](V85_A0_O2_D18_FINDINGS.md).

Status: **provisional**. These are local measurements on one WSL2 laptop (16 logical CPUs).
They are not formal results: dedicated-host measurement is deferred, see the
[traceability matrix](V85_MASTER_PLAN_TRACEABILITY_MATRIX.md). All raw files are listed in the
[raw evidence manifest](V85_BENCHMARK_RAW_EVIDENCE_MANIFEST.md). The policies are specified in
[V85_ADAPTIVE_SCHEDULER_SPECIFICATION.md](V85_ADAPTIVE_SCHEDULER_SPECIFICATION.md).

## 1. Two benchmarks, two different questions

The early V8.5 snapshot reported that capture costs about 64 % of throughput. That figure does
not measure the same thing as the V8.4 capture-loss metric.

| | `tools/capture_benchmark.py` (V8.4 metric) | `tools/hostpath_bench.py` |
|---|---|---|
| Transport | Real client over the simulator, unpaced | In-memory loopback with zero transport cost |
| Baseline arm | Capture off, same session, same seed | Capture off, same block |
| Order | Williams-balanced arms; paired rounds; `none-again` null control | Rotated, alternating order |
| Statistic | One-sided 95 % upper bound of the paired median loss (seed 840204, 20,000 resamples) | Medians of blocks |
| Screens | Loss ≤ 15 % (mandatory); CPU and complete-CPU overhead ≤ 30 % | None |
| What it answers | Throughput lost to capture in a real session | Capture cost when nothing else costs anything |

On the loopback path the rest of the pipeline is nearly free: about 77 µs of CPU per event
with capture off, against about 750 µs in the client benchmark. A fixed capture cost is
therefore a much larger fraction there. The 64 % figure is a valid upper-bound stress number.
It is not the V8.4 metric, and only the V8.4 metric is compared with the acceptance screens.

## 2. Reproduction at the starting point (0cdd01f, before M08)

Client benchmark: 12 rounds, 1,500 samples per arm, seed 85, Williams order.

| Engine | Loss, median (95 % CI) | Upper bound | Extra CPU | Screens |
|---|---|---|---|---|
| native | 10.08 % (8.65–12.79) | 12.15 % | 15.0 % | Pass |
| python | 32.21 % (31.17–33.00) | 32.83 % | 56.3 % | Fail (loss, CPU) |

The `none-again` null control measured a median of −0.73 % (CI −1.89 to 1.09), so the benchmark
has no built-in bias at this resolution.

## 3. Where the time goes

**Per-thread split** (loopback, b2e873e, `immediate`, native data plane; `m08/thread_split-b2e873e.txt`):

| Capture | Events/s | Producer CPU/event | Writer CPU/event | Writer voluntary switches |
|---|---|---|---|---|
| off | 13,283 | 69.1 µs | — | — |
| python | 5,892 | 128.7 µs | 36.0 µs | 1,629 per 22,001 records |
| native | 4,738 | 202.3 µs | 22.5 µs | 20,198 per 22,001 records |

**Producer pieces** (`m08/offer_timing-*.txt`), in µs per event:

| Capture, policy | Publish | Snapshot | Offer (Python side) | Native call |
|---|---|---|---|---|
| off | 19.4 | — | — | — |
| python, immediate | 95.8 | 14.1 | 32.3 | — |
| native, immediate | 128.8 | 15.9 | 67.7 | **53.3** |
| native, batch:64:10000 | 58.0 | 12.0 | 15.0 | **5.7** |

The two engines have different bottlenecks.

- **Native engine: the per-record writer wake.** The C++ writer is faster than the producer.
  Under `immediate` it empties the queue and sleeps after every record, so each offer pays a
  futex wake and then contends for the mutex with a writer that has just woken. This is about
  one voluntary context switch per record. The native call costs 53 µs, although encoding a
  record costs a few microseconds. Holding records for a short budget (candidates B, C, D and H
  together) takes the call to 5.7 µs.
- **Python engine: producer work under the GIL.** The Python writer is slower and drains
  continuously, so it wakes about 0.01 times per record even under `immediate`. Its cost is the
  producer-side snapshot and offer (about 46 µs), plus writer bytecode that competes for the
  GIL. Wake policy cannot remove that.

## 4. Candidates

| | Candidate | Result | Decision |
|---|---|---|---|
| A | Per-event wake (V8.4) | Baseline: about 1 wake per record (native) | Kept as the default |
| B | Fixed batch 4/16/64 | 16: 0.53 wakes per record; 64: 0.13 (client) | Implemented as `batch` |
| C | Timeout | Necessary with B: a held record is taken at its budget | Part of `batch`/`adaptive` |
| D | Notify only on empty→non-empty | Generalised: notify a waiting writer only when it is not armed for the record, once per wait | Implemented for all policies |
| E | Bulk enqueue / bulk boundary | Would remove at most the snapshot and marshalling (about 20 µs of about 58 µs, loopback) | Rejected in M10 after measurement, see §7 |
| F | Writer-side batch drain | Already present: the native writer swaps whole batches; the Python writer drains continuously | No change |
| G | Reusable buffers / coalesced writes | Already present: native has reusable batches, a spill buffer, about 5 writes per flush (1,719 writes over 344 flushes for 22,001 records); zero writer allocations in steady state (fault program) | No change |
| H | Adaptive | EWMA-sized batch within a budget; collapses at once when the rate drops | Implemented as `adaptive` (experimental) |
| I | Fused data-plane→capture handoff | Same ceiling as E, plus coupling of the data plane to the capture ABI | Rejected for V8.5; not justified by the profile |

Queue structure: the mutex-bounded queue is kept. No SPSC ring or lock-free structure was added.
The profile shows that wakeups, not lock hold time, dominated, so neither is justified.

## 5. Results (b2e873e)

### 5.1 Historical metric, per policy

Each row is one complete paired session: 12 rounds, 1,500 samples, seed 85. Loss and CPU are
paired against capture off within that session. Raw data is in `m08/client/r4-*`.

| Policy | Native loss, median (upper 95 %) | Native extra CPU | Python loss, median (upper 95 %) | Python extra CPU | Native wakes per record | Native max queue wait |
|---|---|---|---|---|---|---|
| immediate (default) | 9.20 % (11.83) | 10.99 % | 32.72 % (34.95) | 56.47 % | 1.00 | 0.35 ms |
| batch:16:2000 | 6.49 % (7.60) | 9.22 % | 20.02 % (22.24) | 32.68 % | 0.53 | 2.20 ms |
| batch:64:10000 | 4.92 % (7.78) | 6.60 % | 15.28 % (17.57) | 20.34 % | 0.13 | 10.22 ms |
| adaptive:64:10000 | 6.30 % (8.23) | 8.61 % | 17.70 % (18.36) | 22.41 % | 0.19 | 4.93 ms |

- **Accounting.** Every arm wrote every offered record, with 0 lost. The `none-again` null
  control stayed within ±1.4 % (median) in all four sessions.
- **Screens.**
  - Native passes all three screens under every policy.
  - Native meets the preferred ≤ 10 % by its upper bound under every non-immediate policy.
  - The ≤ 5 % stretch is met only by the median of `batch:64:10000`, not by its upper bound.
  - Python fails the mandatory ≤ 15 % loss screen under every policy.
  - Python passes the CPU screens under `batch:64:10000` and `adaptive:64:10000`.
- **Caveat.** Policies were measured in separate sessions, about 4 minutes each. Within-session
  pairing controls drift for loss and CPU; comparisons between policies carry
  session-to-session variation. The capture-off arm varied by 3 % across sessions (698–719 µs
  per sample).

### 5.2 Loopback stress, per policy

Native data plane, 6 blocks of 20,000 events, seed 85. Raw data is in `m08/hostpath/`.

| Policy | Capture | Events/s (below off) | CPU per event | Host p50 | Host p99 | Wakes per record |
|---|---|---|---|---|---|---|
| immediate | native | 4,710 (63.7 %) | 236.3 µs | 140.5 µs | 662.5 µs | 1.000 |
| batch:64:10000 | native | 8,697 (33.9 %) | 122.4 µs | 63.1 µs | 347.4 µs | 0.016 |
| adaptive:64:10000 | native | 8,494 (35.2 %) | 125.2 µs | 65.0 µs | 447.1 µs | 0.026 |
| immediate | python | 5,787 (55.3 %) | 176.9 µs | 81.0 µs | 1,766 µs | 0.012 |
| batch:64:10000 | python | 5,788 (56.0 %) | 176.2 µs | 81.3 µs | 1,099 µs | 0.010 |

With capture off: about 13,100 events/s, 77 µs CPU per event, p50 37 µs, p99 175 µs. Every
capture completed, with written = admitted (132,006 records per row).

### 5.3 Latency with capture on

Host latency measures the producer: request to analysed row. It does not include capture.

- Under batching, native host p50 falls from 140 to 63 µs and p99 from 663 to 347 µs, because
  the producer no longer pays the wake.
- Records instead wait in the capture queue up to the budget. The measured maximum queue wait
  is about the budget (10.1 ms at 10 ms; 2.2 ms at 2 ms).
- The bound from admission to file flush is budget + flush interval: at most 60 ms with the
  default 50 ms interval. Under `immediate` it is the flush interval.
- `fsync` is unchanged and off by default, as in V8.4.

## 6. Architecture decision

1. **Keep the bounded, mutex-protected queue and the V8.4 file format.** Replay, ordering,
   accounting, sync, footer and terminal behaviour are unchanged. They are verified by the full
   suite, the cross-engine differential, the C++ fault program and 66 planted controls.
2. **Add `batch` and `adaptive` as opt-in writer wake policies in both engines.** The
   producer-side notify reduction (candidate D, generalised) applies to every policy. It changes
   nothing for `immediate`, which notifies whenever the writer waits.
3. **The default stays `immediate`.** A non-immediate policy trades up to one budget of extra
   queue wait for lower capture cost. Choosing that default is a separate owner decision.
   - Recommendation for that decision: `adaptive` with a 64-record cap and a 2–10 ms budget for
     the native engine.
   - It is preferred to fixed batching because it collapses to single-record takes at low
     rates, so low-rate sessions do not pay the budget. The evidence is
     `test_adaptive_grows_at_high_rate_and_collapses_when_idle` and the 4.9 ms maximum queue wait
     against 10.2 ms for fixed 64.
   - Until approved, `adaptive` remains experimental.
4. **The Python fallback remains above the 15 % screen.** The best measured result is 15.3 %
   median, upper bound 17.6 %. The remaining cost is producer work under the GIL, which a wake
   policy cannot remove. This is reported as a gap, not tuned further. The native engine is the
   capture engine that meets the screens.
5. **Rejected: lock-free queues and a fused data-plane→capture handoff (I).** Neither is
   justified by the profile.
6. **Rejected in M10: a bulk offer (E).** It was deferred to M10 and then measured, and it is
   not worth adding (§7).

## 7. Remaining capture cost and next steps

- **M09/M10.** With batching, the native producer still spends about 39 µs per event more than
  capture-off on the loopback path. Of that, the snapshot is about 12 µs, ctypes marshalling
  about 9 µs and the call 5.7 µs.
- **M10 boundary decision (measured, CPython 3.14.4, this host).** A bulk offer saves only the
  per-call ctypes transition. A held-GIL call costs 0.15 µs with no arguments and 0.52 µs with
  two. That is under 0.5 % of the 117.5 µs producer CPU per event under `batch`. It also adds a
  new exported function and a second admission path to verify. Rows reach the capture one at a
  time from `publish`, so a bulk call would also need a staging buffer and a flush rule of its
  own. Re-packing the sample with one `struct.pack_into` instead of `Structure.__init__` saves
  about 1 µs per offer (3.25 → 2.27 µs), also under 1 %, and it ties Python to the struct's
  byte layout. Neither is adopted. The snapshot (about 12 µs) is the larger cost. It is built
  only when a capture is attached, and the SDK handoff then queues it in place of its own copy of
  the row, so part of its cost replaces work done anyway. Reducing it means changing the snapshot,
  not the boundary.
  Evidence: `m10/call_floor.txt` and `m10/marshal_bench.txt` in the evidence store.
- **M11.** Capture stage timing (queue wait, writer completion, flush) as bounded observations,
  so these costs are visible in the product, not only in benchmarks.
- **M15.** A pre-registered comparison of `adaptive` and fixed batching on generic workloads:
  sensor, robotics, burst, mixed, low-rate and overload.
