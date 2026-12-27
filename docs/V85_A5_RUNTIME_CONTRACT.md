# V8.5 A5: contract for timing, overload, accounting, epochs and snapshots

This document defines what stage A5 of the V8.5 plan (M11 and M12) added and what each number means. The public
capture ABI (version 2), the runtime ABI (version 1), Protocol 3, the capture file format, the default policy
(`batch:16`) and the loss guarantees are unchanged. All additions are new functions, new structures and new
JSON keys. The Python snapshot is internal: stage A6 decides its public form.

Related: [overload policy](V85_OVERLOAD_AND_RESOURCE_POLICY.md), [closure report](V85_A5_CLOSURE_REPORT.md).

## 1. Timing

### Decision

Always-on histograms with fixed memory, one for each stage, plus counters read under the lock that already protects
them. No trace buffer, no exporter, no new thread and no new dependency.

| Alternative | Why not |
|---|---|
| Per-record trace | Needs a bound, a loss counter and I/O for data that the capture file already holds (`logical_ns`) |
| CPU cycle counter (`rdtsc`) | Not portable to ARM64, and it needs its own calibration |
| Timing every Python sample | It cost the acquisition thread about 5 µs per sample. Python times one sample in 17; the native runtime and both capture engines time every record |
| New per-record fields in the file | Changes the capture format |

### Clock

Every time is `CLOCK_MONOTONIC` of the host, in nanoseconds: `std::chrono::steady_clock` in C++,
`time.monotonic_ns` or `time.perf_counter_ns` in Python (on Linux the same clock). A duration is only ever the
difference of two readings of the same clock on the same host. The wall clock (`wall_ns` in the capture file) and the
device clock (`esp_us`) are stored and never subtracted from a host time.

If a stage would end before it began, `clock_anomalies` counts it and no duration is recorded. A value that is not
known is absent (`null` in JSON, a cleared flag in C), never zero.

### The times

| Time | Meaning | Where | Not available when |
|---|---|---|---|
| T0 | The host's read that completed the reply returned. **Not** the time at which the device sent it | `received_ns` | The reply never completed |
| T1 | The frame passed the length, CRC, identity and sequence checks | `validated_ns` (`analysis_start_ns`) | The frame was rejected |
| T2 | The analysis of the sample ended | `classified_ns` | The frame was rejected |
| T3 | The capture admitted the record | `logical_ns` in the file, counted from the capture's origin | No capture, or the capture refused it |
| T4 | The record's line is complete in the writer's buffer. The later `flush` means: handed to the operating system | Stage histograms `write` and `flush` | The write failed |
| T5 | The final `fsync` returned | `durable_ns`, one time for the whole file | `fsync` is off, it failed, or the capture has not ended |

* A rejected frame has no T1, T2 or T3. A sample that the capture refused has T2 and no T3.
* In a batch every record keeps its own T3 and T4. All records of one flush share its end, and all records share T5.
* For one record, T5 minus T3 is `durable_ns - logical_ns`. It can be computed from the file and the final snapshot.
* T5 says that `fsync` reported success. It is not a claim about a power loss, which has not been tested.

### Stages and percentiles

| Stage | From, to | Native | Python |
|---|---|---|---|
| `validate` | T0, T1 | `pb_rt_observe` | `StageTimes` |
| `process` | T1, T2 | `pb_rt_observe` | `StageTimes` |
| `accept` | T2, T3 | `pb_rt_observe` | `StageTimes` |
| `queue_wait`, `write`, `flush` | T3 to taken by the writer, to T4, to flushed | `pb_engine_stage_stats` | `stage_timing()` |

The Python sample stages time one sample in 17 (`stage_sampling`; 1 times all, 0 none). The snapshot reports `every`,
`samples` and `sampled`; count, minimum, maximum and `clock_anomalies` then cover the timed samples only, so a rare slow
sample can be missed. 17 has no factor in common with batches of 2^n records. No loss or sample counter is sampled.

A histogram has one bucket for each power of two, so a percentile is an upper bound that can be up to twice the true
value. Its name says so (`p99_upper_ns`). Count, mean, minimum and maximum are exact. A percentile is reported only
with enough samples: 20 for p95, 100 for p99 and 1,000 for p99.9.
`accept` ends when the offer has returned, a little after T3 (`logical_ns`) itself, so it overlaps `queue_wait` and
`write`: stage times must not be added up. One bad clock reading can refuse several durations, and
`clock_anomalies` counts each of them. The cost of the clock is measured with
`tools/timing_calibration.py`, reported beside the results and never subtracted from them.

## 2. Overload

Admission never waits for the disk. The policies are those of V8.4; A5 made each outcome countable.

| Place | Policy | Counted as |
|---|---|---|
| Capture queue, engine still open | Refuse the record and end the capture with an error. What is already written stays; records that still wait are given up | `rejected`, `primary_error`, `discarded` |
| Capture that has ended | Refuse | `refused_closed` |
| Offer for another generation | Refuse | `refused_generation` |
| Samples waiting for the application | Drop the newest | `dropped` |
| Sample published after the buffer closed | Refuse | `refused` |
| Replay | The producer waits, bounded by its timeout, and a stop ends the wait | None is lost |
| Diagnostics | Nothing is queued: a reader copies the current values | None |

Every admission error acts this way: a full queue, a record or file that is too large, the duration limit and an
invalid record. This is the behaviour of V8.4, and A5 did not change it.

There is no policy that drops the oldest record of a capture, no automatic change of policy and no change of engine
during a session.

Limits: capture queue in records and bytes, record size, file size, application queue in records, 64 buckets for each
histogram and 8 ended epochs. The high-water marks, the age of the oldest pending record, the number of pressure
episodes and the time under pressure are reported. Pressure begins at half of a queue limit and ends at a quarter of
both, so a queue that stays near half does not count an episode for each record.

## 3. Accounting

One capture (`pb_engine_progress`, `progress()`); every snapshot is taken under the engine's lock, so these hold in
every snapshot and not only at the end:

```
offered  = admitted + rejected
admitted = written + failed + discarded + pending
durable <= flushed <= written
```

The lifecycle record that opens a capture is counted; the header and the footer of the file are not. `pending` is 0 after the end.
`refused_closed` and `refused_generation` are outside `offered`: the capture was over, or was another one.

| Count | Exact meaning |
|---|---|
| `written` | The line is complete in the writer's buffer. A crash of the process can lose it |
| `flushed` | The operating system has it. A crash of the process cannot lose it |
| `durable` | A successful `fsync` covers it |
| `failed` | Admitted, but writing it failed. How much of its line reached the file is unknown; the reader checks each line |
| `discarded` | Admitted, then given up: by a cancel, or because the capture had ended with an error (admission or writing) |

A **normal stop** of a capture without an error writes every admitted record. A **cancel** may give up records that still wait; each of them is
counted in `discarded`. A sync that has begun does not protect records that were still waiting when the cancel arrived.

The link: `sequence_gaps` counts numbers that the device used and the host never accepted. It is inferred, and is never
added to losses that the host saw itself (CRC errors, malformed frames, timeouts, `dropped`). A device restart is
counted in `boot_changes`; it gives no gap, because the device counts from the start again. The sequence number wraps
at 2^32 without a gap.

## 4. Connection epochs

An epoch begins with a completed handshake and ends with `timeout`, `failure`, `idle_renewal`, `replaced` or
`stopped`.

```
(no epoch) --handshake done--> open --timeout, failure, renewal, stop--> (no epoch)
     ^                                                                       |
     +-----------------------------------------------------------------------+
```

* Each epoch has a new nonce, so a late reply to an earlier epoch is never accepted. Bytes of an unfinished frame are
  discarded at the reset.
* Session counters are cumulative and are the only ones that count. An epoch is the difference of two readings of
  them. What happened between epochs, such as failed handshakes, is reported as `outside`:
  `cumulative = sum of all epochs + outside`.
* The last 8 ended epochs are kept with their counters; the sums include all of them.
* A stop during a handshake begins no epoch.
* The capture belongs to the session's generation and not to the epoch: a reconnect continues it, a new session cannot.
* The native runtime ends a session when the link is lost. Its epochs therefore change only at an idle renewal.

## 5. Snapshots

| Reader | Content | Consistency |
|---|---|---|
| `pb_engine_progress`, `progress()` | One capture | Coherent |
| `pb_rt_observe` | Runtime: epoch, stages, queue; the capture's progress, wake counters and stages | Runtime values are coherent; the capture values are read directly after them |
| `Client._runtime_snapshot()` | Session, queue, epochs, stages, capture | Each part is coherent; the parts are read one after the other |
| `pulsebridge-runtime` summary, key `observation` | As `pb_rt_observe`, after the end | Final |

`Client._runtime_snapshot()` has a version, the session, the generation, the epoch and `snapshot_ns`, so an old one
can be recognised. `pb_rt_observe` has a version, the epoch, its nonce and `snapshot_ns`. A capture's progress alone
has `snapshot_ns` and no identity: the caller knows which capture it asked.

The age of the oldest queued sample counts from T0 in the native runtime and from the entry into the queue in Python.
The native runtime publishes an epoch when its first exchange finishes. `pb_runtime.h` includes `pb_capture.h` for the
shared structures, so both headers belong together. A reader holds a lock only for work of fixed size, a copy in the native engines and a small
dictionary in Python, and never while it waits for a disk or a link. It can delay the acquisition or writer thread by that time, so reading very
often raises tail latencies. A reader that is slow afterwards, or that never reads, delays nothing, and nothing is stored for it.

## 6. Rollback

`stage_timing=False` turns the capture's stage histograms off, and `StageTimes(0)` the sample stages. The counters
stay on: without them, losses could not be reported.
