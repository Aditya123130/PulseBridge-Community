# V8.5 compatibility matrix

What V8.5 keeps compatible with V8.4 (4898118, `v8.4.0`) and earlier releases, and how each
row was checked. "Hosted" means a GitHub Actions run on the V8.5 branch; see the
[hosted CI report](V85_HOSTED_CI_REPORT.md).

## Interfaces

| Interface | V8.4 | V8.5 | Change | Checked by |
|---|---|---|---|---|
| Wire protocol | version 3 | version 3 | None: `pi/protocol.py` is byte-identical to V8.4 | `git diff 4898118 -- pi/protocol.py` is empty; protocol suites on 3.10–3.14 |
| Capture file format | `pulsebridge.capture` version 1 | version 1 | None: `pi/capture_format.py` is byte-identical | Golden fixture `tests/fixtures/capture-v1-golden.jsonl` (from V8.3) verifies byte for byte; cross-version check below |
| Replay | — | — | None: `pi/replay*.py` are byte-identical | Replay suites |
| Capture engine ABI (`libpulsebridge_capture.so`) | `PB_ABI_VERSION` 2 | 2 | Additive. Four new functions (`pb_engine_set_wake`, `pb_engine_wake_stats`, `pb_engine_set_timing`, `pb_engine_stage_stats`), each with a size-checked struct. No existing function or struct changed | The loader checks the ABI version, struct sizes and every symbol before use. A library without the new functions is reported `incompatible`: `auto` then selects the Python engine, and an explicit `native` request fails before anything is captured |
| Data plane ABI (`libpulsebridge_dataplane.so`) | — (new in V8.5) | `PB_DP_ABI_VERSION` 1 | New, optional library | `unsupported_platform`, `not_installed`, `load_failed` and `incompatible` are reported, with the Python data plane used instead |
| Python API (`pulsebridge` package) | 8.4.0 | 8.4.0 (version not yet changed) | Additive only. New `CaptureConfig` fields: `wake_policy` (default batches of 16, see [Defaults](#defaults)), `stage_timing=True` (timing only, no change to what is written) | Full suite, including every V8.4 test unchanged |
| CLI (`pulsebridge`) | — | — | No command, argument or exit code removed or changed. `capture record --engine` exists in both. One documentation clarification (V85-D17) | CLI suites; cross-version check below |
| Studio HTTP API | — | — | Additive: `software` in the status response, and the Performance view | `test_studio_broker`, browser suite |

The software version string is still `8.4.0` (`pi/version.py`). Changing it to a V8.5
development identity is an open owner decision. Until then, built packages and capture
headers say `8.4.0`.

Stage A5 adds, and changes nothing that existed: `pb_engine_progress` (capture ABI still 2), `pb_rt_observe` (runtime ABI
still 1; `pb_runtime.h` now includes `pb_capture.h`), `CaptureHandle.progress()`, and the key `observation` in the runtime's
JSON summary. See the [A5 closure report](V85_A5_CLOSURE_REPORT.md#6-compatibility).

## Capture files between versions

Each version must read every file the other writes as complete and intact, and count the
same records.

| Writer | Reader | Result | Evidence |
|---|---|---|---|
| V8.5, Python engine | V8.4 and V8.5 | complete, intact, 2,000 records, counts agree | Local, `tools/capture_compatibility.py`, 2026-12-20 |
| V8.5, native engine | V8.4 and V8.5 | complete, intact, 2,000 records, counts agree | Same run |
| V8.4 (4898118) | V8.4 and V8.5 | complete, intact, 1,993 records, counts agree | Same run. The 1,993 is the V8.4 writer's own count (V85-D17) |
| 8.3.0 (`v8.3.0-community`) and the candidate | each other | hosted job `compatibility` in software qualification | Run on the frozen candidate |

The V8.4 ↔ V8.5 check uses the same tool as the hosted job. Both versions report 8.4.0, so
the tool would refuse the pair as "the same version twice". Each CLI was therefore wrapped
to tag its version string with its commit (`8.4.0 @4898118`, `8.4.0 @b9a3b6f`). Only
`--version` is changed; `record` and `verify` run each tree's own code. The script is kept
with the evidence (`m14-compat/`).

## Python versions and platforms

| | Python engine | Native capture engine | Native data plane | Checked by |
|---|---|---|---|---|
| Linux x86-64, Python 3.10–3.14 | yes | yes (g++ or clang++, C++20) | yes | Hosted `verify` on 3.10–3.14; `native-capture` 3.10/g++ and 3.14/clang++; development checks on 3.10 and 3.14 |
| Linux ARM64 | yes | yes | yes | Hosted `arm64` and `arm64-native` jobs and ARM64 wheel build, on native ARM64 runners, manual dispatch. No Raspberry Pi run ([deferred](V85_DEFERRED_QUALIFICATION_HANDOFF.md)) |
| macOS, Windows | yes | no: `unsupported_platform` | no: `unsupported_platform` | Loader tests of the reported reason. Not run on those systems |
| Python 3.9 and older | not supported (`requires-python >=3.10`, as in V8.4) | | | |

Nothing selects an engine silently. The selected engine, and the reason a native engine was
not used, are in the capture status, `capture engines` and Studio.

## Defaults

V8.5 changes one default, by owner decision (2026-12-24, stage A4):
- the writer of both engines wakes for batches of 16 records instead of for each record. A record
  waits at most 2 ms (native engine) or 10 ms (Python engine) for its batch, so it may reach the
  operating system that much later than in V8.4, and a crash of the process can lose that much more
  unflushed data. Record order, file format, accounting, limits, sync and footer rules are
  unchanged. `wake_policy='immediate'` restores the V8.4 timing. Files of either kind are read by
  the same readers. Evidence: [architecture selection](V85_A4_ARCHITECTURE_SELECTION.md);
- a C program that never calls `pb_engine_set_wake` gets the same default. Structures, symbols
  and `PB_ABI_VERSION` are unchanged. To keep one wake per record, set `PB_WAKE_IMMEDIATE`;
- `wake_policy='batch'` without a size on the Python engine now means 16 records (64 in earlier,
  unpublished V8.5 commits). `adaptive` keeps its maximum of 64 there;
- queue limits (1,024 records, 8 MiB) and the flush interval are unchanged.

Stage timing is on by default. It adds counters, not records. Its cost is measured in the
[performance comparison report](V85_PERFORMANCE_COMPARISON_REPORT.md).
