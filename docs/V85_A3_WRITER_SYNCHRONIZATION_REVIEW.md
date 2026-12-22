# V8.5 stage A3: capture writer synchronization review

## Model

One producer (the offering thread: the acquisition thread in the runtime, the session thread in Python) and one
consumer (the writer thread `pb-capture`). Shared state is under one `std::mutex` with one condition variable:

| Shared state | Protected by | Transfer |
|---|---|---|
| `incoming_` buffer, counters, `closed_`, stop and cancel requests, wake-policy state | Engine mutex | The writer swaps `incoming_` and `outgoing_` under the mutex, then writes `outgoing_` without it |
| `outgoing_` | Writer only | — |
| `waiting_` (writer is waiting) | Engine mutex | The producer notifies at most once per wait (A1 wake-up rule; `must_wake()` decides by policy) |
| Final status | Engine mutex, then immutable | A finished result never changes (late cancel checked) |

## Points reviewed

| Point | Result |
|---|---|
| Start | Queue buffers, writer buffers and the lifecycle record are prepared before the thread is created; signals are blocked around creation so the writer inherits a full mask. **A3: the thread is named through its handle before start returns** (A2-T12). |
| Readiness | Start does not wait for the writer to run. This is intended: a writer blocked on a slow file must not block the acquisition. Nothing relies on the writer having run, except discovery by name, now fixed. |
| Discovery | By name in `/proc/self/task/*/comm`, in tests only. Correct from the return of start (A3). |
| Lost wake-up | The writer re-checks the queue under the mutex before it waits; the producer notifies while `waiting_` is set. Covered by *writer not woken*, *unarmed writer not woken for a held record* (planted defects) and `every_record_wakes_the_writer`. |
| Stop and cancel | Both set under the mutex and notify; a cancel during a batch stops between records (`cancel_during_a_batch`); a stop waits for queued records; a timed-out stop followed by cancel is checked (`late_cancel_after_a_timed_out_stop`). |
| Join | `pb_engine_join` with a timeout; a failed join is reported, not hidden (`failed_thread_join`). |
| Exceptions in the writer | Caught at the thread boundary and reported as a write failure (`writer_exception`); none cross the C ABI. |
| Cross-test interference | The Python tests of a blocked or ending writer require that no writer thread is left at their end (`writer_task_gone`). |
| Concurrency checks | `concurrent_use`, `concurrent_use_with_wake_policies`, `many_lifecycles`, TSan builds of the engine and the runtime. |

## Changes in A3

Only the naming in start. Timeouts unchanged; no new waits, threads or atomics.
