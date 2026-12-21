# V8.5 stage A0: final gate reconciliation

**A0 is closed: PASS, with provisional performance evidence.** The two criteria that were blocked
are resolved by the [owner's decisions](V85_A0_OWNER_APPROVAL_RECORD.md) of 2026-12-21. The two
job groups that were deferred have since run and passed. The [A0 gate report](V85_A0_GATE_REPORT.md)
keeps its original text; this file has the final state.

## Source identity

| Item | Value |
|---|---|
| Tested commit | `d199f32e623b984e2069d4710a96796dfc802b91` |
| Documentation commit, start of A1 | `61be33360e2b1a1bef4361874980c567a3ff179a`, tree `3d84bc4bc9e373ed84334662098b5c285b34c050` |
| Difference between them | Five files in `docs/`. No source, test, tool, workflow or build file |
| Repository | Local and remote branch equal, `git fsck --connectivity-only` without problems |
| Machine | No Windows hardware-error event, no crash; ext4 error count 1, from November 2026, unchanged; 67 GiB free on the Windows disk |

## Hosted results at 61be333

| Run | Result | Jobs that did not run |
|---|---|---|
| 50760281374, Community verification (dispatched) | Success, every job | None |
| 50760287091, Software qualification | Success | Endurance E1 and release staging: not requested, **not counted as passes** |
| 50759643999, V8.5 development checks (push) | Success | None |
| 50759643816, Community verification (push) | Success | `arm64`, `target-firmware`: skipped on push, **not counted**; covered by the dispatched run |

What these runs cover:

| Requirement | Evidence |
|---|---|
| Python 3.10 to 3.14 | 1,369 tests on each version |
| Linux x86-64 native | 1,369 tests with g++ and with clang++ builds; sanitizers |
| Linux ARM64 native | 1,369 tests with the Python engines and again with the native ones; sanitizers |
| ESP32 firmware | All five profiles compile. Nothing was flashed |
| Compatibility and distribution | 8.3.0 file compatibility, 10,000 differential seeds, wheels for x86-64 and ARM64 |

ARM64 and firmware had been skipped at d199f32. They are now covered at a commit with the same
product code. The runs showed no defect.

## Performance evidence

| Measure | Python engine | Native engine | Limit |
|---|---|---|---|
| Capture throughput loss, upper bound | 14.79 % | 12.94 % | 15 % |
| Capture CPU overhead, upper bound | 17.61 % | 17.16 % | 30 % |

- Python-capture host path at 3,000 events/s: p99 about 20 % lower, p50 about 12 % higher.
- The Python margin is 0.21 percentage points. It is **not** a robust performance qualification.
- The failed runs (17.21 %, 16.39 %, 15.22 %) and the invalid one (14.41 %) are kept.
- All of it is provisional development evidence from one shared machine. The formal result on a
  dedicated host stays deferred.

## Final criteria

| Criterion | Status at A0 gate | Final |
|---|---|---|
| Approved architecture record | BLOCKED | PASS: approved |
| Approved workload and resource budgets | BLOCKED | PASS: approved |
| Affected tests and full CI | PASS for jobs that ran; ARM64, firmware deferred | PASS, ARM64 and firmware included |
| All other criteria | PASS | PASS |

## Traceability of M01 to M16

The [matrix](V85_MASTER_PLAN_TRACEABILITY_MATRIX.md) was compared with the revised plan. Every
module has a row and a stage that continues it. Two stay partial, as planned: M02 (native transport,
stage A2) and M11 (joining T0 to T5 per record, stage A5).

## Obligations carried forward

| Item | Stage |
|---|---|
| V85-D13: the Python burst workload cannot send its requests on time | Open until the native producer is shown to |
| V85-D22: median latency cost of batching | A4 |
| Dedicated-host performance, E2, E3, hardware, power loss, independent review | Deferred, unchanged |
