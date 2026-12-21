# V8.5 stage A1: hosted CI report

Free GitHub-hosted runners. The qualified source is commit
`8469c3d9fe680feaab54faf8a574298348253267`, tree `f1da452ffc8d12b6a385d9a9771420e0c82b4c84`. The
commit that adds this report changes documentation only; its own runs are in the
[reconciliation](V85_A1_FINAL_CI_RECONCILIATION.md).

## Qualifying runs, commit 8469c3d

| Run | Workflow | Trigger | Result |
|---|---|---|---|
| 50790139906 | V8.5 development checks | Push | 14 of 14 jobs passed |
| 50790138978 | Community verification with ARM64 and firmware | Manual | 16 of 16 jobs passed |
| 50790144761 | Software qualification | Manual | 23 jobs passed, 2 skipped |
| 50790139776 | Community verification | Push | 10 jobs passed, 2 skipped |

## Coverage

| Required by the owner | Run | Result |
|---|---|---|
| Python 3.10, 3.11, 3.12, 3.13, 3.14 | 50790138978, 50790144761 | PASS |
| Linux x86-64 native | 50790139906, 50790144761 | PASS, g++ and clang++ |
| Linux ARM64, full suite | 50790138978 | PASS, 1,403 tests |
| ESP32 firmware, 5 profiles | 50790138978 | PASS. Compiled only, not run on a board |
| Compatibility and distributions | 50790144761 | PASS, x86-64 and ARM64 |
| Sanitizers of the existing engines | 50790138978, 50790144761 | PASS |

| Native runtime | g++ x86-64 | clang++ x86-64 | g++ ARM64 |
|---|---|---|---|
| Tests, C consumer, container without Python or network | PASS | PASS | PASS |
| Planted defects | 31 of 31 | 31 of 31 | 31 of 31 |
| Unchanged copy passes | Yes | Yes | Yes |
| ASan, UBSan, TSan clean; three controls reported | PASS | PASS, without the Python tests under ASan | PASS |

## Skipped jobs: not passes

| Job | Run | Status |
|---|---|---|
| ARM64, firmware | 50790139776 | Skipped on push; they ran and passed in 50790138978 |
| Endurance E1 | 50790144761 | Not run. DEFERRED |
| Release staging and provenance | 50790144761 | Not run. A release step, not authorised |

## Failed runs, kept on record

Commit `a37188c` had the same `native/` and `pi/` content and failed. All causes were in tests or
test tools ([register](V85_A1_DEFECT_REGISTER.md)).

| Run | Failed jobs | Cause |
|---|---|---|
| 50784630079 | Defects, g++ x86-64 and ARM64 | The unchanged copy failed: a timing assumption in the check. These two defect runs are invalid |
| 50784630079 | Sanitizers, g++ x86-64 | Capture queue too small for a slow runner; planted address error not detected |
| 50784630079 | Sanitizers, g++ ARM64 | Planted address error not detected |
| 50784630079 | Sanitizers, clang++ | The check did not link with TSan |
| 50784668690 | ARM64 suite | A 20 s limit in an older test |

Runs 50784630057 and 50784794056 on `a37188c` passed. No job was rerun to turn a failure into a
pass; the corrections are a new commit.

## Limits

Hosted runners are shared virtual machines. Their timings are not performance results.
