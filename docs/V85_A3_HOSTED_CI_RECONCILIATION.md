# V8.5 stage A3: hosted CI reconciliation

Free GitHub-hosted runners. The A3 candidate source is commit `5de54c5e5a1fc432e7cb10b79115d1800c5c0d14`. The commit
that adds the A3 documents changes `docs/` only. Every run of every A3 commit is listed, including the cancelled one.

## Runs by commit

| Commit | Run | Workflow | Trigger | Result |
|---|---|---|---|---|
| `ab79eae`, `412e46e`, `8edaa92` | — | — | Pushed together with `96fef43` | No separate runs: GitHub runs the pushed tip |
| `96fef43` | 50997183358 | Community verification | Push | Success: 10 jobs passed, 2 skipped (ARM64, firmware: manual only) |
| `96fef43` | 50997183227 | V8.5 development checks | Push | **Cancelled**: 5 jobs passed, 12 cancelled |
| `5de54c5` | 50997887115 | V8.5 development checks | Push | Success: 17 of 17 |
| `5de54c5` | 50997887232 | Community verification | Push | Success: 10 passed, 2 skipped (manual only) |
| `5de54c5` | 51003507184 | Community verification with ARM64 and firmware | Manual | Success: 16 of 16 |
| `5de54c5` | 51003512488 | Software qualification | Manual | Success: 23 passed, 2 skipped |

## The cancelled run and the line-ending commit

`96fef43` committed three LF files (`tests/native/allocation_check.cpp`, `tests/native/capture_engine_check.cpp`,
`tools/capture_engine_checks.py`) with CRLF line endings. A Windows Python edit had written them. Their content was
otherwise correct. `5de54c5` restores LF; `git diff --ignore-cr-at-eol 96fef43 5de54c5` is empty. History was not
rewritten.

The V8.5 development checks workflow has `concurrency: cancel-in-progress: true`. Pushing `5de54c5` therefore
cancelled run 50997183227 of `96fef43` while 12 of its jobs were still running. This is not a failure and not a pass:
those jobs never finished. The same jobs ran in full and passed on `5de54c5` (run 50997887115), which is the source
being qualified.

## Coverage on `5de54c5`

| Required | Run | Result |
|---|---|---|
| Python 3.10, 3.11, 3.12, 3.13, 3.14 | 51003507184, 51003512488 | Pass: 1,420 tests in each suite job (1,419 of A2 plus 1) |
| Native engine, g++ and clang++ x86-64 | 51003512488, 51003507184 | Pass: 1,420 tests each |
| Linux ARM64 | 50997887115 (native runtime), 51003507184 (full suite, twice) | Pass |
| ESP32 firmware, 5 profiles | 51003507184 | Pass. Compiled only, not run on a board |
| Differential seeds of the engines, 0 to 9999 | 51003512488 | Pass, 10 shards |
| Capture files with 8.3.0; distributions x86-64 and aarch64 | 51003512488 | Pass |
| Engine sanitizers, planted heap-use-after-free and data race | 51003507184, 51003512488 | Pass, contract 169 tests OK, planted defects reported |

| Native runtime and serial transport | g++ x86-64 | clang++ x86-64 | g++ ARM64 |
|---|---|---|---|
| Runtime tests (A2: 35) | 36 OK | 36 OK | 36 OK |
| Serial tests over pseudo-terminals | 15 OK | 15 OK | 15 OK |
| Serial differential against the Python transport | 3,400 sessions, no difference | Same | Same |
| Clean Linux container without Python or network: program and C consumer | Pass | Pass | Pass |
| Planted runtime defects (A1 31 + A3 1) | 32 of 32 | 32 of 32 | 32 of 32 |
| Planted serial defects (A2 29 + A3 1) | 30 of 30 | 30 of 30 | 30 of 30 |
| Unchanged copy passes in both defect runs | Yes | Yes | Yes |
| ASan, UBSan, TSan; three planted controls reported | Pass | Pass | Pass |

The 74 planted capture-engine defects run locally only (`a3/controls-3`, [negative controls](V85_A3_NEGATIVE_CONTROLS.md)),
as in A2.

## Skipped jobs: not passes

| Job | Run | Status |
|---|---|---|
| ARM64, firmware | 50997183358, 50997887232 | Skipped on push by design; they ran and passed in 51003507184 |
| Endurance E1 | 51003512488 | Not run. DEFERRED |
| Release staging and provenance | 51003512488 | Not run. A release step, not authorised |

## Local and hosted

The local gate (1,420 passed, 0 failed, 0 skipped) ran on the working tree just before the commits. That tree is
identical to `5de54c5` except for the line endings of the three files above. The native and capture suites were then
run again from the committed tree (355 tests OK). Hosted results are not performance results: shared runners are not
a controlled host.

Evidence: `~/pulsebridge-v85-evidence/a3/hosted/<run>/` holds `run.json`, `jobs.tsv` and, for the `5de54c5` runs, the
compressed full log.
