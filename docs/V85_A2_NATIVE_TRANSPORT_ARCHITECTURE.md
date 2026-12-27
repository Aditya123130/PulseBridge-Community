# V8.5 stage A2: native serial transport architecture

The standalone runtime of stage A1 can now talk to a PulseBridge device on a Linux serial port,
without Python. It speaks the existing Protocol 3. All tests use pseudo-terminals; **no UART, USB
adapter or ESP32 was tested.**

## Structure

```text
pulsebridge-runtime            a host in C or C++
          └──────────┬──────────────┘
              pb_runtime.h (C ABI version 1, the same 14 functions)
                     │
runtime.cpp    lifecycle, threads, host queue, metrics
                     │ one acquisition thread
session.cpp    pace ─► renew session ─► write request ─► read ─► parse, CRC, checks, analysis
                     │                                                  │
transport.h    open, establish, expired, write, read, close      dataplane.cpp (existing, unchanged)
              ┌──────┴────────────┐
serial_transport.cpp   synthetic_transport.cpp          capture_sink.cpp ─► capture_engine.cpp
  termios, ppoll         software fixture                                    (existing, unchanged)
```

| Concern | File | Knows nothing about |
|---|---|---|
| Port, line settings, text handshake, bytes | `serial_transport.cpp` | Samples, captures, the host |
| Request, pace, timeouts, when to renew | `session.cpp` | File descriptors, termios |
| Framing, resynchronisation, CRC, sequence, duplicates | `dataplane.cpp` | Ports, time limits |
| Lifecycle, accounting | `runtime.cpp` | Which transport runs |

There is one implementation of the protocol in C++. The frame parser is the qualified data plane of
the Python package, unchanged. New is only the text handshake, compared with the Python parser in the
[differential tests](V85_A2_DIFFERENTIAL_VERIFICATION_REPORT.md).

## Decisions

| Question | Decision | Reason |
|---|---|---|
| Waiting | `ppoll` on the port and the stop `eventfd` | One call covers data, hangup, deadline and stop. Deadlines have nanosecond resolution. No busy loop |
| Threads | None added. The acquisition thread does everything | One request is outstanding at a time, so a reader thread would only add a queue and a wake-up |
| Port mode | Non-blocking, raw, `VMIN=1` | A read never blocks past its wait. With `VMIN=0` a read without data looks like a hangup |
| Read size | One read takes what is there, up to 4,096 bytes | Bounded memory; a reply is 34 bytes |
| Existing Python transport | Kept, and still the default | The owner's rule. No Python code uses the native port |
| CRC | The existing table | Faster forms exist, but the CRC is a small part of an exchange ([figures](V85_A2_PERFORMANCE_BASELINE.md)) |
| Recovery | None beyond renewing a session that became idle | Reopening ports and finding devices is V8.6 |

`termios` cannot set arbitrary rates and `eventfd`, `ppoll` and the device numbers are Linux
interfaces, so the transport is for Linux only.

## Platforms

| Platform | Status |
|---|---|
| Linux x86-64, g++ and clang++ | Built and tested |
| Linux ARM64, g++ | Built and tested on hosted runners |
| Windows, macOS | Not supported. The Python transport remains |
| Real serial hardware | Not tested |

## Compatibility

No struct, code or function of the C ABI changed. The capability bit `PB_RT_CAP_SERIAL` is now set,
which the [ABI rules](V85_A1_C_ABI_SPECIFICATION.md) allow within version 1. Details are in the
[compatibility report](V85_A2_COMPATIBILITY_REPORT.md).

## Related documents

[Configuration](V85_A2_SERIAL_CONFIGURATION_SPEC.md) ·
[Lifecycle](V85_A2_TRANSPORT_LIFECYCLE_SPEC.md) ·
[Errors and cancellation](V85_A2_ERROR_AND_CANCELLATION_CONTRACT.md) ·
[User guide](V85_A2_NATIVE_SERIAL_USER_GUIDE.md)
