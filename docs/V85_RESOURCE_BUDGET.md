# V8.5 resource budget

> **Later change (owner decision of 2026-12-24):** both capture engines now default to batches of 16
> records (native 2 ms, Python 10 ms); from stage A0 until then the Python engine used 64. This document
> describes the state before both changes. See the [A4 closure report](V85_A4_CLOSURE_REPORT.md).

Status: development branch; measurements are provisional (one WSL2 host, not a dedicated
benchmark host).

The configured bounds, the allocation rules and the failure behaviour at each bound are
in [V85_OVERLOAD_AND_RESOURCE_POLICY.md](V85_OVERLOAD_AND_RESOURCE_POLICY.md#resource-budget).
This document adds three things: what V8.5 changes in the budget, what was measured
against it, and what is not bounded.

## What V8.5 changes

| Item | V8.4 | V8.5 |
|---|---|---|
| Capture bounds (records, bytes, record size, file size, duration) | as documented | unchanged, same defaults and ranges |
| Wake policy settings | none | `wake_batch_records` 1–65,536 (default 16) and `wake_budget_s` (default 2 ms, at most `flush_interval_s`). They limit how long a record may wait. They do not limit memory: a held batch is still inside `max_pending_records` and `max_pending_bytes`. |
| Native capture engine allocation at start | index arrays and buffers | adds a reserve of 4,096 flush-stage times (32 KiB, M11) on every start |
| Native data plane (`libpulsebridge_dataplane.so`) | not present | At most 4,096 bytes are taken per call. The reassembly buffer is fixed: 4,096 bytes plus one response. The six analysis windows hold 128 values each. Nothing grows with input. |
| Overload (M12) | queue pressure ends the capture | unchanged. Acquisition never blocks. A full queue rejects the record and ends the capture (`queue_limit`, `byte_limit`). |

Stage A5 adds fixed memory only: three stage histograms of 64 counters, the counters of one open and eight ended epochs, and
no thread. A snapshot is a bounded copy; none is queued. See the [A5 closure report](V85_A5_CLOSURE_REPORT.md).

## Measured against the budget

Source: M08 client benchmark, `m08/client/r4-*.jsonl`. 1,500 samples per run, 12 rounds
per arm, default bounds (queue 1,024 records and 8 MiB), CPython 3.14.4, WSL2.

| Wake policy | Engine | Median RSS (KiB) | Max peak RSS (KiB) | Max queue high-water (records) | Lost |
|---|---|---|---|---|---|
| (capture off) | — | 34,020–34,066 | 34,172 | — | 0 |
| `immediate` | native | 34,494 | 34,916 | 1 | 0 |
| `immediate` | Python | 34,090 | 34,496 | 2 | 0 |
| `batch:16:2000` | native | 34,478 | 34,916 | 4 | 0 |
| `batch:16:2000` | Python | 34,106 | 34,568 | 4 | 0 |
| `batch:64:10000` | native | 34,530 | 34,992 | 16 | 0 |
| `batch:64:10000` | Python | 34,102 | 34,508 | 16 | 0 |
| `adaptive:64:10000` | native | 34,486 | 34,968 | 7 | 0 |
| `adaptive:64:10000` | Python | 34,076 | 34,516 | 6 | 0 |

Reading:
- **Native engine:** about 0.45 MiB more resident memory than capture off. That is
  consistent with the loaded engine library plus the fixed allocation at start; the split
  between the two was not measured. It does not grow with the wake policy.
- **Python engine:** within about 0.1 MiB of capture off at this load.
- **Queue high-water:** the deepest queue was 16 records, against a bound of 1,024. Batching
  raises the depth, as designed. Even fixed 64-record batching with a 10 ms budget stays
  under 2 % of the bound, because the writer takes the batch when the budget expires.
- **Overload:** the queue bound was reached only where it was meant to be. The M15 overload
  workload ends every run with `queue_limit` and exactly one rejected record. Nothing stays
  pending, and the accounting identities hold in all 64 runs.

## Not bounded by these limits

- Python object overhead of queued records in the Python engine. Byte bounds count encoded
  size, not heap use. RSS is measured externally, as above.
- The application's own consumption of SDK samples. The handoff is bounded
  (`sample_capacity`), but a slow application causes `dropped` samples, not memory growth.
- File system cache and page cache.
- Memory under a dedicated-host formal benchmark, the E2 6 h and E3 24 h endurance runs,
  and the physical ESP32 and Raspberry Pi targets. These are deferred and are not claimed
  (see [V85_DEFERRED_QUALIFICATION_HANDOFF.md](V85_DEFERRED_QUALIFICATION_HANDOFF.md)).
