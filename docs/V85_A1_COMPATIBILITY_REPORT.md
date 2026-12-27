# V8.5 stage A1: compatibility report

**An existing user sees no change.** The runtime is an addition that nothing uses unless it is built
and called explicitly.

## Compared with the start of the stage

`61be333` against `8469c3d`, both built with the same compiler:

| Item | Result |
|---|---|
| `pi/` (all Python code and Studio) | Same Git tree, `ca5f1deba033…` |
| `libpulsebridge_capture.so` | Byte-identical, SHA-256 `e949393c03bc…` |
| `libpulsebridge_dataplane.so` | Byte-identical, SHA-256 `e9f3e1598937…` |
| `setup.py`, `pyproject.toml`, `firmware/`, capture and data plane sources and headers | Unchanged |

Later commits of the stage change only tools, tests and documentation.

## By requirement

| Requirement | Evidence |
|---|---|
| Python stays the default | `pi/` unchanged; `test_the_python_package_does_not_use_the_runtime` |
| Public Python APIs | `pi/` unchanged; full suite |
| Capture format | A runtime capture has the same header bytes as the Python encoder's, and `CaptureReader` verifies it: `test_the_native_capture_is_a_python_capture` |
| Protocol 3 | Decisions and samples match the Python code bit for bit on generated streams: `test_samples_and_decisions_match_python_bit_for_bit` |
| Capture engine ABI 2, data plane ABI 1 | Libraries byte-identical |
| Installation without a compiler | Packaging tests: the Python-only wheel builds as before, and no wheel contains the runtime |
| V8.3 and V8.4 captures | Hosted compatibility job ([hosted CI](V85_A1_HOSTED_CI_REPORT.md)) |
| No silent switch | The SDK has no reference to the runtime. A missing capability is `ENOTSUP` |

## Differences between the runtime and the Python worker

These matter to someone who compares the two. They are not regressions.

| Subject | Python worker | Runtime in A1 |
|---|---|---|
| Device | Serial port, simulator, replay | Synthetic only |
| Lost link | Reconnects with back-off | The session fails with `link_lost` |
| Capture engine | Python by default | Native engine only, chosen by using the runtime |
| Cancel while a capture is writing | Same rules D09 to D11 | Same |

## Platform

Linux on x86-64 and ARM64. The files need a C library at least as new as the build machine's. Other
systems keep the Python SDK. Struct sizes are defined for LP64 only.
