# V8.5 stage A1: defect register

Defects of the new runtime, all found before its first commit. Defects of existing components stay in
the [V8.5 register](V85_DEFECT_REGISTER.md). No defect of an existing component was found in A1.

| ID | Severity | Found by | Problem | Root cause | Correction | Regression evidence | Remaining | Disposition |
|---|---|---|---|---|---|---|---|---|
| A1-01 | Medium | Comparison with the Python SDK | The first sample had index 0. The Python SDK starts at 1, so captures of the two differed | The counter was read before it was increased | Index is taken after the increase; the header states the rule | `test_the_native_capture_is_a_python_capture` compares every payload | None | Closed |
| A1-02 | Medium | Program tests | An empty `--schedule` file started an unlimited closed-loop session | An empty schedule was the same as no schedule | It is a usage error, exit status 2 | Program tests in `tests/test_runtime_native.py` | None | Closed |
| A1-03 | Low | Program tests | `--events N` before `--workload NAME` was replaced by the workload's own count | Options were applied in the order given | An explicit value wins in any order | Program tests in `tests/test_runtime_native.py` | None | Closed |
| A1-04 | Low (performance) | Allocation counter in `runtime_check.cpp` | With a capture, the acquisition thread allocates 14 to 32 times after start. The budget is none | The existing engine lets its record buffer grow on demand | None in A1: it means changing the qualified engine. The count hardly depends on the number of samples; the check enforces an upper bound of 63 | "allocation budget" section of the check | The budget is met without a capture only | **Open, stage A3** |

## Limitations, not defects

- The program acts on a signal during start only when the start ends. `--timeout-ms` bounds that. It
  matters more for a real port, so stage A2 must decide it again. *Stage A2: a signal now ends the
  start at once.*
- A disk that hangs keeps a session in `finalizing`. `pb_rt_wait` can time out; nothing can end the
  write safely.

## Faults of the test tools

The controls found these. Each would have made a check look stronger than it was.

| Fault | Found by | Correction |
|---|---|---|
| The C consumer received an extra argument, so every planted defect looked detected | The unchanged copy, which must survive | The consumer gets its directory only |
| The planted address error was reported by UBSan, not by ASan | The positive control for each sanitizer | The size is hidden from the compiler, so ASan has to find it |
| On a slow hosted runner, the program under ASan filled the capture queue of 1,024 records and ended `incomplete`. The runtime was right | Hosted run 50784630079 | Queues that hold the whole session |
| The check "stop wins after the capture started" ran an unpaced session. When the host thread was held up, the capture queue filled, and the check failed on a correct `incomplete`. Reproduced in 24 of 24 runs on restricted CPUs; a probe showed `queue_limit` in 20 of 20 sessions and no other cause | The unchanged copy failed in hosted run 50784630079 | The acquisition thread is held right after the capture starts, so the stop always comes at that point. 24 of 24 runs pass on the same restricted CPUs |
| The same check had to win a race to test anything. On a starved CPU it often never did, and still passed | Its own printed count, on restricted CPUs | As above: no race is left |
| The check replaced `operator new`, which clang's TSan library also defines, so it did not link | Hosted run 50784630079, clang sanitizers | The linker wraps the operators, as it does the other injected calls |
| GCC 13 did not report the planted address error, probably because it removed the dead write | The same hosted run | The planted write is `volatile` |
| A planted defect that admits samples after a stop survived | Planted defects | New section "stop closes admission" |
| A planted missing size check survived | Planted defects | The C consumer now runs in that check |

## Older tests that failed during the stage A1 qualification

Three tests from before stage A1 failed while the machine was busy or slow. The code they test did
not change. Each assumed a time, and no threshold or product behaviour was changed to correct them.

| Test | Failure | Cause | Correction | Evidence |
|---|---|---|---|---|
| `WorkerDifferential.test_exchange_side_effects_match_python` | `Transport write timed out`, local gate | The scripted clock did not cover the write path, which kept a real 2 ms deadline | The scripted clock covers it | On a starved CPU: 13 of 16 runs failed before, 0 of 9 after |
| `test_a_rejected_record_ends_the_capture_and_acquisition_goes_on` | Nothing rejected, local gate; `queue_limit` when starved | The test could stop before the first sample, and its one-record queue could fill before the byte limit | It waits for the rejection, and only the byte limit can apply. It asserts one admitted record, since a writer that never ran discards it | On a starved CPU: 2 of 3 runs failed before, 0 of 4 after |
| `test_concurrent_producers_status_and_stop`, Python engine | `drain_timeout` with 501 of 8,078 records left, hosted ARM64 run 50784668690 | The test's own status thread competes with the writer for the interpreter lock. The same test took 30 to 41 s on that runner when it passed | The test allows 90 s instead of 20 s for the drain | The accounts were exact and the writer was running. **Not reproduced locally** (0.5 s with Python 3.14) |
