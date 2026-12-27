# V8.5 stage A2: test and sanitizer report

Local results from the development laptop (WSL2, g++ 15.2, Python 3.14). Hosted results are in the
[hosted CI report](V85_A2_HOSTED_CI_REPORT.md).

## Full regression suite

| | Stage A1 | Stage A2 |
|---|---|---|
| Tests | 1,403 | **1,419** |
| Failed | 0 | 0 |
| Skipped | 0 | 0 |

The difference is 15 tests in `tests/test_serial_native.py` and one new test in
`tests/test_runtime_native.py`. No test was removed. Tests that expected `ENOTSUP` for a serial
config now expect the serial transport. Ruff and Pyright are clean.

## What tests the serial transport

| Layer | Content |
|---|---|
| `tests/native/serial_check.cpp` | Sessions with the software device: faults, stop in every wait, injected system errors, ownership, renewal, 60 repeated sessions, allocations. Each section must leave no descriptor or thread |
| `tests/test_serial_native.py`, `DifferentialTests` | The same bytes through Python: seeds, splits, bit errors, acknowledgements |
| `SerialProgramTests` | The program: output, exit status, signals, captures, options |
| `DeviceProgramTests` | The software device against the existing Python transport |
| `tools/runtime_checks.py` | Planted defects and sanitizers |

## Results

| Check | Result |
|---|---|
| Planted defects, A1 set | 31 of 31 detected; the unchanged copy passes |
| Planted defects, A2 set | 29 of 29 detected; the unchanged copy passes |
| ASan with leak detection, UBSan: runtime, consumer, program, serial check, differential | Clean, 60 rounds |
| ASan: Python tests of the runtime and the serial transport | Clean |
| TSan: runtime, consumer, program, serial check, differential | Clean, 60 rounds |
| Sanitizer controls: address, undefined, thread | All reported |
| Differential | 10,000 seeds, no difference |

No sanitizer report is suppressed.

## Runs that failed or were stopped, kept

| Run | What happened |
|---|---|
| `a2/tools-1` | Planted defects, invalid: the unchanged copy exceeded its time limit on the busy machine |
| `a2/tools-2` | 27 of 30 detected. The three others are explained in the [control report](V85_A2_NEGATIVE_CONTROL_REPORT.md) |
| `a2/gate` | Full suite: 1 of 1,418 failed, an older test with a race ([A2-T7](V85_A2_DEFECT_REGISTER.md)). Corrected. `a2/gate-2` and `a2/gate-3` passed with 1,418 tests. `a2/gate-4`, `a2/gate-5` and `a2/gate-6` passed with 1,419; `a2/gate-6` is the run of the qualified source `0101ee1`. Hosted failures between them are in the [hosted CI report](V85_A2_HOSTED_CI_REPORT.md) |
| `a2/gate-pre-stopped` | Full suite, stopped to correct a benchmark source (A2-T5) |
| `a2/measure/m1*` | Measurement stopped because of defect A2-02 |

## Limits

- Every device was software. See the [pseudo-terminal report](V85_A2_PSEUDOTERMINAL_QUALIFICATION.md).
- Clang is not installed locally, so every clang result is hosted.
- TSan does not run the Python tests.
- No independent review took place.

## Reproduce

```bash
PB_TEST_REQUIRE_NATIVE=1 python -m unittest tests.test_runtime_native tests.test_serial_native
PB_TEST_SERIAL_SEEDS=10000 python -m unittest tests.test_serial_native.DifferentialTests
python tools/runtime_checks.py --only serial-defects --out out/serial-defects
python tools/runtime_checks.py --only defects --out out/defects
python tools/runtime_checks.py --only sanitizers --out out/sanitizers
```
