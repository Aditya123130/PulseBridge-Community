# V8.5 stage A3: serial regression

A3 changes no serial transport source (`native/runtime/serial_transport.*`, protocol framing and the device fixture are
identical to `0101ee1`). The serial transport now feeds a capture engine that encodes into preallocated buffers, so
the stage A2 serial verification was rerun in full on the A3 source.

| Area | Check | Result on A3 |
|---|---|---|
| Faults, cancellation, descriptor ownership, sessions | `serial_check` (`TransportTests`), with the exact port-descriptor check of A2-T11 | Pass (local gate, 0 failed, 0 skipped; hosted on g++ and clang++ x86-64 and g++ ARM64) |
| Seeded sessions, every split of a reply, every single-bit error, acknowledgements | `DifferentialTests` against the Python transport | Pass (local gate, 0 failed, 0 skipped; hosted on g++ and clang++ x86-64 and g++ ARM64) |
| Program: Python simulator, software device, exit statuses, usage, signals | `SerialProgramTests`, `DeviceProgramTests` | Pass (local gate, 0 failed, 0 skipped; hosted on g++ and clang++ x86-64 and g++ ARM64) |
| Steady-state allocation with a serial source, immediate and batch, faults, re-handshake, the A1 window | `allocation_check` (A3) | 0 allocations on the acquisition and writer threads |
| Planted serial defects | 30 of 30 detected, unchanged copy passes | [Negative controls](V85_A3_NEGATIVE_CONTROLS.md) |
| Sanitizers | `serial_check` under ASan, UBSan, TSan | [Sanitizers](V85_A3_SANITIZER_RESULTS.md) |
| ARM64, clang | Hosted jobs | [Hosted CI](V85_A3_HOSTED_CI_RECONCILIATION.md) |

All serial results come from pseudo-terminals and a software device. They are not physical-device results, which
remain deferred.
