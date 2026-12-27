# V8.5 stage A2: gate decision

**Stage A2 meets its acceptance criteria, with one budget not met by the default policy: criterion 10.
Recommendation: GO for stage A3, subject to the owner's review.** This is not a release decision.

Qualified source: `0101ee19fe633ec6be3ee6721d4a1deadea69162`, on
`development/v8.5-low-latency-architecture`. Checksums: [manifest](V85_A2_EVIDENCE_MANIFEST.md).

## Criteria

| # | Criterion | Status | Evidence |
|---|---|---|---|
| 1 | Native Linux serial transport in the standalone runtime | PASS | [Implementation](V85_A2_IMPLEMENTATION_REPORT.md) |
| 2 | Runs without Python | PASS | Container job, [hosted CI](V85_A2_HOSTED_CI_REPORT.md) |
| 3 | Protocol 3 correct for split, damaged and repeated data | PASS | [Ingress](V85_A2_NATIVE_PROTOCOL_INGRESS_REPORT.md) |
| 4 | Every wait ends on a stop; errors are reported | PASS | [Contract](V85_A2_ERROR_AND_CANCELLATION_CONTRACT.md) |
| 5 | Same results as the Python transport: 10,000 seeds locally, 3,400 on each hosted target | PASS | [Differential](V85_A2_DIFFERENTIAL_VERIFICATION_REPORT.md) |
| 6 | Planted defects: 31 of stage A1, 29 of stage A2 | PASS | [Controls](V85_A2_NEGATIVE_CONTROL_REPORT.md) |
| 7 | Full regression suite and sanitizers | PASS | [Tests](V85_A2_TEST_AND_SANITIZER_REPORT.md): 1,419 tests, none skipped |
| 8 | Existing engines, interfaces, files and firmware unchanged | PASS | [Compatibility](V85_A2_COMPATIBILITY_REPORT.md) |
| 9 | Native transport shows a benefit | PASS over pseudo-terminals | [Baseline](V85_A2_PERFORMANCE_BASELINE.md): 33 % more events per second, 54 % less CPU |
| 10 | Capture budgets on the serial path | **`immediate`, the default: throughput met (12.4 % of 15 %), CPU NOT MET (52.1 % of 30 %).** `batch`: both met (2.6 %, 15.2 %) | [Baseline](V85_A2_PERFORMANCE_BASELINE.md#cost-of-a-capture) |
| 11 | Hosted x86-64, ARM64 and firmware builds | PASS | [Hosted CI](V85_A2_HOSTED_CI_REPORT.md) |
| 12 | Confirmed defects resolved | PASS, items carried below; two rare test failures without an established cause stay open (A2-T11, A2-T12) | [Register](V85_A2_DEFECT_REGISTER.md) |
| 13 | Traceability | PASS | [Traceability](V85_A2_MASTER_PLAN_TRACEABILITY.md) |
| 14 | Independent review | DEFERRED | None took place |

Criterion 10 is not a regression: stage A1 saw the same effect with the synthetic device. The budgets
were qualified in stage A0 on the Python host path, and that result stands. The correction is a change
of the wake policy, which the owner reserved for stage A4.

## Carried obligations

| Item | Stage |
|---|---|
| A2-F1, CPU cost of a capture with `immediate` | A4 |
| V85-D22, median latency of batching | A4 |
| A1-04, allocations when a capture runs | A3 |
| V85-D13: the native producer is accepted; the study's burst comparison has to be repeated with it | A8 |

## Not established

- Anything with a physical device. All devices were software behind pseudo-terminals, which have no
  baud rate, electrical errors, modem lines or USB behaviour
  ([limits](V85_A2_PSEUDOTERMINAL_QUALIFICATION.md)).
- Dedicated-host performance, endurance, power loss: DEFERRED.
- Reconnection. A lost link ends the session.

## What stage A3 would need

Approval of this gate. Stage A3 is memory and concurrency, with A1-04.
