# V8.5 stage A2: hosted CI report

Free GitHub-hosted runners. The qualified source is commit
`0101ee19fe633ec6be3ee6721d4a1deadea69162`, tree `016851ff8ee202061b8e7c8f11a1a604d8bcb145`. The
commit that adds this report changes documentation only.

## Qualifying runs, commit 0101ee1

| Run | Workflow | Trigger | Result |
|---|---|---|---|
| 50958273641 | V8.5 development checks | Push | 17 of 17 jobs passed |
| 50958286715 | Community verification with ARM64 and firmware | Manual | 16 of 16 jobs passed |
| 50958290834 | Software qualification | Manual | 23 jobs passed, 2 skipped |
| 50958273688 | Community verification | Push | 10 jobs passed, 2 skipped |

## Coverage

| Required by the owner | Run | Result |
|---|---|---|
| Python 3.10, 3.11, 3.12, 3.13, 3.14 | 50958286715, 50958290834 | PASS, 1,419 tests in each suite job |
| Linux x86-64 native | 50958273641, 50958290834 | PASS, g++ and clang++ |
| Linux ARM64 | 50958273641 (native runtime), 50958286715 (full suite) | PASS |
| ESP32 firmware, 5 profiles | 50958286715 | PASS. Compiled only, not run on a board |
| Differential seeds of the existing engines, 0 to 9999 | 50958290834 | PASS, 10 shards |
| Compatibility of capture files with 8.3.0, and distributions | 50958290834 | PASS, x86-64 and ARM64 |
| Sanitizers of the existing engines, with planted defects | 50958273688, 50958286715 | PASS |

| Native runtime and serial transport | g++ x86-64 | clang++ x86-64 | g++ ARM64 |
|---|---|---|---|
| Runtime tests | 35 OK | 35 OK | 35 OK |
| Serial tests over pseudo-terminals | 15 OK | 15 OK | 15 OK |
| Serial differential sessions against the Python transport | 3,400, no difference | 3,400, no difference | 3,400, no difference |
| Clean Linux container without Python or network: runtime, capture, serial session, C consumer | PASS | PASS | PASS |
| Planted defects, stage A1 | 31 of 31 | 31 of 31 | 31 of 31 |
| Planted defects, serial transport | 29 of 29 | 29 of 29 | 29 of 29 |
| Unchanged copy passes in both defect runs | Yes | Yes | Yes |
| ASan, UBSan, TSan clean; three planted controls reported | PASS | PASS, without the Python tests under ASan | PASS |

The serial sessions run over pseudo-terminals with software devices. They are not a physical
qualification ([limits](V85_A2_PSEUDOTERMINAL_QUALIFICATION.md)).

Under ASan the g++ targets also run the Python tests of the runtime and the transport. Five of them
are skipped there by the tests themselves (`tests/test_runtime_native.py`): they check the symbols
or the build of the library, which a sanitizer build changes, or they build their own copy. These five
run without sanitizers in the runtime tests job of the same target, where nothing is skipped. clang
links ASan into the program, so the Python tests do not run under it; the C check does.

Evidence: `~/pulsebridge-v85-evidence/a2/hosted-0101ee1/`, one folder per run with its job list and
artifacts; `counts.txt` holds the counts above.

## Skipped jobs: not passes

| Job | Run | Status |
|---|---|---|
| ARM64, firmware | 50958273688 | Skipped on push; they ran and passed in 50958286715 |
| Endurance E1 | 50958290834 | Not run. DEFERRED |
| Release staging and provenance | 50958290834 | Not run. A release step, not authorised |

## Failed runs, kept on record

Every failure below is kept. No job was rerun to turn a failure into a pass; each correction is a new
commit. None of the causes was in the product source: `native/` and `pi/` are the same in all five commits.

| Commit | Run | Failed jobs | Cause |
|---|---|---|---|
| `acdc1fa` | 50853879656 | Native runtime tests, all three targets, last step | The baseline tool needs the packaged data plane library, which the job did not build ([A2-T8](V85_A2_DEFECT_REGISTER.md)) |
| `acdc1fa` | 50853902833, 50853896069 | Cancelled by me, superseded by `e10ae26` | Not a result |
| `e10ae26` | 50856436764 | Native runtime tests, g++ and clang++ x86-64 | The differential replay knew only a lost reply; a stalled runner lost the link before a request could be written ([A2-T9](V85_A2_DEFECT_REGISTER.md)) |
| `8a3d456` | 50865603673 | Native engine with g++ | A serial program test needed a stale reply that only timing produced ([A2-T10](V85_A2_DEFECT_REGISTER.md)) |
| `8a3d456` | 50865583361 | Native runtime sanitizers, clang++ x86-64 | The ASan check of a failed open found a different descriptor count once; cause not established ([A2-T11](V85_A2_DEFECT_REGISTER.md)) |
| `8a3d456` | 50865603673 | Suite on Python 3.10 | An unchanged stage A1 test found no capture writer thread once; cause not established ([A2-T12](V85_A2_DEFECT_REGISTER.md)) |
| `6da1a19` | 50950730555 | native-sanitizers, capture engine | A planted capture defect went undetected once: its test let queued records be discarded ([A2-T13](V85_A2_DEFECT_REGISTER.md)) |

The other runs on these commits passed: on `acdc1fa` 50853879667; on `e10ae26` 50856452049,
50856459309 and 50856436829; on `8a3d456` 50865598073 and 50865583586; on `6da1a19` 50950730499, 50950742503 and 50950747010. A2-T11 and
A2-T12 did not recur on `6da1a19` or on the qualified source.

The register keeps A2-T11 and A2-T12 with their causes not established. Each passed in two later
rounds of the same jobs, which shows they are rare, not that they are gone.

## Limits

Hosted runners are shared virtual machines. Their timings are not performance results.
