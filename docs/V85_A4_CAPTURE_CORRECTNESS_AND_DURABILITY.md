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

**A4-F8, found by reading, not changed:** the flush deadline is checked after each record of a batch. If it has passed when a `batch` or `adaptive` batch is
taken, the first record is flushed alone and the rest wait for up to one more flush interval. The delay stays inside the documented bound of budget
plus flush interval. Correcting it alters flush timing, so it is left to the owner.
