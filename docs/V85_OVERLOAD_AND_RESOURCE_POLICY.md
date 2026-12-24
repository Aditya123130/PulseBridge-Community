# V8.5 overload, ownership and resource budget

Status: V8.5 development (M12). This document states, for each place where
PulseBridge holds data between two threads, what happens when it is full, who
owns a record at each moment, and how much memory it may use. It covers the
master-plan deliverables "queue and ownership contract" and "resource budget".
Detailed field definitions stay in [SDK.md](SDK.md), [CAPTURE.md](CAPTURE.md) and
[REPLAY.md](REPLAY.md); this page does not repeat them.

## The rule

No event is lost without a counter. Every bounded queue is one of:

| Policy | Meaning | Where |
|---|---|---|
| Drop newest, count | The producer never waits. A sample that does not fit is counted in `dropped` and acquisition goes on; samples already queued keep their order | SDK sample handoff (`Client`, `SampleBuffer`) |
| Reject and end | The producer never waits. A record that does not fit is counted in `rejected`, the capture ends with a primary error, and what was written stays a verifiable prefix whose footer says incomplete. Acquisition goes on | Capture, both engines |
| Block | The producer waits for room. Nothing is dropped | Replay output queue |

No queue silently overwrites, and none grows without a bound.

Why these choices:
- **The handoff drops.** The device exchange must never wait on a slow application. A count of dropped samples is better than a stalled link and lost device frames.
- **The capture rejects and ends.** A capture is evidence. A capture with a gap in it would be a misleading record, so the first record it cannot take ends it visibly. A capture that dropped and carried on would need a gap record that the V8.4 format does not have. Adding one is a format change, which this version does not make.
- **Replay blocks.** Replay reads a file at its own pace, so waiting costs nothing and keeps the output exact.

There is no configurable per-session policy switch. A switch would let a capture
silently become lossy, so it is not added.

## Per workload

The policies are fixed; a workload chooses capacities. These are starting points
for the generic workloads in the research plan, not measured guarantees:

| Workload | Concern | Handoff `sample_capacity` | Capture |
|---|---|---|---|
| Sensor, low rate | Every sample matters; rates are low | Default 256 | `wake_policy='immediate'` or `'colocated'`: records are taken at once, and at low rates batches of 16 save no CPU |
| Robotics control loop | Bounded latency per sample | Small (16–64), so a slow consumer is visible as drops rather than as delay | Defaults |
| Burst | Short peaks above the writer's rate | Peak burst length | `max_pending_records` ≥ peak burst; batch or adaptive to cut writer wakeups |
| Mixed | Steady load with bursts | Peak burst length | Adaptive, 64-record cap |
| Overload (test) | Show the rule holds | Any | Any: the capture ends with `queue_limit` or `byte_limit`, and the counts balance |

A workload that must never end its capture under a burst needs the burst to fit
in `max_pending_records` and `max_pending_bytes`. If it cannot fit, no queue
policy saves it: either the burst is lost (handoff) or the capture ends.

## Accounting

At any coherent status, for the SDK handoff:

```text
accepted = delivered + queued + dropped + discarded
```

For a capture (`CaptureStatus`):

```text
offered  = admitted + rejected
admitted = written + failed + discarded + pending
```

For replay, see [REPLAY.md](REPLAY.md): `eligible = not_executed + admitted`, and
`admitted = delivered + discarded + pending`.

`dropped` counts samples the handoff refused. `discarded` counts samples that
were accepted and then thrown away by close or cancel. `rejected` counts records
a capture refused. They are never folded together.

## Ownership

| Step | Owner |
|---|---|
| Frame bytes on the link | Transport thread |
| Decoded row, before publication | Transport thread |
| `publish`: row added to session state and offered to the capture | Transport thread, holding the handoff lock and then the capture lock (that order only; the capture never takes the handoff lock) |
| Admitted capture record | The capture. The body is a detached copy or an immutable snapshot, so a later change by the caller cannot alter it |
| Queued handoff sample | The handoff, until `read_sample` returns it to the application |
| Record being written | The capture writer thread. The native engine swaps a whole batch out under the lock and writes it without the lock |
| Written record | The file |

A record is in exactly one of these places at a time. No record is shared
between the handoff and the capture: the capture takes its own copy at
admission, so the capture is never a competing consumer of application samples
(`test_capture_sdk`).

## Resource budget

All limits are checked before resources are allocated.

| Component | Bound | Default | Range |
|---|---|---|---|
| SDK handoff | `sample_capacity` rows | 256 | 1–65,536 |
| Capture queue, records | `max_pending_records` | 1,024 | 1–65,536 |
| Capture queue, bytes | `max_pending_bytes` (encoded record bytes) | 8 MiB | 1 B–256 MiB |
| Capture record | `max_record_bytes` | 64 KiB | 256 B–64 KiB |
| Capture file | `max_file_bytes` (32 KiB header and footer reserve inside it) | 256 MiB | 1 B–1 TiB |
| Capture duration | `max_duration_s` | 3,600 s | up to 86,400 s |
| Replay queue | 1,024 records, 8 MiB source-line bytes | | see REPLAY.md |

The native capture engine allocates the following at start. Its writer then
allocates nothing more, apart from string growth up to the byte bound:
- two batch index arrays of `max_pending_records` entries each, holding 4 bytes of size and 8 bytes of admission time per entry. That is 24 bytes per configured record, or 24 KiB at the default;
- 32 KiB of flush-stage times (4,096 entries);
- a line buffer of `max_record_bytes` plus a small envelope, and an 8 KiB output buffer;
- the two batch byte buffers. Together they hold at most `max_pending_bytes` of queued records, and each keeps its high-water capacity until the capture is destroyed.

The Python engine holds the same records as `(body, size)` tuples in a deque.
Byte counts there are encoded sizes, not Python heap usage. Python object
overhead is extra and is not bounded by `max_pending_bytes`.

Measured high-water marks are reported per capture: `high_water_records` and
`high_water_bytes`. Since A5, `progress()` also reports the age of the oldest waiting
record and the time spent under pressure, which begins at half of a limit and
ends at a quarter of it: see the [runtime contract](V85_A5_RUNTIME_CONTRACT.md). It changes no
policy on this page.

## Failures

| Condition | Result | Tests |
|---|---|---|
| Queue full (records or bytes) | Reject and end: `queue_limit` / `byte_limit` | `test_stalled_writer_hits_queue_limit_without_blocking_acquisition` (all wake policies, both engines); `test_overload_policy` |
| Disk full (ENOSPC) | Capture ends with the OS error; the prefix verifies | `test_full_device` (all policies); fault program |
| Slow or stalled disk | Queue fills, then reject and end; acquisition is not blocked | Stalled-writer and slow-reader tests |
| Short or interrupted write | Retried to completion; not treated as failure | Fault program; planted controls |
| fsync failure | Reported; the capture is not marked synced | `test_sync_failure_on_pipe`; fault program |
| Allocation failure | Ends the capture, not acquisition | `test_allocation_failure_ends_the_capture_not_acquisition` |
| Cancellation | Queued records counted as `discarded` | `test_cancel_accounts_for_every_record` |
| Malformed record | Rejected with `invalid_record`; the capture ends | `test_invalid_records_fail_capture_visibly` |
| Transport loss | Acquisition reconnects; the capture belongs to its generation and ends with it | `test_restart_does_not_retarget_old_capture` |
| Interpreter exit with a running capture | Writer finishes or is stopped; the file verifies | `InterpreterExitTests` (all policies) |

Since V8.5, each capture contract test runs under all three wake policies
(`Python/NativeBatchEngineTests`, `Python/NativeAdaptiveEngineTests`).

## Not covered

- Power loss is not tested. It needs physical hardware: see [V85_ARCHITECTURE.md](V85_ARCHITECTURE.md) and the deferred items in the implementation register.
- RSS of the Python engine is not bounded by these limits. Benchmarks measure it externally.
