# V8.5 stage A1: gate decision

**Stage A1 meets its acceptance criteria. Recommendation: GO for stage A2, subject to the owner's
review.** This is not a release decision.

**The owner accepted stage A1 and authorised stage A2 on 21 December 2026**
([record](V85_A1_OWNER_ACCEPTANCE_RECORD.md)). The text below is as it was at the gate.

Qualified source: `8469c3d9fe680feaab54faf8a574298348253267`, on
`development/v8.5-low-latency-architecture`. Checksums: [manifest](V85_A1_EVIDENCE_MANIFEST.md).

## Criteria

| # | Criterion | Status | Evidence |
|---|---|---|---|
| 1 | Runtime architecture, ownership, no Python interpreter | PASS | [Architecture](V85_A1_RUNTIME_ARCHITECTURE.md) |
| 2 | Lifecycle | PASS | [Lifecycle](V85_A1_RUNTIME_LIFECYCLE_SPEC.md) |
| 3 | C interface, with a genuine C consumer | PASS | [ABI](V85_A1_C_ABI_SPECIFICATION.md) |
| 4 | Standalone execution without Python | PASS | [Guide](V85_A1_STANDALONE_RUNTIME_GUIDE.md); container job |
| 5 | Existing engines, interfaces and files unchanged | PASS | [Compatibility](V85_A1_COMPATIBILITY_REPORT.md) |
| 6 | Full regression suite | PASS | 1,403 tests, none skipped: 1,369 and 34 new |
| 7 | Sanitizers and planted defects | PASS | [Tests](V85_A1_TEST_AND_SANITIZER_REPORT.md) |
| 8 | Hosted x86-64, ARM64 and firmware builds | PASS | [Hosted CI](V85_A1_HOSTED_CI_REPORT.md) |
| 9 | Resource and performance baseline | PASS as a baseline | [Baseline](V85_A1_RESOURCE_AND_PERFORMANCE_BASELINE.md) |
| 10 | Confirmed defects resolved | PASS, one item carried | [Register](V85_A1_DEFECT_REGISTER.md) |
| 11 | Traceability | PASS | [Traceability](V85_A1_MASTER_PLAN_TRACEABILITY.md) |
| 12 | Independent review | DEFERRED | None took place |

## Carried obligations

| Item | Stage |
|---|---|
| V85-D13, burst timing. The native producer was late in a median of 0 % of bursts, but in 4.9 % in one of 14 runs | Open |
| V85-D22, median latency of batching, accepted by the owner until then | A4 |
| A1-04, allocations when a capture runs | A3 |

## Not established

- The runtime cannot talk to a real device. Its input is synthetic.
- The V8.5 performance targets. The measurements come from one laptop under WSL2.
- Dedicated-host performance, endurance, hardware, power loss: DEFERRED.

## What stage A2 would need

Approval of this gate. Stage A2 adds the native serial transport behind the runtime's transport
interface. The default engine stays Python.
