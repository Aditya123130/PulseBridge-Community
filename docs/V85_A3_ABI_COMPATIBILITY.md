# V8.5 stage A3: interface and format compatibility

| Interface | A3 change | Evidence |
|---|---|---|
| Runtime C ABI, 14 functions (`native/pb_runtime.h`) | None: header unchanged against `0101ee1` | `git diff 0101ee1 -- native/pb_runtime.h` empty; C consumer (`tests/native/runtime_consumer.c`) built and run in every planted-defect and sanitizer run; `ABITests` |
| Capture engine C ABI (`native/pb_capture.h`) | None: header unchanged | `git diff 0101ee1 -- native/pb_capture.h` empty; Python adapter compares struct sizes (planted defect *struct sizes not compared* detected) |
| Capture file format | None. The encoder writes through a different output type; with room it emits the same bytes | `test_both_engines_write_the_same_bytes`, `DifferentialTests`, `test_replay_is_the_same_for_both_engines` (Python and native engines, every wake policy) |
| Capture results | One timing difference: a shortage of memory for the queue buffers now fails **start** (`ENOMEM`) instead of failing the capture later with `BYTE_LIMIT` ([architecture](V85_A3_ALLOCATION_ARCHITECTURE.md)) | `start_failures` |
| Protocol 3 | None | Serial differential against the Python transport; firmware unchanged |
| Python default engine and fallback | None: `auto` and the default are unchanged; nothing routes Python users to the native runtime | `SelectionTests`, *native failure hidden by fallback* detected |
| Standalone C++20 runtime | Uses the changed engine; options unchanged | Runtime and serial suites, container job without Python (hosted) |
| Default wake policies | Unchanged in the runtime and in Python | No change to `pi/` or the runtime options |
| Build requirement of the default Python installation | None added: no compiler is needed for the Python engine | Python-only hosted jobs |
| Firmware, Raspberry Pi ARM64 | No firmware change; ARM64 builds and full regression in hosted CI | [Hosted CI](V85_A3_HOSTED_CI_RECONCILIATION.md) |

`native/json.h` is internal to the native sources (not installed, not part of an ABI). Its helpers became templates;
with `std::string` their output is unchanged (all existing callers: capture sink, runtime and fixture programs).
