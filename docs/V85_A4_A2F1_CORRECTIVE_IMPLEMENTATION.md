# V8.5 stage A4: A2-F1 corrective implementation (`colocated`)

Status: **implemented, explicitly selectable, not the default.** Root cause: [A2-F1 root cause](V85_A4_A2F1_ROOT_CAUSE.md).
Decision record: [ADR](V85_A4_ADR.md). Measured effect: [matched evidence](V85_A4_MATCHED_BENCHMARK_EVIDENCE.md).

## Semantics kept from `immediate`

`colocated` shares every scheduling rule of `immediate` through one helper, `immediate()`:

- every admission wakes a waiting writer (`must_wake()` is true);
- the writer takes the whole queue at once, never waits for a batch, and keeps no linger deadline;
- admission, ordering, accounting, flushing (64 records or 50 ms), sync, footer, failure reporting and the capture
  format are the shared code paths, unchanged.

The engine check proves this per record: under `colocated`, 3,000 records offered one at a time give 3,000 batches,
none larger than 2 (the lifecycle record may share the first), and no held wait (`colocated_immediate`).

## What it adds

1. **Placement.** Under `colocated` each admission records `sched_getcpu()` (under the mutex). Before each wait the
   writer moves to that CPU with `pthread_setaffinity_np`, only if the CPU is in the writer's own starting CPU set, is not
   already its CPU, and at least 10 ms have passed since its last move. The starting set is read once in `run()`. If it
   cannot be read, the writer is never moved.
2. **Deferred notify.** The producer marks the notify under the mutex (`notify_after_unlock_`) and issues it after
   releasing the mutex, in `offer()`. A writer woken on the producer's own CPU then does not block on the mutex the
   producer still holds. `offer_started()` (the lifecycle record at start) issues any marked notify itself, so no
   admission path can leave one pending.
3. **Restoration.** Under any other policy the writer's next wait restores its starting CPU set. The engine check
   proves the mask is one CPU of the starting set under `colocated` and equals the starting set after switching back.

## Interfaces

| Interface | Change |
|---|---|
| `pb_capture.h` | `PB_WAKE_IMMEDIATE_COLOCATED = 3` added to the wake enum; documented contract. Struct sizes and symbols unchanged |
| `pb_engine_set_wake` | Accepts 0..3; refuses 4 and above with `EINVAL` |
| `pb_runtime.h`, `runtime/config.cpp` | Configuration accepts policy 3 |
| Runtime CLI | `--wake colocated`; and `--wake POLICY:N[:US]` (records per batch 1..65536, budget in µs, at least 1), parse-time validation |
| Python `CaptureConfig` | **Unchanged.** `colocated` is not exposed to Python (owner decision whether to expose it) |
| Default policy | **Unchanged**: native `immediate`, Python `batch:64:10000` |
| Capture format, Protocol 3, `pb_wake_stats` | Unchanged |

## Failure behaviour

- `sched_getcpu` failure (−1): no placement for that admission.
- `pthread_setaffinity_np` failure: the writer stays where it is; capture continues. A failed restore marks placement
  unavailable for the rest of the capture, so the writer is never moved again.
- The affinity call runs under the engine mutex, at most once per 10 ms while the producer stays on one CPU, so it adds
  no per-record cost.

## Tests and controls added

| Item | Location |
|---|---|
| `colocated_immediate`: per-record wake, no batching, single-CPU placement within the starting set, restoration | `tests/native/capture_engine_check.cpp` |
| `faults_under_every_policy`: matrix over 7 configurations | same ([matrix](V85_A4_FAULT_INJECTION_MATRIX.md)) |
| Policy 3 in the invalid-policy and concurrent policy-change checks (`n % 4`, `round % 4`) | same |
| Runtime: every wake form writes a complete, verified capture; invalid forms are usage errors | `tests/test_runtime_native.py` |
| C interface accepts 3 and refuses 4 | `tests/test_capture_wake_policy.py` |
| Planted defects: co-located notify dropped; placement not restored; partial batch not woken at its budget | `tools/capture_engine_checks.py` |

## Known limits

- The writer cannot migrate while it waits. If the producer moves to another CPU, the writer follows at its next wait,
  at most once per 10 ms.
- On a saturated producer CPU the writer competes with the producer for it. Admission never waits for the writer
  (bounded queue, explicit `queue_limit`), but the time from admission to write can grow.
- The gain comes from avoiding a cross-CPU wake in a virtual machine. On bare metal it may be smaller. All evidence is
  exploratory (WSL2).
