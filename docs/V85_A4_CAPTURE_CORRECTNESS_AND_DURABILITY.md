# V8.5 stage A4: capture correctness and durability

Status: **contracts preserved; verified on `04e7eba` locally.** No capture-format, Protocol 3, footer or sync-rule
change. A4 changes only when the writer wakes and where it runs.

## Contracts and their evidence

| Contract | What A4 could have broken | Evidence at `04e7eba` |
|---|---|---|
| Format and Protocol 3 | Nothing: no encoder, reader, footer or record-layout change | `git diff 7d1964f..04e7eba` touches no encoder, reader or protocol file; every capture written in A4 verifies with the unchanged `CaptureReader` |
| Order | The deferred notify and placement could reorder takes | The writer still takes the whole queue in FIFO order under the mutex. The order check of every verified capture: 280 campaign runs, 28 wake runs, 24 resource runs, the runtime test of every wake form, the fault matrix |
| Accounting: offered = admitted + rejected; admitted = written + failed + discarded | A lost notify would leave records unwritten at stop | Every matrix cell checks it; `colocated_immediate` (3,002 written); wake runs `written = admitted` (28 of 28) |
| No lost wakeup | `colocated` defers the notify past the unlock | `offer()` issues the deferred notify after unlocking on every path. `offer_started()` issues it for the lifecycle record. Planted defect "co-located notify dropped" is detected. TSan program and contract pass |
| Bounded wait of a queued record | A batching wait without its budget | Planted defect "partial batch not woken at its budget" is detected. The low-rate matrix row passes under every policy |
| Durability: written ≠ durable; sync failure reported | Placement or batching must not hide a sync failure | Matrix row "sync failure" (`sync_failed`, EIO, not synced) under all 7 configurations |
| Failure reporting: primary and cleanup errors | Wake changes must not mask `write_failed`, `flush_failed` or `close_failed` | Matrix rows ENOSPC, close failure and short writes, under all 7 configurations |
| Stop and cancel semantics | A stalled writer with a deferred notify | Matrix rows stall + stop (all 51 written in order) and stall + cancel (written + discarded = 101) |
| Saturation | A co-located writer starved by its producer | Matrix saturation row (exactly one `queue_limit` refusal). Wake run at 10,000/s with the producer CPU fully busy: high water 62, capture complete |
| Thread placement | The writer left on one CPU after the policy changes | Planted defect "writer keeps its placement" is detected. `colocated_immediate` checks restoration to the starting set |
| Concurrent lifecycle | Policy 3 set while producers run, stop and cancel | `concurrent_use_with_wake_policies` and `cancel_during_a_batch` cover policy 3 (`n % 4`, `round % 4`) |

## Matrix and suites

- Fault matrix: 7 configurations × 9 faults = 63 cells, all passing, in the plain build and under ASan/UBSan and TSan
  ([matrix](V85_A4_FAULT_INJECTION_MATRIX.md)).
- Inherited capture suites: all pass in the gate (1,421 tests, 0 failures, 0 skips, `a4/verify-2/gate/`).
- Planted defects: engine 77 of 77, runtime 32 of 32, serial 30 of 30 detected; each set's unchanged control passes
  ([manifest](V85_A4_TEST_AND_SANITIZER_EVIDENCE_MANIFEST.md)).

## What this does not show

- Durability against power loss or on real storage devices: deferred, as in A3.
- Behaviour on a filesystem other than the test host's ext4 inside WSL2.
- Physical serial hardware.

## Corrective campaign

The contracts above hold on `94732a0`. No encoder, reader, footer, protocol or sync rule changed. All 260 campaign runs and 84 wake
runs completed with written = admitted. The suite passes with 1,479 tests, no failures and no skips, and 145 planted defects are
detected ([manifest](V85_A4_TEST_AND_SANITIZER_EVIDENCE_MANIFEST.md)).

## Architecture campaign

`0fa4bd3` changes where the engine's buffers live, not what it writes. Encoder, chain, footer, flush and sync rules are unchanged. The suite passes with
1,482 tests, no failures and no skips, and 153 planted defects are detected.

**A4-F8, corrected in both engines:** the flush deadline was checked after each record of a batch. If it had passed when a `batch` or `adaptive` batch was
taken, the first record was flushed alone and the rest waited for up to one more flush interval, inside the documented bound of budget plus flush interval.
The deadline is now served once, after the whole batch is written. Inside a batch only the record and size limits flush. File bytes, order, chain, sync and
the bound itself are unchanged, and a policy that takes one record at a time behaves as before.

| Check | Before | After |
|---|---|---|
| C++ engine, deadline passes before a batch is taken | Fails: later records of the batch are not readable | Passes |
| Contract test, both engines, 1 s flush interval (limit 0.5 s) | 1.003 s until the batch is readable | Passes |
| Python engine, deadline at each position of a batch of 8 | Up to 5 records left unflushed | All 8 flushed at every position |
| Full suite | - | 1,494 tests, no failures and no skips |
| Sanitizers; planted defects | - | Clean; 156 of 156 detected, 3 of them new for this rule |

**Measured after the correction:** 6 paired blocks against `0fa4bd3` (300 runs, none failed): no CPU or latency figure of 25 workloads is measurably
worse. In the one-hour run five series pass and the Python host with the Python engine fails its memory limit ([memory](V85_A4_MEMORY_AND_RESOURCE_IMPACT.md)).

**A4-F9, corrected in `2095c1d` and `0a26226`:** recovery and replay compare the file at the path with the file they have open, to notice a source that changes meanwhile. On
Windows, Python's `stat()` of a path reports the *creation* time as `st_ctime`, and `fstat()` of an open file the *change* time. They differ for almost every
real capture, so a good file was refused, and refused again on every retry. An earlier version of this page called the difference brief and said a later attempt
could succeed; **that was wrong**. No data was altered. On Windows both identities now come from `fstat()`; other systems behave as before.

| Real Windows files, Python 3.14.7 and 3.12.1 | Before | After |
|---|---|---|
| Capture open for 0.1 s | 50 of 50 refused, on both | 0 of 50 |
| Capture written at once | 16 and 21 of 100 refused | 0 of 100 |
| Second attempt on the same 150 files | 66 and 71 refused | 0 of 150 |
| Appended to, or replaced by an equal copy, while being read | Refused | Still refused |

The regression tests fail without the correction and pass with it, on Windows and, with Windows' times simulated, on Linux.
Windows is still not a qualified platform: only these tests ran there.

## When a record is safe (all policies)

| Moment | What it means | Lost if the process is killed | Lost if power fails |
|---|---|---|---|
| Accepted | In the bounded queue | Yes | Yes |
| Written to the writer's buffer | Still memory of the same process | Yes | Yes |
| Readable | Handed to the operating system | No | Possibly |
| Durable | `fsync` succeeded, once, at stop | No | No, as far as the disk honours it |

2,160 forced kills on ext4: every file recovered to an unbroken prefix. Most records lost in one kill: 21 with `immediate`, 34 with `batch:16`, 22 with the
commit-points prototype. This tests process termination only. **Power loss was not tested.**
