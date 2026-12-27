# V8.5 stage A4: fault-injection matrix

Status: **all cells pass on the A4 source, under plain, ASan/UBSan and TSan builds** (see the
[evidence manifest](V85_A4_TEST_AND_SANITIZER_EVIDENCE_MANIFEST.md)). Program: `tests/native/capture_engine_check.cpp`,
function `faults_under_every_policy`, run by `NativeFaultTests.test_fault_injection_program` and by
`tools/capture_engine_checks.py --only sanitizers`. Faults are injected by `--wrap` of `write`, `fsync` and `close`; the
engine has no test hooks. Every "complete-*" file is also verified by the Python reader (hash chain, footer, order).

## Configurations (columns)

| Column | Policy | Batch | Budget |
|---|---|---|---|
| immediate | `PB_WAKE_IMMEDIATE` | 1 | — |
| colocated | `PB_WAKE_IMMEDIATE_COLOCATED` | 1 | — |
| fixed4, fixed16, fixed64 | `PB_WAKE_BATCH` | 4, 16, 64 | 2 ms |
| timeout | `PB_WAKE_BATCH` | 65,536 | 2 ms |
| adaptive | `PB_WAKE_ADAPTIVE` | 64 | 2 ms |

## Faults (rows) and the contract checked in every column

| Fault | Injection | Required outcome (all checked) |
|---|---|---|
| Short writes | each `write` returns 1 to 7 bytes | complete, 501 records written, no error, file verifies |
| Interrupted writes | `EINTR` then success | complete, 501 written, file verifies |
| ENOSPC | writes fail with `ENOSPC` after 5,000 bytes | not complete; `os_error` ENOSPC; primary `write_failed` or `flush_failed`; cleanup `close_failed`; exactly 5,000 bytes on disk and reported |
| Sync failure | `fsync` returns `EIO`, sync requested | not complete, not synced; primary `sync_failed`, `os_error` EIO; 101 written (accepted ≠ durable is reported) |
| Close failure | `close` returns `EIO` | not complete; cleanup `close_failed`; primary OK; 101 written |
| Writer stall, then stop | writer blocked in its first write; 50 records queued; stop | complete; all 51 records written in order; file verifies |
| Writer stall, then cancel | as above with 100 records; cancel | cancelled, not complete; written + discarded = 101; at least 99 discarded |
| Saturation | stalled writer, `max_pending_records` 64 | exactly one refusal; primary `queue_limit`; high water ≤ 64; admitted = accepted + 1 (the lifecycle record); not complete |
| Low-rate partial batches | 5 records 5 ms apart, flush interval 10 s | each taken within budget + 500 ms scheduling slack (`max_queue_wait_ns`), not at the flush interval; complete, 6 written, file verifies |

7 configurations × 9 faults = 63 cells per build. Concurrent lifecycle (policy changes while producers offer, stop and
cancel racing admissions) is covered by the inherited `concurrent_use_with_wake_policies` and `cancel_during_a_batch`,
now including policy 3.

## Planted defects that this matrix and the co-located test must detect

| Defect | Detected by |
|---|---|
| Co-located notify dropped (deferred notify never issued) | `colocated_immediate` times out waiting for the writer |
| Placement not restored under another policy | `colocated_immediate` (`CPU_EQUAL` of starting and current mask) |
| Partial batch not woken at its budget (writer waits to the duration limit) | low-rate case times out |

All three are detected (`a4/checks/defects-a4.json`, and the full engine set in `a4/verify-2/`).

## Not covered

Power loss, real storage devices, NFS and other filesystems, physical serial hardware: deferred, as in A3.

## Corrective campaign

The full matrix, 9 faults under 7 configurations, passed again on `94732a0` in the plain, ASan/UBSan and TSan builds
(`c/verify-1/`). The adaptive column now exercises the new controller. All three defects listed above are still detected, and 8 new
planted defects cover the controller in both engines.
