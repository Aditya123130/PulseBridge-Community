# V8.5 stage A3: executive summary

Stage A3, "Deterministic native runtime and allocation control", is implemented and verified on
`development/v8.5-low-latency-architecture` at `5de54c5`. It stops at the owner gate. The
[gate decision](V85_A3_FINAL_GATE_DECISION.md) recommends acceptance. Performance is **not fully qualified**,
because A2-F1 stays open for A4.

## What changed

- The capture engine encodes each record directly into queue buffers that are reserved once, when the session
  starts. These buffers are bounded by the byte limit plus one maximum record. While a session runs, the acquisition
  and writer threads no longer allocate. There are no leases, no pools, no custom allocator and no lock-free code
  ([architecture](V85_A3_ALLOCATION_ARCHITECTURE.md), [bounds](V85_A3_MEMORY_BOUND_ANALYSIS.md)).
- The capture writer thread is named in start, before it can run. This corrects the race behind A2-T12
  ([investigation](V85_A3_A2_T12_INVESTIGATION.md)).
- Tests: per-thread, per-phase allocation counting with a positive control; an exact descriptor check of the port
  after a failed open, for A2-T11 ([investigation](V85_A3_A2_T11_INVESTIGATION.md)); new planted defects.
- Unchanged: the 14-function C ABI, the capture ABI and file bytes, Protocol 3, the Python default engine and
  default wake policies, installation without a compiler, firmware ([compatibility](V85_A3_ABI_COMPATIBILITY.md)).

## Results

| Area | Result |
|---|---|
| A1-04 allocations | Closed: 0 steady-state allocations on the acquisition and writer threads in 14 scenarios (before: 5–13 per session) |
| A2-T11, A2-T12 | Closed as two separate findings, each with a correction and a planted defect |
| Tests | 1,420 passed, 0 failed, 0 skipped, 0 deferred, locally and in every hosted suite job (Python 3.10–3.14, x86-64 and ARM64) |
| Planted defects | Engine 74 of 74, runtime 32 of 32, serial 30 of 30 |
| Sanitizers | ASan, UBSan, TSan clean with controls; clang and ARM64 hosted |
| Hosted CI on `5de54c5` | 4 runs, all success; the cancelled `96fef43` run is kept on record ([CI](V85_A3_HOSTED_CI_RECONCILIATION.md)) |
| Performance, `immediate` | Loss 12–15 % (bound), within 15 %; added CPU about 51–55 %, above 30 %: **A2-F1 unchanged, A4** |
| Performance, `batch` | Within every limit, including the 5 % stretch; about 1.6 points of loss and 2.1 points of CPU above A2 (**A3-P1**) |
| Session start with capture | About 220 µs slower (the buffers are reserved once), in exchange for no allocation during the session |

All performance results are local and provisional. They come from pseudo-terminals and a software device, and none is
a hardware measurement ([performance](V85_A3_PERFORMANCE_RESULTS.md)).

## For the owner

1. Accept or return stage A3.
2. Decide A3-N1: under strict overcommit, the largest configuration may now be refused at start instead of failing
   during the session.
3. Note A3-P1, the small `batch` cost increase, which is within limits and has no established cause.
4. Authorise A4 separately if wanted. A4 carries A2-F1 and V85-D22.

Open and deferred items are in the [register](V85_A3_OPEN_FINDINGS_REGISTER.csv); the requirements in the
[traceability matrix](V85_A3_REQUIREMENTS_TRACEABILITY.csv). Raw evidence is outside the repository, under
`~/pulsebridge-v85-evidence/a3/`, and is listed with checksums in the [manifest](V85_A3_EVIDENCE_MANIFEST.md).
