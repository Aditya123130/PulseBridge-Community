# V8.5 stage A6: closure record

This record was missing from the source tree. It was added on 2026-12-27, after stage A7 had begun.
Below the line is the closure of 2026-12-26 from the sealed A6 evidence, unchanged
(`closure/A6_CORRECTIVE_CLOSURE.md`, SHA-256 `307091d99c7739d971671cce970d45428ee0da3ed6f50bb275df98bb71e7e56b`).
Paths such as `logs/`, `perf/`, `plan/` and `review/` are in that evidence, not in this repository.
Each requirement with its test, evidence, result and limitation is in
`V85_A6_REQUIREMENTS_TRACEABILITY.csv`, which was put together from the same evidence on
2026-12-27; no test was run again for it. There, `A6/` stands for the evidence folder.

---

# A6 corrective closure

Baseline `32e531652006353bff38c6ac9100d0db614175d0` (tree `34298e81`). Final `561eb895cc6dc1b1de2282e7537bd7cce743c586` (tree `625a40f4a62cd12d7c137a9ea9d8cecc254ffedc`), branch `development/v8.5-a6-native-first`.
Nothing was merged, tagged, released or put on PyPI. The default engine and the recording format are unchanged. The review was done by the same AI that wrote the code; it is not an independent human review.

## 1. Why 19 hosted jobs failed

| Jobs | Cause | Correction |
|---|---|---|
| 17 coverage jobs | The jobs did not build the native runtime. 26 tests skipped, so coverage was 92.7 % of lines and 89.2 % of branches | The jobs build the native engine, prove which engine they test, and refuse to skip. New tests cover failures of the native engine |
| 2 distribution jobs | The wheel checker read the header of the directory entry `pulsebridge/include/` as if it were a file | Every member is checked: plain files and the directories that hold them, no links, no path outside, no duplicates |

The limits (98 % lines, 95 % branches) were not changed and no product file was excluded. The 5 skipped jobs were only for manual starts (arm64, firmware) or switched off by input (endurance, release staging).

## 2. Corrections in the product

| Problem | Correction | Proof |
|---|---|---|
| Ctrl-C at a bad moment could hang or crash a client (seven causes) | Short uninterruptible regions; ownership is always recorded; a recording lost on its way to the caller is ended by the next one | The old source fails in all four combinations; the new one passes on Python 3.10 to 3.14 |
| A C++ session destroyed while another thread starts it could leak | New `close(timeout)` and a written rule for threads; the C interface is unchanged | Sanitizers and a test with races |
| Sample check before recording used loops | Direct checks | Same verdict on 400,000 random records. No measurable speed difference; nothing is claimed |

Limits that remain: on Python 3.10, several Ctrl-C within microseconds can hit a defect of the interpreter itself. Destroying a C++ object while other threads use it stays unsupported; `close` is the supported way.

## 3. Local results on the final commit

The complete verification ran on `596588f`. Two commits follow it; `pi/` and `native/` are identical in all three. `4e6ff22` changes `tests/test_native_failures.py` (7 lines). `561eb89` changes `tools/capture_engine_checks.py`: it keeps the output of a planted defect that a sanitizer did not report. Only the affected checks were repeated locally: that test file (21 tests) and the planted defects it detects on `4e6ff22`; the new reporting path, ruff and pyright on `561eb89`. The complete suites run on it in the hosted jobs.

| Check | Result |
|---|---|
| Python suite, native engine present | 1,866 run, 3 skipped (they need a Git checkout and passed there separately) |
| Python suite, no native library | 1,866 run, 51 skipped because they test the native library |
| Python 3.10, 3.11, 3.12, 3.13 | 1,866 run each, no failure; 5, 4, 3 and 3 skipped |
| Python coverage | 3.14: lines 98.81 %, branches 95.80 %. 3.10 to 3.13: 98.79 %, 96.59 % |
| Native C++ coverage, reported separately | lines 2,937 of 3,076 (95.5 %), branches 2,895 of 3,535 (81.9 %) |
| Sanitizers (address, undefined behaviour, thread) | Passed for runtime, capture and data plane |
| Planted defects | All detected in the runtime, serial, capture, data plane, C++ interface and Python engine sets |
| Package | 18 of 18 steps: inspection; install, use, uninstall and reinstall without a compiler, native and pure Python |
| ruff, pyright, bandit | Passed |

The suite grew from 1,778 to 1,866 tests: new tests for native failures, Ctrl-C, the C++ session end and the wheel checker.

## 4. Hosted results

Exact commit `561eb895`. 83 jobs: 78 passed, 5 skipped, 0 failed, 0 cancelled.

| Run | Passed | Skipped |
|---|---|---|
| [Software qualification, manual start](https://github.com/Aditya123130/PulseBridge-Community/actions/runs/51868490926) | 23 | 2: endurance E1, release staging (switched off by input) |
| [Community verification, manual start](https://github.com/Aditya123130/PulseBridge-Community/actions/runs/51868487637) | 19 | 0 |
| [Community verification, push](https://github.com/Aditya123130/PulseBridge-Community/actions/runs/51868486784) | 12 | 3: arm64, arm64-native, target-firmware (manual start only; they passed in the manual run) |
| [V8.5 development checks, push](https://github.com/Aditya123130/PulseBridge-Community/actions/runs/51868486682) | 24 | 0 |

Endurance E1 and release staging did not run and are not counted as passed.

History, kept in `logs/a68/hosted-*`: `32e5316` 54 passed, 19 failed, 5 skipped. `596588f` 76, 1, 5. `4e6ff22` 77, 1, 5. `561eb89` 78, 0, 5.

## 5. Performance (frozen method, 30 matched blocks, 95 % intervals)

Measured on `596588f`; `pi/` and `native/` are identical in the final commit. 3,420 runs, none invalid. WSL2, simulated board over a pseudo terminal. A limit is judged on the unfavourable end of the interval.

**Compared with V8.4**

| Measure | Python API, native engine | C++ program |
|---|---|---|
| Throughput without pacing | 2.17 times [2.17, 2.18] | 2.18 times [2.17, 2.21] |
| CPU per event without pacing | -67.3 % [67.1, 67.5] | -81.0 % [80.9, 81.1] |
| Exchange time p99 without pacing | -49.0 % [48.7, 49.6] | -49.0 % [48.5, 50.0] |

**Cost of recording, compared with the same engine without recording.** Limits: CPU 30 %, throughput loss 15 %.

| Engine and policy | Extra CPU | Throughput loss | Verdict |
|---|---|---|---|
| Native, batch:16 | +6.1 % [5.5, 6.7] | 1.1 % [0.6, 1.6] | Met |
| Native, batch:64 | +6.5 % [6.0, 7.3] | 1.6 % [1.0, 2.0] | Met |
| Native, colocated | +13.9 % [13.2, 14.3] | 8.0 % [7.4, 8.4] | Met |
| Native, adaptive:64 | +18.8 % [17.7, 20.4] | 6.9 % [6.4, 7.4] | Met |
| Native, immediate | +31.0 % [29.0, 32.3] | 11.5 % [11.0, 12.2] | **CPU failed** |
| C++ program, batch:16 | +11.4 % [11.0, 11.8] | 1.0 % [0.5, 1.4] | Met |
| C++ program, batch:64 | +11.7 % [11.0, 12.1] | 1.2 % [0.9, 1.7] | Met |
| C++ program, colocated | +22.8 % [22.4, 23.4] | 8.0 % [7.3, 8.5] | Met |
| C++ program, adaptive:64 | +29.7 % [28.7, 30.6] | 6.5 % [6.0, 7.1] | **CPU failed** (upper end above 30) |
| C++ program, immediate | +48.8 % [47.8, 49.6] | 11.6 % [11.3, 11.8] | **CPU failed** |
| Python engine, batch:16 | +10.5 % [8.8, 12.0] | 6.5 % [5.2, 8.0] | Met |
| Python engine, batch:64 | +9.5 % [8.6, 10.9] | 5.9 % [4.7, 6.7] | Met |
| Python engine, colocated | +10.8 % [9.8, 11.7] | 9.8 % [9.1, 10.6] | Met |
| Python engine, adaptive:64 | +17.5 % [16.1, 18.4] | 12.2 % [11.6, 12.9] | Met |
| Python engine, immediate | +18.0 % [16.7, 20.6] | 12.4 % [11.6, 13.5] | Met |

The earlier campaign on `32e5316` had four failed limits: the three above and the throughput loss of the Python engine with `immediate` (13.4 %, upper end 15.05). That fourth one is now inside its limit. No change was made to speed it up, so this is a limit close to the edge, not an improvement. Both results stay on record.

**The unchanged Python engine compared with A5.** Without pacing: throughput 0.99 [0.99, 1.01], CPU 1.01 [0.99, 1.01]. At fixed rates CPU per event is 0 to 2.5 % higher, and at several rates the interval lies just above 1 (highest upper end 1.055, at 100 events per second in process). The earlier campaign showed no such difference. I did not find out why. It can be the direct sample checks, or the other load on the computer.

**While another Python thread computes.** The native engine keeps its throughput (1.0005) and exchange p99 (0.96). The time until Python code sees a record still grows about 34 times, because Python itself is busy.

Records were lost only in cases built to overload the reader; every loss was counted.

The immediate policy wakes the writer for every record. With a writer that does no work at all, that wake alone costs +46.4 % CPU [39.8, 51.1] in the standalone program on this WSL2 computer; the complete recording costs +46.6 % [42.6, 51.4]. So the 30 % limit cannot be met by faster code while keeping one wake per record. The owner's amendment of 2026-12-24 names `immediate` a documented exception, and the original failure stays recorded.

## 6. Platforms

| Platform | State |
|---|---|
| Linux x86-64 (WSL2, Ubuntu) | Tested locally and hosted |
| Linux arm64 | Hosted machines only; not a Raspberry Pi test |
| Windows, macOS native engine | Not implemented. Pure Python only |
| ESP32 boards | Firmware compiles; no physical test |

## 7. What is open

| Item | Kind |
|---|---|
| Performance limits marked failed above | Performance failure, for the owner |
| Native reader, replay, automatic reconnect | Future feature |
| Native Windows and macOS engine | Unsupported operation |
| ESP32, Raspberry Pi, power loss, 6 h and 24 h runs | Physical or long qualification |
| Independent human review | Not done |

## 8. Decisions

| Decision | Result |
|---|---|
| Local software correctness | PASS |
| Hosted CI on the exact commit | PASS |
| Native performance | CONDITIONAL. Large gains against V8.4; three recording limits failed |
| Physical hardware | NOT QUALIFIED |
| A6 adoption readiness | CONDITIONAL GO for opt-in use. NO-GO as the default engine |
| A7 implementation readiness | GO |
| Production release | NO-GO |

Recommendation: close A6 as a development stage, keep the three failed limits open for the owner, start A7 on its own branch.

### Start condition for A7, item by item

| Condition | State |
|---|---|
| Source identity recorded, clean tree | Yes |
| Functional regressions | Passed |
| Unresolved critical defect that affects A7 | None known |
| Hosted CI on the exact commit | Passed |
| Packaging and installation | Passed |
| Coverage limits | Passed |
| Runtime and C interface stable | Yes, the C interface did not change |
| Limitations written down | Sections 2, 5, 6, 7 |
| Performance | Failed for `immediate` (native, C++) and for `adaptive:64` in the C++ program |

Why the failed limits do not block isolated A7 work: they concern CPU cost of two recording policies, not correct results. Studio records with `batch:16`, which meets its limits, and it does not contain the C++ program. A6 is not called fully qualified, and release and a change of the default engine stay blocked.

## 9. Honest notes

- During this campaign I overloaded the computer once: two large test runs at the same time with a full memory disk. WSL stopped answering and came back by itself. Those runs are invalid and are not used.
- I stopped two left-over Python processes that my own review helper had started.
- My test scripts for suites run in parallel returned success even when a test had failed. So my earlier statement that everything passed on commit `16723fc` was wrong. The scripts now return the real result, and every number in this report comes from runs after that repair.
- The repaired scripts showed five problems on `edbf85b`: one real defect in the product (a second Ctrl-C could leave a recording running that its caller never received, so every later recording was refused) and four checks that depended on machine speed. All five are corrected in `596588f`.
- I first called the replay failure on Python 3.10 and 3.11 a one-time stall. That was wrong: measuring coverage makes the preparation 3.1 to 3.9 seconds long, close to the default limit of 5 seconds. The test now sets its own limit; the product limit is unchanged.
- The first hosted run of `596588f` failed in one of 82 jobs. A test of mine ended a session by hand and forgot it only on its last line, so a failing assertion led to a second release of the same memory. The product releases it once. With forced timing the old test crashed 5 of 5 times and the corrected one never did (`logs/a68/hosted-596588f/double-free.txt`).
- OneDrive used two to three processor cores during the final benchmarks. I did not stop it. The load was recorded every minute (`perf/formal-596588f/winload.txt`).
- One hosted ARM64 run on `4e6ff22` did not report one of three planted data races. Its output had not been kept, so the cause is not established. The same control was reported in six other hosted ARM64 runs that I read back and in 120 of 120 local repeats on x86_64. `561eb89` keeps such output; the pass rule is unchanged (`logs/a68/hosted-4e6ff22/race-control/NOTE.txt`).
- Those local repeats, two and a half minutes of one low-priority process, ran while the main benchmark was running.
