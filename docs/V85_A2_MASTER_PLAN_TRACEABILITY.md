# V8.5 stage A2: master plan traceability

## Plan, stage A2: native transport and protocol

| Plan text | Status | Evidence |
|---|---|---|
| Profile the existing transport, then implement native ingress if justified | PASS | [Baseline](V85_A2_PERFORMANCE_BASELINE.md) |
| Partial reads, timeout, disconnect, cancellation | PASS | [Pseudo-terminal report](V85_A2_PSEUDOTERMINAL_QUALIFICATION.md) |
| Protocol 3 framing, CRC, wrap, byte order, resynchronisation preserved | PASS | [Ingress report](V85_A2_NATIVE_PROTOCOL_INGRESS_REPORT.md) |
| Frame size and scan work bounded | PASS | Same, section Bounds |
| Compare scalar and accelerated CRC | PASS | [Baseline](V85_A2_PERFORMANCE_BASELINE.md) |
| Every split point and the malformed corpus pass the oracle | PASS | [Differential report](V85_A2_DIFFERENTIAL_VERIFICATION_REPORT.md) |
| No unbounded allocation | PASS | [Resource report](V85_A2_RESOURCE_AND_ALLOCATION_REPORT.md) |
| 10,000 differential seeds locally, at least 3,000 hosted | PASS locally: 10,000. Hosted: 3,400 on each of three targets, run 50958273641 | Differential report, [hosted CI](V85_A2_HOSTED_CI_REPORT.md) |
| Native transport demonstrates benefit | PASS over pseudo-terminals: 33 % more events per second, 54 % less CPU | Baseline |
| Transport contract, CRC vectors, differential logs, per-byte costs | Delivered | The documents above |
| Independent review | DEFERRED | None took place |

## M01 to M16

| Module | Stage A0 | Stage A1 | Stage A2 |
|---|---|---|---|
| M01 Baseline | Confirmed | — | Serial baseline added |
| M02 Native ingress | — | Transport interface | **Serial port** |
| M03 Parser, M04 CRC, M07 Decisions | — | Reused | Reused; compared over real reads |
| M05 Allocation control | — | None after start without capture | Same with the serial port. With a capture: A3 |
| M06 Queues, topology | — | One acquisition thread | Unchanged |
| M08, M09 Capture engine | O2 default decided | Reused | Reused. D22: A4 |
| M10 ABI | — | C ABI version 1 | One capability bit set |
| M11 Timing | — | Five timestamps | Used to separate the parts of an exchange |
| M12 Overload | — | As the SDK | Unchanged |
| M13 Operations | — | — | — |
| M14 Verification | — | 31 planted defects | 29 more; differential seeds over pseudo-terminals |
| M15 Workloads | D13 open | Native producers | Producer lateness studied ([D13 report](V85_A2_D13_BURST_TIMING_REPORT.md)) |
| M16 Delivery | — | Not packaged | Not packaged: A6 |

## Later stages

| Item | Stage |
|---|---|
| Memory and concurrency; A1-04 | A3 |
| Adaptive scheduling and capture; V85-D22 | A4 |
| Timing, overload and recovery | A5 |
| SDK, CLI and distribution | A6 |
| Performance Engineering Studio | A7 |
| Research and full software qualification | A8 |
| Release decision and V8.6 handoff | A9 |
| Real devices, dedicated host, power loss, independent review | External, DEFERRED |
| Discovery and automatic recovery of several devices | V8.6 |

No Rust, no V8.6 architecture and no unrelated feature was added.
