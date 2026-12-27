# V8.5 stage A1: owner acceptance record

**The owner accepted stage A1 and authorised stage A2 on 21 December 2026.** The approval was
given in writing in the development session. It is not a review by an independent engineer, and no
such review took place.

## Accepted identities

| Item | Commit |
|---|---|
| Start of stage A1 | `61be333` |
| Qualified production source | `8469c3d9fe680feaab54faf8a574298348253267` |
| Documentation | `b0117b04cac776004cf08fac39d5a23e6fd180fb` |

## Checks before any A2 change

| Check | Result |
|---|---|
| Branch and remote at the documentation commit | PASS |
| Documentation commit changes no production behaviour | PASS. 21 files, all in `docs/` or `CHANGELOG.md` |
| Hosted runs on the documentation commit | PASS, both ([reconciliation](V85_A1_FINAL_CI_RECONCILIATION.md)) |
| Deliverables of stage A1 | 15 of 15 present |
| Evidence checksums | 580 of 580 match |
| Local baseline on `8469c3d` | 1,403 tests, none skipped |
| Git objects, kernel log, Windows hardware log | No new fault |

One old mark is known and unchanged: the Linux file system recorded a single directory error on
29 November 2026, before this stage. Its count has stayed at one in every health record.

## Conditions carried into stage A2

| Item | Owner's instruction |
|---|---|
| V85-D13, burst timing | Not resolved. Build the native workload generator and separate producer lateness from runtime latency |
| V85-D22, median latency of batching | Accepted until stage A4. No change of the batching policy |
| A1-04, allocations when a capture runs | Stage A3. Add no steady-state allocation; measure and attribute any new one |

## Not authorised

Merging into `main`, changing the default engine, breaking an interface, the protocol or the
capture format, force pushes, tags, releases, PyPI, V8.3.1, V8.6, Rust, repository settings, paid
infrastructure, destructive cleanup, and starting stage A3.
