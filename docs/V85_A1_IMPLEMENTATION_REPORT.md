# V8.5 stage A1: implementation report

Stage A1 adds a native runtime that runs a session without Python. It changes nothing that V8.4 or
the V8.5 packages ship. The decision is in the [gate decision](V85_A1_FINAL_GATE_DECISION.md).

## Source identity

| | Commit |
|---|---|
| Start | `61be33360e2b1a1bef4361874980c567a3ff179a` |
| Runtime, tests, hosted jobs | `a37188cf67985718a9ea6da59d9e15db02aa3269` |
| Corrections to tests and test tools: **the qualified source** | `8469c3d9fe680feaab54faf8a574298348253267` |
| Documentation | The commit after it; no code changes |

## Scope

| Requirement | Delivered |
|---|---|
| A1.1 Architecture | 21 files in `native/runtime/`, one responsibility each ([architecture](V85_A1_RUNTIME_ARCHITECTURE.md)) |
| A1.2 Lifecycle | Five states, four outcomes, 12 reasons; legal and illegal calls defined for each state ([lifecycle](V85_A1_RUNTIME_LIFECYCLE_SPEC.md)) |
| A1.3 C interface | `native/pb_runtime.h`, 14 functions, version 1 ([ABI](V85_A1_C_ABI_SPECIFICATION.md)) |
| A1.4 Standalone execution | `pulsebridge-runtime`, four workloads, schedules, link faults, captures ([guide](V85_A1_STANDALONE_RUNTIME_GUIDE.md)) |
| A1.5 Compatibility | No change in `pi/`, the packaged libraries or the file format ([compatibility](V85_A1_COMPATIBILITY_REPORT.md)) |

## Files

| Area | Change |
|---|---|
| `native/pb_runtime.h`, `native/runtime/` | New |
| `native/build.py` | New option `--runtime --out DIR`. The commands of the two packaged libraries are unchanged |
| `tests/native/runtime_check.cpp`, `runtime_consumer.c`, `runtime_bench.cpp` | New |
| `tests/test_runtime_native.py`, `tests/runtime_native_fixture.py` | New, 34 tests |
| `tests/test_capture_packaging.py` | The source archive must carry every native file and build the runtime; wheels must not contain it |
| `tools/runtime_lifecycle_model.py`, `runtime_checks.py`, `runtime_baseline.py` | New |
| `MANIFEST.in` | Adds `*.c` under `tests/` |
| `.github/workflows/v85-development.yml` | New job `runtime`: tests, defects and sanitizers, each on three targets |
| `pi/`, `firmware/`, `setup.py`, `dataplane.cpp`, `capture_engine.cpp`, their headers | **Not changed** |

## Decisions made during the work

- Functions beyond the ADR's sketch: `config_init`, `metrics`, `events`, `name`,
  `software_version`. They are additions, and no approved function changed its meaning.
- The runtime is not in any package. Packaging it is stage A6.
- The runtime uses the capture engine's sources directly, so there is one engine to qualify.
- After three silent requests the link is lost, as in the Python transport. Reconnecting is left to
  stages A2 and A5.

## Not done in A1

The list with stages is in the [architecture](V85_A1_RUNTIME_ARCHITECTURE.md#what-a1-leaves-to-later-stages).
Most important: **the runtime cannot talk to a real device yet.**
