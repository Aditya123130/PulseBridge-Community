# V8.5 stage A1: test and sanitizer report

Local results from the development laptop (WSL2, g++ 15.2, Python 3.14). Hosted results are in the
[hosted CI report](V85_A1_HOSTED_CI_REPORT.md).

## Full regression suite

| | Baseline, stage A0 | Stage A1 |
|---|---|---|
| Tests | 1,369 | **1,403** |
| Failed | 0 | 0 |
| Skipped | 0 | 0 |

The difference is the 34 tests of `tests/test_runtime_native.py`. No existing test was removed. One
was extended: the source archive test now covers every native file and builds the runtime from the
archive. Three were corrected because they assumed a fast machine
([register](V85_A1_DEFECT_REGISTER.md)): two of them failed in one local run while the machine was busy,
and the run after the correction passed. Ruff and Pyright are clean.

## What tests the runtime

| Layer | Content |
|---|---|
| `tests/native/runtime_consumer.c` | C11 host, built by a C compiler with `-Wpedantic -Werror`: every function, state errors, sizes, versions, two threads |
| `tests/native/runtime_check.cpp` | 12 sections with fault injection. Each section must leave no allocation, descriptor or thread |
| `tests/test_runtime_native.py` | Conformance with Python, file format, program, signals, build reproducibility |
| `tools/runtime_lifecycle_model.py` | Every interleaving of small instances: 371 and 5,450 states, 9 rules, 11 planted rule changes, all found |
| `tools/runtime_checks.py --only defects` | 31 planted source defects and an unchanged copy that must pass |
| `tools/runtime_checks.py --only sanitizers` | ASan with leak detection, UBSan, TSan, each with a planted fault that it must report |

## Coverage of the owner's list

| Subject | Where |
|---|---|
| Lifecycle transitions, repeated lifecycles | Check, consumer, model, Python tests |
| Invalid configuration | Python tests: each field at and beyond its limits |
| C ABI compatibility | Consumer, layout comparison, exported symbols |
| Resource ownership, partial start failure | Each allocation, `eventfd`, `open` and thread creation made to fail in turn |
| Error propagation | Reason, errno and exit status for each failure |
| Cancellation and shutdown | Stop and cancel in every state; blocked disk; second signal |
| Concurrent operation | Nine host threads on one runtime; 60 rounds, also under TSan |
| Standalone execution | Program tests; container without Python (hosted) |
| Existing engines | Full suite; byte-identical libraries |

## Results

| Check | Result |
|---|---|
| Planted defects | 31 of 31 detected; the unchanged copy passes |
| ASan + UBSan: check, consumer, program, Python tests | Clean |
| TSan: check, consumer, program | Clean |
| Sanitizer controls: address, undefined, thread | All reported |
| Starved CPU: the check 24 times, four at once on one or two CPUs with two busy loops | 24 of 24 pass |
| Starved CPU: the Python tests 4 times | 4 of 4 pass |

No sanitizer report is suppressed.

## Limits

- Python tests run against the ASan build with GCC only. The clang build links its own copy of ASan
  into the program, so these tests do not run there. The check, consumer and program do.
- TSan does not run the Python tests.
- The model covers small instances. It is not a proof.
- Clang is not installed locally, so every clang result is hosted.
- No independent review took place.

## Reproduce

```bash
PB_TEST_REQUIRE_NATIVE=1 python -m unittest tests.test_runtime_native
python tools/runtime_checks.py --only defects --out out/defects
python tools/runtime_checks.py --only sanitizers --out out/sanitizers
python tools/runtime_lifecycle_model.py
```
