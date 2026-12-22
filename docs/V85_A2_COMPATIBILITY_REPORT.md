# V8.5 stage A2: compatibility report

**An existing user sees no change.** The serial transport runs only when a program selects it.

## Compared with the start of the stage

`b0117b0` against `acdc1fa`, built with the same compiler. The qualified commit `0101ee1` has the same
`native/` and `pi/` content.

| Item | Result |
|---|---|
| `pi/`: all Python code and Studio | Identical. Git tree `ca5f1deb` |
| `libpulsebridge_capture.so` | Identical, SHA-256 `e949393c…` |
| `libpulsebridge_dataplane.so` | Identical, SHA-256 `e9f3e159…` |
| `setup.py`, `pyproject.toml`, `firmware/`, sources and headers of the capture engine and data plane | Identical |

## The runtime's C interface

| Item | Result |
|---|---|
| Functions | The same 14 |
| Struct sizes, codes, ABI version | Unchanged. Version 1 |
| Capability bits | `PB_RT_CAP_SERIAL` is now set. The [rules](V85_A1_C_ABI_SPECIFICATION.md#versioning) allow added bits |
| A valid serial config | `create` now accepts it. In A1 it returned `ENOTSUP` |
| Header | Comments only |
| A host compiled for A1 | Works. The struct layout test compares with the values of A1 |

Two behaviours of the program changed, both corrections: a signal ends a start at once, and
`--samples` output is no longer held back.

## By requirement

| Requirement | Evidence |
|---|---|
| Python stays the default, and nothing is routed to the native port | `pi/` unchanged; `test_the_python_package_does_not_use_the_runtime` |
| Capture format | Captures of serial sessions are verified by `CaptureReader` and hold the samples that were printed |
| Protocol 3 | The runtime works with the unchanged Python simulator; the unchanged Python transport works with the new device |
| Capture engine ABI 2, data plane ABI 1 | Libraries compared above |
| Firmware | Five profiles compiled on hosted runners |
| Installation without a compiler | Packaging tests; no wheel contains the runtime |
| Without Python | Hosted container job on x86-64 and ARM64, with the serial transport |

## Differences from the Python transport

| Subject | Python | Native |
|---|---|---|
| Profile `compat`, ASCII packets | Yes | No, `ENOTSUP` |
| Lost link | Reconnects with back-off | The session ends with `link_lost` |
| Port lock | Taken by pyserial | The same lock, so both cannot share a port |
| Port settings afterwards | Not restored | Not restored |
| Platforms | Linux, Windows, macOS | Linux |
