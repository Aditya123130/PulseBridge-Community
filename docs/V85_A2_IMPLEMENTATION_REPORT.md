# V8.5 stage A2: implementation report

The standalone runtime can now run a session with a Protocol 3 device on a Linux serial port. The
decision is in the [gate decision](V85_A2_FINAL_GATE_DECISION.md).

## Source identity

| | Commit |
|---|---|
| Start | `b0117b04cac776004cf08fac39d5a23e6fd180fb` |
| Implementation | `acdc1fa7502977d205571a37aa059c110745bcca` |
| Correction of one hosted check, no product or test change | `e10ae26cf12c55c4cb580b19618bf8a06fe4f554` |
| Test corrections A2-T9 | `8a3d456e8d951148b850a6e2455b42dd37a2d51c` |
| Test corrections A2-T10 to A2-T12 | `6da1a19c27c14c5d7a3de1e8f86a5b2c9537ca7a` |
| Test correction A2-T13: **the qualified source** | `0101ee19fe633ec6be3ee6721d4a1deadea69162` |
| Documentation | The commit after it; no code changes |

## Scope

| Requirement | Delivered |
|---|---|
| A2.1 Transport | `native/runtime/serial_transport.cpp` ([configuration](V85_A2_SERIAL_CONFIGURATION_SPEC.md)) |
| A2.2 Ownership and lifecycle | [Lifecycle](V85_A2_TRANSPORT_LIFECYCLE_SPEC.md) |
| A2.3 Protocol ingress | [Ingress](V85_A2_NATIVE_PROTOCOL_INGRESS_REPORT.md) |
| A2.4 Runtime integration | `--port`, `--baud`, `--board`, `--device-seed`; `PB_RT_TRANSPORT_SERIAL` in C ([guide](V85_A2_NATIVE_SERIAL_USER_GUIDE.md)) |
| A2.5, A2.6 Cancellation, errors | [Contract](V85_A2_ERROR_AND_CANCELLATION_CONTRACT.md) |
| A2.7 Workload generator, D13 | [D13 report](V85_A2_D13_BURST_TIMING_REPORT.md) |
| A2.8 Pseudo-terminals | [Qualification](V85_A2_PSEUDOTERMINAL_QUALIFICATION.md) |
| A2.9 Differential, planted defects | [Differential](V85_A2_DIFFERENTIAL_VERIFICATION_REPORT.md), [controls](V85_A2_NEGATIVE_CONTROL_REPORT.md) |
| A2.10, A2.11 Performance, memory | [Baseline](V85_A2_PERFORMANCE_BASELINE.md), [resources](V85_A2_RESOURCE_AND_ALLOCATION_REPORT.md) |
| A2.12 Compatibility | [Compatibility](V85_A2_COMPATIBILITY_REPORT.md) |

## Workload generator

The runtime generates the request side: periodic, burst, overload, closed loop and any schedule from
a file. The software device generates the reply side from a seed: delays, jitter, pauses, fragments
and faults. Together they cover the owner's list.

| Required workload | How |
|---|---|
| Steady | `--periodic` |
| Bursts | `--workload burst` or `--schedule` |
| Fragmented | Device `--fragment`, `--fragment-gap-us` |
| Back-to-back, saturation | `--workload closed`, `--workload overload` |
| Invalid, mixed | Device `--corrupt-every`, `--noise-every`, `--bad-field-every` and others together |
| Pauses | Device `--pause-every`, `--pause-us` |
| Cancellation during traffic | `serial_check` |

Each sample carries its scheduled time and the actual one, so a late producer is not mistaken for a
slow runtime.

## Files

| Area | Change |
|---|---|
| `native/runtime/serial_transport.{h,cpp}` | New |
| `native/runtime/transport.h`, `session.cpp`, `synthetic_transport.*`, `runtime.cpp`, `config.*` | The interface of the transport carries deadlines and the stop token through open and handshake; renewal of idle sessions |
| `native/runtime/main.cpp` | Serial options, signal thread, flush |
| `native/pb_runtime.h` | Comments |
| `native/fixture/` | New: the software device, for tests and trials |
| `native/build.py` | New option `--device` |
| `tests/native/serial_check.cpp`, `serial_bench.cpp`, `check_support.h`, `tests/test_serial_native.py` | New, 15 tests |
| `tests/test_runtime_native.py` and its helpers | Serial is supported now; one new test |
| `tools/runtime_checks.py`, `serial_baseline.py` | 29 planted defects, sanitizers and the baseline for the serial transport |
| `.github/workflows/v85-development.yml` | Serial tests on three targets and in the container without Python |
| `pi/`, `firmware/`, `setup.py`, capture engine, data plane | **Not changed** |

## Not done

Reconnection, device discovery, ASCII profile, other systems, packaging, and any test on hardware.
