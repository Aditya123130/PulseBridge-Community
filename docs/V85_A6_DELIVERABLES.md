# V8.5 stage A6: deliverables, packages, platforms and limits

Added on 2026-12-27, after the stage was closed. It says where each required document is and what the
sealed A6 evidence proves. No test was run again for it. Paths that start with `A6/` are in the
evidence folder, not in this repository.

## Source and evidence

| Item | Identity |
|---|---|
| Base (accepted A5) | `e568d606de36d361c949418f64eda9e63eb040ae` |
| Commit of the complete local verification | `596588f` |
| Commit of the hosted verification | `561eb895cc6dc1b1de2282e7537bd7cce743c586`, tree `625a40f4a62cd12d7c137a9ea9d8cecc254ffedc` |
| Product code between the two (`pi/`, `native/`) | Identical |
| Evidence list | `A6/SHA256SUMS` |

The commits after `561eb895` on this branch change documents and one test from stage A3. The hosted
checks of the current commit are listed in the pull request.

## Where each document is

| Deliverable | Place |
|---|---|
| Closure record | [V85_A6_CLOSURE_RECORD.md](V85_A6_CLOSURE_RECORD.md) |
| Requirements traceability | [V85_A6_REQUIREMENTS_TRACEABILITY.csv](https://github.com/Aditya123130/PulseBridge-Community/blob/development/v8.5-a6-native-first/docs/V85_A6_REQUIREMENTS_TRACEABILITY.csv) |
| C ABI contract, with ownership and threads | [V85_A1_C_ABI_SPECIFICATION.md](V85_A1_C_ABI_SPECIFICATION.md) (version 1; the A6 additions are marked) |
| C++ SDK, ownership and lifetime | [V85_A6_CPP_SDK.md](V85_A6_CPP_SDK.md) |
| Native engine in Python | [V85_A6_PYTHON_NATIVE_ENGINE.md](V85_A6_PYTHON_NATIVE_ENGINE.md) |
| Native command line program | [V85_A1_STANDALONE_RUNTIME_GUIDE.md](V85_A1_STANDALONE_RUNTIME_GUIDE.md); `pulsebridge-runtime --help` lists every option |
| Packages, platforms, compatibility, limits, open gates | This file |

In the traceability file 87 of 101 rows are PASS, 10 PARTIAL, 2 DEFERRED, 1 FAILED (CPU cost of
recording) and 1 NOT RUN (physical devices). On 2026-12-27 a script checked each row: every named
evidence file is there and matches its checksum, and every named test is in the source of `561eb895`.
That shows that the evidence exists. It is not a new run and not a human review.

## Packages

| Package | Native engines | Built and checked | Result |
|---|---|---|---|
| Pure wheel `py3-none-any` | None; the Python engine | Local, hosted x86-64 and ARM64 | PASS |
| Local wheel `linux_x86_64` | Capture, data plane, runtime, program, C and C++ headers | Local. Needs glibc 2.38, because it was built on that computer | PASS |
| Portable wheel `manylinux_2_28_x86_64` | The same | Hosted, job "Distribution on x86_64" | PASS |
| Portable wheel `manylinux_2_28_aarch64` | The same | Hosted, job "Distribution on aarch64" | PASS |
| Source archive | Sources; the native part is optional | Local and hosted | PASS |
| SDK directory (`native/build.py --sdk`) | Library, headers, program, `pkg-config` file | Local and hosted (`sdk-defects` jobs) | PASS |
| Release staging and build provenance | | Switched off by input | NOT RUN |
| PyPI, GitHub release | | Not authorized | NOT RUN |

Local steps: inspect, install, use, uninstall, install again, uninstall, all without a compiler, for
the native and the pure wheel; 18 of 18 passed (`A6/logs/a68/pkg-596588f`). Hosted:
[software qualification](https://github.com/Aditya123130/PulseBridge-Community/actions/runs/51868490926).

## Platforms

| Platform | Python engine | Native engine | Evidence |
|---|---|---|---|
| Linux x86-64 | Supported | Supported, opt-in | Local (WSL2) and hosted |
| Linux ARM64 | Supported | Supported, opt-in | Hosted machines only. No Raspberry Pi was used |
| Windows, macOS | Pure Python; no check of A6 covers it | **Not implemented.** An explicit request fails with `unsupported_platform` | None |
| ESP32 boards | | | Five firmware builds compile. No physical test |

## Compatibility

| Item | State |
|---|---|
| Runtime C ABI | Version 1. Five functions and two capability bits were added; no structure or meaning changed |
| Capture ABI, data plane ABI | Versions 2 and 1, unchanged |
| Protocol 3 and the recording format | Unchanged. Files between 8.3.0 and `561eb895` were read in both directions (hosted job "Capture files between 8.3.0 and this commit") |
| Python API | The older tests pass on Python 3.10 to 3.14, with and without native libraries |
| Default engine | Unchanged: Python |

## Known limits

- CPU cost of recording above the 30 % limit: native engine with `immediate` (+31.0 %), C++ program with
  `immediate` (+48.8 %) and with `adaptive:64` (upper end 30.6 %). **FAILED.** The closure record has all
  numbers. They come from WSL2 and are exploratory by the plan.
- Python 3.10: several Ctrl-C within microseconds can meet a defect of the interpreter.
- A C++ session must be ended with `close()` before it is destroyed if other threads use it.
- Native reader, verification, replay and automatic reconnect: **DEFERRED** to V8.6.
- No planted defect delivers a queued sample twice or in the wrong order; only ordinary tests cover this.
- A small growth of memory with the Python engine is not fully explained.

## Open gates

| Gate | State |
|---|---|
| ESP32 boards, Raspberry Pi, power loss | DEFERRED until after V8.6 by the owner's policy, not waived |
| Measurements on a dedicated computer | DEFERRED |
| Endurance E1 (one hour, slope below 1 MiB/h) | PASS on commit `32e5316`, not repeated on the final commit (`A6/closure/MEMORY.md`). The hosted E1 job was switched off by input |
| Endurance E2 (6 h), E3 (24 h) | DEFERRED |
| Independent human review | NOT DONE. All reviews were made by AI |
| Release, tag, PyPI, change of the default engine | Need the owner's approval |
