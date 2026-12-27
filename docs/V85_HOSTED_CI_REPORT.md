# V8.5 hosted CI report

Every hosted run on `development/v8.5-low-latency-architecture`, on GitHub-hosted runners
(free tier). Each failure is explained, either here or in the
[defect register](V85_DEFECT_REGISTER.md). No failure was retried until it passed: each
was fixed in source, or its cause was shown to be outside V8.5 code. The fix was then
confirmed by the next run.

The final qualification run on the frozen candidate will be reported in the final
go/no-go report, which is written at the release-candidate decision.

## Workflows

| Workflow | File | Trigger | What it runs |
|---|---|---|---|
| Community verification | `protocol-smoke.yml` | push, pull request | Five `verify` jobs (Python 3.10–3.14): suite, ruff, pyright, repository integrity, coverage and package evidence. Plus `native-capture` (3.10 with g++, 3.14 with clang++), `native-sanitizers` (ASan/UBSan and TSan, with planted controls), `browser` (Playwright), `security`. `arm64` and `target-firmware` run on manual dispatch only |
| V8.5 development checks | `v85-development.yml` | push to the V8.5 branch | Native data plane with g++ and with clang++ (build, differential, planted controls), the suite on 3.10 and 3.14 with the native data plane installed, and the data plane fuzz job (generated inputs, a planted-defect positive control, then 15 minutes of coverage-guided fuzzing) |
| Software qualification | `software-qualification.yml` | manual dispatch, `expected_commit` required | Suite on 3.10–3.14 with the native engine required, native engine with g++ and clang++, 10 differential shards of 1,000 seeds, capture compatibility with 8.3.0, wheels and sdist on x86-64 and ARM64, optional E1 endurance and provenance |

`v85-development.yml` cancels a running job when a newer commit is pushed
(`cancel-in-progress`). Cancelled runs are listed below, but they are not results.

## Run history

| Commit | Community verification | V8.5 development checks | Explanation |
|---|---|---|---|
| b30ee26 | success (50459471818) | **failure** (50459472029) | V85-D01: the test generator did not wrap the 32-bit sequence |
| 0cdd01f | success (50599804720) | success (50599804679) | D01 fixed |
| b2e873e | **failure** (50608334746) | success (50608334910) | V85-D16: links to documents that were committed one commit later |
| 9558a49 | **failure** (50610367180) | success (50610367138) | `verify` passed (D16 fixed). `native-sanitizers` failed: V85-D09, a scheduling-dependent check |
| e824578 | success (50614813188) | cancelled (50614813152) | D09 fixed. Cancelled by the next push |
| c00667c | success (50614831634) | success (50614831588) | P3 hosted pass |
| 2b8bbef | **failure** (50617466077) | cancelled (50617465991) | V85-D12: a planted control was missed once on a slow runner |
| ca6ee95 | **failure** (50618343716) | **failure** (50618343675) | V85-D14: a test put `tools/` on `sys.path` |
| ddf9d39 | **failure** (50623351097) | **failure** (50623351163) | D14 (not yet fixed), and V85-D15: the fuzz control's pattern was not applied |
| 2b95e38 | success (50624486616) | cancelled (50624486650) | D12, D14, D15 fixed. The fuzz control was detected, and the generated inputs passed. The 15-minute step was cancelled at 899 s by the next push |
| b9a3b6f | success (50626053592) | success (50626053671) | Every job passed, including 15 minutes of fuzzing (5,932,772 executions in 901 s) |
| 2b2ea5c (candidate 1) | **failure**: push 50629703466 (`verify (3.13)`), dispatch 50629831455 (`arm64`) | success (50629703434) | V85-D19: a test waited 5 s for a record that a 5 s budget may hold. Software qualification 50629828524 passed in full |
| 13ec681 (candidate 2) | success: push 50637485191, dispatch 50637490188 (`arm64` and five firmware profiles) | success (50637485125) | D19 fixed. Software qualification 50637486961 passed in full (section below) |
| b228ee9 (documents) | success (50646022287) | success (50646022326) | — |
| aad66d9 (A0, version 8.5.0.dev1) | success (50648583796) | success (50648583788) | — |
| c1dcb3f (A0) | success (50652709129) | success (50652709230) | Last fully green commit before option B |
| 0c4dcbf (A0, option B) | **failure** (50660695714) | cancelled (50660695682) | V85-D20: pyright errors stopped all five `verify` jobs before the suite. V85-D21: `native-capture (3.14, clang++)`, 2 failures |
| 33da300 (A0, documents) | **failure** (50661239501) | **failure** (50661239525) | D20 again. D21: the 3.14 suite, 3 failures |
| a2d0a9f (A0, documents) | **failure** (50663970357) | cancelled (50663970377) | D20 again |
| 67c455f (A0, documents) | **failure** (50664195585) | **failure** (50664195579) | D20 again. D21: the 3.14 suite, 1 failure |
| de2de73 (A0, typing fix) | **failure** (50738045365) | success (50738045313) | D20 fixed: pyright passed in every `verify` job. D21: `verify (3.14)`, 3 failures, whose printed status shows the cause. Every other job that ran passed; `arm64` and `target-firmware` were skipped |
| d199f32 (A0 gate) | success (50750464375) | success (50750464371) | Every job that ran passed. 1,369 tests in each of nine full-suite jobs, none skipped. `arm64` and `target-firmware` were skipped by configuration, which is not a pass |
| 2a82308 (A4) | push success (51549058762); full run **cancelled** (51549105716) | success (51549058609) | `arm64` reached its 30-minute limit after its suites had passed (A4-F13); the job was split. Software qualification 51549105878: success. See the [A4 closure report](V85_A4_CLOSURE_REPORT.md#9-hosted-ci) |
| 87efb38 (A4, split ARM64 job) | **failure** (push 51557314212, `native-sanitizers`) | success (51557314223) | One of 98 planted defects escaped because of a race in its test (A4-F14). The test was made stricter |
| d1df9f9 (A4, A4-F14 fixed) | **failure** (push 51561680519, `native-sanitizers`) | success (51561680433) | Another planted defect escaped, for the same kind of reason (A4-F15). That check was made stricter too, and all 98 were run under load |

All run numbers are GitHub Actions run IDs in `Aditya123130/PulseBridge-Community`.

## Findings by kind

- **Product defects found by hosted CI:** none. Every hosted failure was in a test, a
  check, CI configuration or the commit process (D01, D09, D12, D14, D15, D16, D19).
- **Verification that hosted CI strengthened:**
  - D09, D12 and D19 were checks that depended on scheduling. Slow runners exposed
    them, and each check now asserts only what the engine promises.
  - D12 was the more serious: a planted defect went undetected. It is fixed, and the
    control has been detected on every later run.
- **Process:**
  - D14 led to the full local suite running before any push that adds a test module.
  - D16 led to the repository integrity check running on the committed tree before a push.

## Node 20 annotations and licence detection (M16)

- All actions are pinned by full commit SHA to their Node 24 releases (b30ee26). The
  annotation counts are in the [distribution manifest](V85_DISTRIBUTION_MANIFEST.md#4-node-20-annotations).
- The GitHub API reports the repository licence as Apache-2.0. The licence text is
  unchanged.

## Qualification of candidate 13ec681

Every job named `expected_commit` 13ec681183652a3cbeafb82ed822fdb45b52970d and refused any
other checkout. The evidence summary reports `required_stages_passed: true`, and its
117 checksums verify.

| Stage | Result |
|---|---|
| Suite, Python 3.10 to 3.14, native required | 1,315 tests, OK on each version |
| Native engine, g++ and clang++ | 71 of 71 planted defects detected with each compiler; sanitizers clean |
| Data plane (development checks), g++ and clang++ | 11 of 11 planted defects detected with each compiler |
| Differential | 10 shards of 1,000 seeds, all OK |
| Fuzzing (development checks) | Planted control detected ("mismatch: error counters"); 20,000 generated inputs with no mismatch; libFuzzer, 4,766,095 executions in 901 s |
| Capture files, 8.3.0 and the candidate | Each reads the other's files as complete and integrity-verified |
| Static and supply chain | ruff, pyright, repository integrity; pip-audit 0 vulnerabilities; bandit 0 high or medium severity |
| E1 endurance, one hour per engine | Passed on both. Growth after warm-up 0.37 MiB (native), 0.20 MiB (Python) |
| Wheels, x86_64 and aarch64 | Built, inspected and installed. See the [distribution manifest](V85_DISTRIBUTION_MANIFEST.md) |
| Provenance | Not run, by decision: the files are still named 8.4.0 (owner decision) |
| ARM64 suite (native `ubuntu-24.04-arm` runner) and ESP32 firmware, five profiles | Passed (dispatch run 50637490188) |

The release decision is in the [final go/no-go report](V85_FINAL_GO_NO_GO_REPORT.md).

## Not covered by hosted CI

Hosted CI does not cover:
- physical devices;
- dedicated-host performance;
- endurance beyond E1;
- power loss;
- independent review.

See [V85_DEFERRED_QUALIFICATION_HANDOFF.md](V85_DEFERRED_QUALIFICATION_HANDOFF.md). The
ARM64 jobs run on GitHub's native ARM64 runners (`ubuntu-24.04-arm`), a server-class
host and not a Raspberry Pi. `target-firmware` builds the firmware without flashing it.
