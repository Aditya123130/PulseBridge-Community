# V8.5 stage A1: native runtime architecture

The runtime runs one acquisition session without Python. This file describes what stage A1 built from
the approved [ADR](V85_A0_NATIVE_RUNTIME_ADR.md). Related: [lifecycle](V85_A1_RUNTIME_LIFECYCLE_SPEC.md),
[C ABI](V85_A1_C_ABI_SPECIFICATION.md), [standalone use](V85_A1_STANDALONE_RUNTIME_GUIDE.md).

## What is built

`python native/build.py --runtime --out DIR` builds two files from the same objects:

| File | Contents |
|---|---|
| `libpulsebridge_runtime.so` | C ABI `pb_rt_*`, version 1. Exports only that ABI |
| `pulsebridge-runtime` | The program. It uses the public C ABI only |

Both depend on the C library alone. The C++ library is linked statically. Neither needs Python.
No Python package contains them in A1, and `pi/` does not refer to them.

```
native/pb_runtime.h ── C ABI
        │
runtime/c_api.cpp ──► runtime/runtime.cpp ──► runtime/session.cpp ──► runtime/transport.h
   size, null,          lifecycle, locks,       pace, request,             ▲
   exceptions           queue, metrics          read, decode               │
        │                    │                       │            synthetic_transport.cpp
runtime/config.cpp     capture_sink.cpp        dataplane.cpp         (A2: serial_transport.cpp)
   validation                │                 (existing, unchanged)
                       capture_engine.cpp
                       (existing, unchanged)
```

## Responsibilities

| Responsibility | Where | It does not know |
|---|---|---|
| Lifecycle, terminal decision | `runtime.{h,cpp}` | Frames, file format |
| Configuration and validation | `config.{h,cpp}` | Threads |
| Session loop | `session.{h,cpp}` | Lifecycle, queues, capture |
| Event interface | `ExchangeSink` in `session.h` | Who receives the event |
| Transport abstraction | `transport.h` | Protocol state, analysis |
| Deterministic device | `synthetic_transport.{h,cpp}`, `wire.h` | The host side |
| Workloads (when requests are due) | `workload.h` | Clocks |
| Capture boundary | `capture_sink.{h,cpp}` | Lifecycle rules |
| Host queue | `sample_queue.h` | Threads: the runtime's lock protects it |
| Metrics and diagnostic events | `observability.h` | Everything else |
| Control channel | `stop_token.h` | Lifecycle rules |
| Resource owners, clock, identifiers | `support.{h,cpp}` | Everything else |
| C boundary | `c_api.cpp` | Session logic |

## Reuse

- Parsing, CRC, identity rules and analysis come from `dataplane.cpp`. Capture queue, writer, format
  and terminal rules come from `capture_engine.cpp`. Neither file changed, and neither is copied.
- The runtime adds only what Python did around them: the request loop, pacing, timeouts, lifecycle,
  and the creation of the capture file and its header.
- The header bytes must equal those of the Python encoder. A test compares them.

## Threads

| Thread | Present | Work |
|---|---|---|
| `pb-acquire` | From `start` to terminal | Transport, data plane, admission to both queues, the terminal decision |
| Capture writer | With a capture | The existing engine's writer |
| Host threads | The host's own | Call the C ABI |

That is two threads without a capture and three with one, as budgeted, counting the host's reader.
Asynchronous signals are blocked in the runtime's threads, so the host's threads receive them.

## Ownership

| Resource | Owner | Released |
|---|---|---|
| Runtime object | Host | `pb_rt_destroy` |
| Transport, session, stop token | `Runtime` members | With the runtime |
| Data plane handle | `Session`, `unique_ptr` | With the session |
| `eventfd` | `StopToken`, `Descriptor` | With the runtime |
| Capture file descriptor | `Descriptor` until the engine starts, then the engine | The engine closes it |
| Capture file after a failed start | `CaptureSink::abandon` | Removed, only if it is still the same file |
| Host memory in a config | Host | Borrowed for the call, then copied |

Every resource has one RAII owner, so a failure at any step of `start` releases what earlier steps
opened. The tests make each step fail in turn.

## Locking

- One mutex protects lifecycle, queue, metrics and events.
- Lock order: the runtime's mutex, then the capture engine's own lock.
- Nothing that waits for a link, a disk or a thread runs under the mutex.
- The stop flag and its `eventfd` need no lock: any thread signals, only the acquisition thread waits.

## What A1 leaves to later stages

| Left out | Why | Stage |
|---|---|---|
| Serial port. In A1, `PB_RT_TRANSPORT_SERIAL` returned `ENOTSUP`; [added in stage A2](V85_A2_NATIVE_TRANSPORT_ARCHITECTURE.md) | Its config struct exists, so adding it does not change the ABI | A2 |
| Reconnect with back-off. The idle re-handshake and the text handshake were added in stage A2 | They belong to a real link. The synthetic link is lost after three silent requests, the rule of `pi/transport.py` | A5 |
| Allocation-free capture admission | Changes the existing engine (finding A1-04) | A3 |
| Adaptive scheduling, batching changes | — | A4 |
| Per-record join of T0 to T5 | — | A5 |
| Python binding, packaging, choice of the runtime in the SDK | No default changes in A1 | A6 |

Two small interfaces were needed early. `transport.h` is the minimum that the session loop needs and
that A2 will implement. The workload kinds are the deterministic ones of `tools/workload_study.py`,
because A1 must process an approved workload; random arrivals are supplied by the host as a schedule.
