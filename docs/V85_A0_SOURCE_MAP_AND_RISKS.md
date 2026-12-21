# V8.5 A0: source map, risk register and stage estimates

Taken from the tree of `de2de73`. Line counts are physical lines.

## Source identity

| Item | Value |
|---|---|
| Published V8.4 source | 636ee76; `origin/main` 4898118 differs from it in documentation only |
| Base of this branch | 4898118, linear history, no merge commit |
| Qualified checkpoint | 13ec681 (all hosted gates passed there) |
| O2 confirmatory run | 67c455f |
| Open pull requests | #19 only (046a80b, base `main`, "qualification only"). Not an ancestor of this branch |

## What runs where

| Layer | Source | Lines | Language | Stage that changes it |
|---|---|---|---|---|
| Serial port, handshake, request loop, recovery | `pi/transport.py`, `pi/adapters.py` | 959 | Python | A1, A2 (native counterpart) |
| Protocol 3 reference parser | `pi/protocol.py` | 190 | Python | None: it is the oracle |
| Reference analysis | `pi/engine.py` | 330 | Python | None: it is the oracle |
| Native parser, CRC, identity rules, windows | `native/dataplane.cpp`, `native/pb_dataplane.h` | 505 | C++20 | Reused by A1; A3 |
| Binding and selection of the native data plane | `pi/_dataplane_native.py`, `pi/dataplane_selection.py` | 339 | Python | A6 |
| Session, sample handoff, telemetry | `pi/session.py`, `pi/observability.py` | 1,085 | Python | A5, A6 |
| Capture engine, Python | `pi/capture.py`, `pi/capture_models.py`, `pi/capture_format.py` | 1,314 | Python | A4 |
| Capture engine, native | `native/capture_engine.cpp`, `native/pb_capture.h`, `native/json.h`, `native/sha256.h` | 1,239 | C++20 | Reused by A1; A4 |
| Binding and selection of the native capture | `pi/_capture_native.py`, `pi/capture_selection.py` | 364 | Python | A6 |
| Replay | `pi/replay*.py` | 588 | Python | A6 |
| Studio | `pi/studio*.py`, `pi/static/` | 1,420 (Python part) | Python, JavaScript | A7 |
| Native build | `native/build.py`, `setup.py` | — | Python | A1 (a library and an executable) |
| Firmware | `firmware/PulseBridgeESP32` | — | C++ | None in V8.5 |

**Not present today:** a native transport, a native lifecycle, a native executable, a C++ SDK, and a
way to start a capture without Python writing the file header.

Lines by kind: production Python 10,980, production C++ 1,744 (plus 82 for the build script and 1,326
for the Studio page), fuzz targets 327, tests 19,178, tools 3,786.

## Interfaces that must not break

| Interface | Version | Guard |
|---|---|---|
| Protocol 3 wire format | 3 | Differential tests, fuzzing, firmware compile profiles |
| Capture file format | V8.4 | `tools/capture_compatibility.py`, both directions |
| Capture C ABI | 2, with additive functions | `pb_abi_matches`, symbol tests |
| Data plane C ABI | 1 | `pb_dp_abi_matches` |
| Public Python API and CLI | [compatibility matrix](V85_COMPATIBILITY_MATRIX.md) | Contract tests |

## Risk register

| # | Risk | Likelihood | Effect | Response |
|---|---|---|---|---|
| R1 | The native transport drifts from the Python handshake and recovery rules | High | Lost sessions on real devices | Run both against the same scripted PTY device and compare. Python stays the default |
| R2 | The Python capture screen passes by only 0.21 points | High | It may fail on another host or after a change | Report it as provisional. The dedicated-host run decides |
| R3 | Latency results from one shared machine do not hold elsewhere (V85-D18 p99, V85-D22 p50) | Medium | A latency cost ships unnoticed | D18 passed a rule declared before the run; the owner accepted D22 until stage A4; dedicated-host qualification stays deferred |
| R4 | Performance is measured on a shared WSL2 laptop | High | Wrong conclusions from noise | Paired, interleaved runs; load recorded; formal result deferred |
| R5 | Earlier memory errors and one old ext4 error on this laptop | Medium | Corrupt evidence or source | Stop conditions, health snapshots, hosted reproduction |
| R6 | No physical ESP32 test before A9 | Certain | USB and driver behaviour is untested | Deferred gate, disclosed. A PTY is not hardware |
| R7 | Two lifecycles, Python and native, diverge | Medium | Different terminal states for the same events | One state table, one contract test suite run against both |
| R8 | Scope of A1 to A9 for a single maintainer | High | Unfinished stages | Stage gates. The hybrid runtime stays shippable at each one |
| R9 | A push goes out with a gate that was not run locally (V85-D16, V85-D20) | Medium | Red CI hides other failures | ruff, pyright, full suite and committed-tree integrity before each push |
| R10 | Tests that depend on scheduling (V85-D09, D12, D19, D21) | High | False failures, or real ones dismissed as noise | Failures must print the engine's recorded cause. No retry-until-green |

## Stage estimates

Relative size only. The plan's own range is 11 to 20 weeks after this checkpoint, "revise after
feasibility audit". No stage has been measured, so this record does not turn sizes into dates.

| Stage | Size | Main new work | What could enlarge it |
|---|---|---|---|
| A1 | Large | Runtime library, executable, lifecycle, canonical header in C++ | Reproducing the header byte for byte |
| A2 | Large | Serial ingress, handshake, recovery | R1 |
| A3 | Small to medium | Budget measurements; buffer pools probably rejected | A measured need for a pool |
| A4 | Small | Mostly done by M08 and M09; re-measure on the runtime | V85-D22 |
| A5 | Medium | T0 to T5 joined per record; E1 repeated | — |
| A6 | Large | C++ SDK, native CLI, standalone bundle, ARM64 | Packaging on old glibc |
| A7 | Large | Studio workspaces, overhead benchmark, Firefox | Accessibility findings |
| A8 | Medium | Qualification matrix | Hosted-only failures |
| A9 | Small | Reports and owner decision | — |
