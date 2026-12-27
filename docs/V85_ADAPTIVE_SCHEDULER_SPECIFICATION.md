# V8.5 capture writer wake policy: specification and queue contract

> **Later change (owner decision of 2026-12-24):** both capture engines now default to batches of 16
> records (native 2 ms, Python 10 ms); from stage A0 until then the Python engine used 64. This document
> describes the state before both changes. See the [A4 closure report](V85_A4_CLOSURE_REPORT.md).

Status: implemented in both capture engines, opt-in. The default stays `immediate`, the V8.4
behaviour. Changing the default needs owner approval (master plan M08 gate). `adaptive` is
experimental. Measurements: [V85_CAPTURE_BOTTLENECK_ANALYSIS.md](V85_CAPTURE_BOTTLENECK_ANALYSIS.md).

## What it changes, and what it does not

The policy decides only when a waiting writer thread is woken to take queued records.

It does not change any of these:

- **Admission.** The same record and byte limits and the same rejection codes apply. A full queue
  still ends the capture with `queue_limit`, and nothing is dropped silently.
- **Ordering, sequence numbers, hash chain and file bytes.** The tests compare the files written
  under each policy.
- **Accounting.** `offered = admitted + rejected` and
  `admitted = written + failed + discarded + pending` still hold.
- **Flush rule, `fsync`, footer and terminal decision.** This includes D09/D10/D11 and stop/cancel
  semantics.
- **Engine selection.** The policy is part of `CaptureConfig`, fixed before start, and identical for
  both engines. A pre-start fallback keeps it.

What it does change is the time from admission to the writer taking a record: at most the budget
plus scheduling delay. It therefore also changes the time from admission to a flush. Under
`immediate`, when the writer keeps up, that time is at most the flush interval. Under `batch` and
`adaptive` it is at most the budget plus the flush interval. The budget may not exceed the flush
interval, so this is at most twice the interval. Neither bound is a real-time guarantee: a
general-purpose OS does not bound scheduling delay.

## Configuration

| `CaptureConfig` field | Default | Range | Meaning |
|---|---|---|---|
| `wake_policy` | `immediate` | `immediate`, `batch`, `adaptive` | See below |
| `wake_batch_records` | 16 | 1–65,536 | `batch`: records that wake the writer; `adaptive`: upper bound of the batch size |
| `wake_budget_s` | 0.002 | > 0, ≤ 60, and ≤ `flush_interval_s` unless the policy is `immediate` | Longest intended wait of a queued record before the writer takes it |

Native ABI: ABI 2 is unchanged. Two functions were added:

- `pb_engine_set_wake(engine, const pb_wake_config*, size)`;
- `pb_engine_wake_stats(engine, pb_wake_stats*, size)`.

Both take the size of the struct the caller was compiled with. They return `EINVAL` for an invalid
policy, an invalid size or a budget above the flush interval. A V8.4 host never calls them and
gets `immediate`. The wheel contract checks the exported symbols against `pb_capture.h`.

## Rules

State, under the queue mutex:

- `waiting`: the writer is blocked on the condition variable.
- `armed`: the writer's wait has a deadline covering every queued record.
- `target`: the current batch size.
- `linger_until`.

**Producer, after admitting a record.** It notifies only if the writer is waiting and at least one
of these holds:

- the policy is `immediate`;
- the writer is not armed (it has no deadline for this record);
- `queued ≥ target`;
- pressure: pending records ≥ half the record limit, or pending bytes ≥ half the byte limit.

After notifying, it clears `waiting`, so later admissions don't repeat a notify the writer has
already received.

**Writer, with records queued.** It takes the whole queue when any of these holds:

- the capture is closed (stop or cancel);
- the policy is `immediate`;
- `queued ≥ target`;
- pressure;
- `now ≥ oldest admission + budget`;
- the duration limit is reached.

Otherwise, if a flush is due, it flushes. Otherwise it waits, armed, until the earliest of the oldest
record's budget deadline, the flush deadline and the duration limit.

**Writer, with nothing queued.** If it has just taken two or more records, it waits armed until
`linger_until` (take time + budget). A record arriving in that window is due no earlier than
`linger_until`, so it needs no notify. Otherwise the writer waits unarmed until the flush deadline
or the duration limit, and the next record notifies it.

**Adaptive batch size.**

Revised in the V8.5 A4 corrective stage (A4-F1: the A3 rules changed the size 272 times in
9,000 admissions at 3,000 records/s). See the
[A4 adaptive policy specification](V85_A4_ADAPTIVE_POLICY_SPECIFICATION.md) for the criteria and
evidence.

- The EWMA of the admission gap has weight 1/64, with the gap capped at 1 s.
- `q = budget / 2 / ewma` is the records expected in half the budget, computed in quarters.
- Idle gap: a gap of at least the budget and at least 16 times the EWMA drops the size to 1 at
  once, so a record never waits for a batch that cannot fill within its budget. The first such gap
  in a row does not enter the EWMA and the size before it is remembered. A second in a row is a
  low rate: it enters the EWMA and nothing is remembered.
- Dwell: every other change waits 32 admissions after the previous one.
- Restore: after the dwell, a remembered size is restored if `q` is still inside its hold band.
- Hysteresis: the size grows when `q >= 1.5 x size + 0.5` and shrinks when
  `q <= size / 1.5 - 0.5`, and each change at most doubles or halves it (clamped to 1..max_batch).
- Each change is counted (`target_changes`).
- The arithmetic is integer and identical in both engines (`AdaptiveTarget` in
  `native/capture_engine.cpp`, `_AdaptiveTarget` in `pi/capture.py`). A shared admission trace
  checks the two give the same result.

**Cancel, failure, stop.** These set `closed`. Any waiting writer is woken with `notify_all`, and
the take rule above includes `closed`, so a partial batch is never held after a stop. A cancel
discards queued records exactly as before.

**Changing the policy while running.** `pb_engine_set_wake` takes the mutex, resets the adaptive
state and wakes a waiting writer, which re-evaluates its deadline. A policy applies only to
records admitted after it: records already queued (at least the lifecycle `active` record, which
`pb_engine_start` queues before the binding can set a policy) are taken at once (V85-D06). The
Python engine fixes the policy at construction, so its lifecycle record is under it from the start.

## Why each record is taken within its budget

These hold when the mutex is released, so a record admitted at time `t` is taken by `t + budget`,
plus scheduling delay:

- If the writer is waiting and armed, its deadline is at most the oldest queued record's admission
  plus the budget. A record admitted while it lingers has admission ≥ take time, so `linger_until`
  ≤ its admission + budget.
- If the writer is waiting and not armed, the next admission notifies it, so a record can't arrive
  unseen.
- If the writer is not waiting, it is running and re-reads the queue under the mutex before its
  next wait. Lost wakeups are impossible because the producer's check and the writer's decision to
  wait are both made under the mutex.

The 30-round concurrent check in `tests/native/capture_engine_check.cpp` exercises this under TSan
and ASan+UBSan, with three producers and policy changes. So do the real-clock tests in
`tests/test_capture_wake_policy.py`: bursts and pauses next to the budget, written without a stop.
The negative controls in `tools/capture_engine_checks.py` plant four defects, and the named tests
must notice each one:

- the missing unarmed wake;
- ignored pressure;
- a stop that waits for a batch;
- an adaptive size that never collapses.

## Overload

A policy never extends the queue. Pressure at half the record or byte limit wakes the writer
whatever the batch size. A full queue is still a terminal failure, so no record is lost without
being counted.

Measured hazard (Python engine only): `immediate` handed the GIL to the writer on every record,
which throttled an unpaced in-process producer. `batch` removes that implicit throttle. A producer
that offers faster than the Python writer can encode can then reach the queue limit earlier.
Device-paced acquisition is not affected. The tests that offer without pacing use the largest queue
for that reason.

## Counters

`wake_counters()` on both engine handles returns the same counters as `pb_wake_stats`:

| Counter | Meaning |
|---|---|
| `notifies` | Notify calls made by producers |
| `wakes_notified` | Writer wait returns caused by a notify. A merged or missed notify is not a wake |
| `wakes_timed` | Writer wait returns at a deadline; may include spurious returns |
| `batches` | Takes of the queue. In the Python engine, a run of records taken until the queue is empty |
| `batched_records`, `max_batch_taken` | Records taken, and the largest batch |
| `target_batch`, `target_changes`, `ewma_gap_ns` | Adaptive state (`batch` reports its fixed size) |
| `max_queue_wait_ns` | Longest wait from the oldest record's admission to its take |
| `held_waits` | Waits taken with records queued |

Kernel-level wakeups and context switches are measured separately (`/proc` thread statistics in
the benchmark evidence). They are not inferred from these counters.
