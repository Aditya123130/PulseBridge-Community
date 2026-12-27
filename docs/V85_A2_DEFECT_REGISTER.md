# V8.5 stage A2: defect register

Older defects stay in the [V8.5 register](V85_DEFECT_REGISTER.md) and the
[A1 register](V85_A1_DEFECT_REGISTER.md).

## Product

| ID | Severity | Component | Reproduction | Root cause | Correction | Regression evidence | Remaining | Disposition |
|---|---|---|---|---|---|---|---|---|
| A2-01 | Medium | Program | SIGTERM while the runtime waits for a device | Known limit of A1: the main thread collected signals only after the start | A thread collects the signals | `SerialProgramTests`; measured in the [baseline](V85_A2_PERFORMANCE_BASELINE.md) | None | Closed |
| A2-02 | Medium | Program | `--samples --periodic 10000000000` into a pipe prints nothing for about two minutes | Present since A1: output stayed in the C library's buffer until 4 KB were full | The program flushes whenever it has taken all queued samples | `test_samples_of_a_slow_session_are_not_held_back` | None | Closed |

A2-02 was found when the first baseline run stood still. That run was stopped and is kept as `m1`; it
had written no result.

## Test tools

| ID | Problem | Found by | Correction |
|---|---|---|---|
| A2-T1 | The fault generator never made an older sequence number, so one rule was not compared with Python | The test counts every kind of fault and requires all | New fault `--old-sequence-every` |
| A2-T2 | The software device restarted its sample series at each handshake, unlike the firmware | Comparison with `pi/simulator.py` | Same rule as the firmware |
| A2-T3 | A test opened a pseudo-terminal without `O_NOCTTY`; as a session leader it got it as its controlling terminal and was killed at the hangup | Unchanged copy of the planted defects | The test passes `O_NOCTTY`, as the product does |
| A2-T4 | Peak memory of short programs was that of the measuring Python process | Implausible value: 28 MB for every program | Read from `/proc` of the program itself |
| A2-T5 | `tests/native/runtime_bench.cpp` did not compile after the transport interface changed. The local suite does not build it | Repeating the A1 baseline | Call corrected. All tool modes run in the hosted checks |
| A2-T6 | The waiting script for hosted runs had no time limit | Stage A1 | [Reconciliation](V85_A1_FINAL_CI_RECONCILIATION.md) |
| A2-T7 | An older test of the fault replay gave a worker 10 ms to reach a point and failed once on a busy machine: `test_failed_context_entry_cancels_owned_worker_without_waiting_for_io` | Full suite, run `a2/gate` | The deadline now passes only when the worker is there. With a worker delayed by 50 ms the old test fails 3 of 3 times, the new one passes; 40 more runs pass. No assertion changed |
| A2-T8 | The hosted check of the baseline tool failed: it needs the packaged data plane library, which that job did not build. Hidden locally, where the library is installed | Hosted run 50853879656 | The job builds it first. Reproduced and corrected in a clean export |
| A2-T9 | The differential test failed for seeds 1612 and 3327 on two hosted runners. They stalled beyond the reply timeout just before the device hung up, so the next request could not be written. The transport reported `link_lost`, `EIO`, which is right; the comparison knew only a lost reply | Hosted run 50856436764 | The replay lets the Python write fail in the same place, and only at the end of a session. With a simulated stall the old test fails in 29 of 400 sessions, both seeds included, and the new one in none. New test `test_a_request_that_cannot_be_written` |
| A2-T10 | `test_sessions_with_the_software_device` required at least one stale reply. It came only from a repeated reply read later than the reply itself: in the same read it is passed over, as in Python. A slow hosted runner read both together every time and counted 0 | Hosted run 50865603673, g++ engine job | 23 local runs under load counted 18 to 182. The device now also sends 300 old replies before their request's reply, so the count is at least 300 whatever the timing, and at most 300 + 375 |
| A2-T11 | Under clang++ with ASan, the check that a failed open keeps no descriptor found a different count once, and `serial_check` stopped. The cause is not established; the open code closes its descriptor on every path, and TSan and the g++ targets passed | Hosted run 50865583361, clang++ sanitizer job | The check counts all descriptors of the process. It now waits up to 2 s for a difference to go, and lists the descriptors when it lasts. A lasting leak still fails. It did not recur in the hosted runs of `6da1a19` and `0101ee1`; the cause is not established. **Open** |
| A2-T12 | `test_client_keeps_a_blocked_native_writer_until_it_ends` (stage A1, unchanged) found no `pb-capture` writer thread once, on Python 3.10 under coverage. The capture library is byte-identical to stage A1 | Hosted run 50865603673, Python 3.10 job | Not reproduced in 48 local runs under load and one run of the class. The cause is not established. The assertion now reports the start error, so a repeat can be diagnosed. It did not recur in the hosted runs of `6da1a19` and `0101ee1`. **Open**, not corrected |
| A2-T13 | The planted capture defect "file limit ignores control records" (stage A1 check, engine unchanged) went undetected once. Its test offered records as fast as it could; when the limit failed the capture, records still queued were discarded, as specified, and the file stayed within its budget | Hosted run 50950730555, native-sanitizers job | Locally the defect went undetected in 10 of 40 runs under load. The test now lets each record reach the writer before offering the next. Afterwards: detected 40 of 40, and the unchanged engine passes in all 7 engine classes. Hosted: detected on `0101ee1`. **Closed** |

## Carried

| ID | Status |
|---|---|
| V85-D13, burst timing | Producer part done: at most 0.15 % late in 15 idle runs, limit 1 %. **Open** for the repeated study, stage A8 ([report](V85_A2_D13_BURST_TIMING_REPORT.md)) |
| V85-D22, median latency of batching | Accepted by the owner until stage A4. The batching policy did not change |
| A2-F1, capture cost with `immediate` | **Open, stage A4.** In the closed loop over a pseudo-terminal the default policy of the runtime adds 52 % process CPU (bound), above the limit of 30 %. `batch` adds 15 %. Medium. No correction in this stage, because the batching policy must not change before A4 ([baseline](V85_A2_PERFORMANCE_BASELINE.md#cost-of-a-capture)) |
| A1-04, allocations with a capture | Stage A3. The transport adds none ([report](V85_A2_RESOURCE_AND_ALLOCATION_REPORT.md)) |

## Limitations, not defects

- No reconnection, as decided for this stage.
- The previous line settings of the port are not restored.
- Bytes after an accepted reply in the same read are not counted; the rule of the Python transport.
- A disk that hangs still keeps a session in `finalizing`, as in A1.
