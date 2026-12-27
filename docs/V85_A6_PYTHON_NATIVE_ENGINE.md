# V8.5 stage A6: the native session engine in Python

```python
from pulsebridge import Client, ClientConfig

with Client(ClientConfig(port="auto", profile="fast"), engine="native") as client:
    for sample in client.read_samples(max_count=64, timeout=1):
        print(sample.symbol, sample.movement_pct)
```

`engine="python"` is the default and did not change. `engine="native"` runs the whole session in
the C++20 runtime (`native/pb_runtime.h`): link, protocol, analysis, queue and capture. Python copies
samples out. The operating system can still delay either engine, and a slow consumer still loses
samples when the queue is full.

## Three different choices

| Choice | Where | Values | Automatic choice |
|---|---|---|---|
| Session engine (A6) | `Client(engine=...)` | `python`, `native` | None: always explicit |
| Parser of a Python session | `RunConfig.data_plane` | `auto`, `python`, `native` | Yes, unchanged |
| Writer of a capture | `start_capture(engine=...)` | `auto`, `python`, `native` | Yes, unchanged |

A native session parses and writes captures itself. `start_capture(engine="python")` is refused there.

## Rules

1. The engine is chosen when the client is created and holds for all its sessions.
2. A request the native engine cannot meet raises `ConfigurationError` in the constructor, before
   anything opens. There is no fallback to Python.
3. `session_engines()` reports what works here and why not. `client.engine` tells what runs.
4. Only the library inside the package is loaded. It must have the ABI version, the capabilities and
   the exact version of the package.
5. Nothing loads the library unless the native engine is asked for.

The native wheel contains the library. In a source checkout on Linux, `python native/build.py --package`
builds it. The pure Python package has none, and `engine="native"` is refused there.

| Refused | Message says |
|---|---|
| `profile="compat"` | No text protocol |
| `transport_factory` | No custom transport |
| `warmup_rate` other than `rate`. Profile `demo` sets 0 and 100, so it needs `warmup_rate=100` | One rate for the whole session |
| Serial `boot_wait` above 2.2 s | The runtime waits a fixed 2.2 s |
| Library missing, damaged or of another version; not Linux | `not_installed`, `load_failed`, `incompatible`, `unsupported_platform` |

## Capabilities

| | `python` | `native` |
|---|---|---|
| Linux x86-64 | Yes | Yes, with the native wheel |
| Linux ARM64 | Yes | Yes, with the native wheel. Tested on hosted machines, not on a Raspberry Pi |
| Windows, macOS | Yes | No |
| Protocol 3, profiles `demo`, `fast`, `turbo` | Yes | Yes |
| Profile `compat` (text), custom transports | Yes | No |
| Software device (`backend="simulator"`) | Pseudo-terminal | Inside the runtime, same data stream |
| `read_sample`, `read_samples`, `samples` | Yes | Yes |
| Captures during a session, all wake policies | Yes; `colocated` needs the native writer | Yes |
| Reconnect after a lost link | Yes | **No.** The session ends and `failure` says so |
| Pacing | Interval after the previous cycle | Fixed schedule, late requests catch up |
| Replay, faults, recovery, verification, Studio | Yes | Use the Python tools on the capture file |

## Behaviour that stays the same

- `Sample` has the same fields, types, clock (`CLOCK_MONOTONIC`) and boundaries. Its public
  constructor accepts every native sample; the tests check this.
- A full queue drops the new sample and counts it. `accepted == queued + delivered + dropped + discarded`.
- `close` discards unread samples and cancels a running capture, and counts both.
- Errors have the same types: `InvalidStateError`, `SampleTimeout`, `ConnectionError`, `ShutdownError`.
- Capture files have the same format and the same readers.

## Threads, Ctrl-C and processes

- A blocking call gives up the GIL. A native wait lasts at most 100 ms at a time, so Ctrl-C works.
  Samples taken by an interrupted read go to the next read,
  which returns them at once. They already count as delivered.
- A read first takes what is queued without giving up the GIL.
- Nothing calls from the runtime into Python.
- Ctrl-C during `start_capture` cancels the capture that was starting. Its file stays, incomplete.
- After Ctrl-C the same client can be used again, or closed, with both engines. No lock stays taken:
  the locks of a session (`pi/_interrupt.py`) close the moments in which Python delivers a signal
  between taking a lock and the code that releases it. Earlier versions could then wait forever.
  After Ctrl-C, call `close()` or leave the `with` block, as after any other error. Limits:
  - Ctrl-C can arrive just before your program stores the handle that `start_capture` returned.
    `close()` still ends that capture, and so does the next `start_capture`.
  - Rows that an interrupted read had already taken can be lost. They count as delivered.
  - Another signal within microseconds, while the first is still being handled, can skip a cleanup
    step. The next call on the client, or `close()`, makes up for it.
  - Python 3.10 itself fails (`SystemError`) when several signals arrive that close together. There
    this is qualified for single interrupts only.
  - Locks inside Python's own library, for example while a module is first imported, are not covered.
- Any thread may use the client. The runtime is freed with the last reference to it, never during a call.
- A child after `fork` gets `InvalidStateError` and must open its own client.
- At interpreter exit an open session gets one second to finish its capture, then it is cancelled.

## Bulk reads

`read_samples(max_count=64, timeout=1, *, min_count=1)` works with both engines. It returns when
`min_count` samples are there or the timeout passes. `max_count` limits one call and the memory it
takes: 120 bytes for each sample, copied once, then one `Sample` object each. It is not zero-copy.
A larger `min_count` makes the first sample wait for the last.

## Field mapping

`availability` in `observability()` names each value that does not exist. None of them is reported as 0.

| Python value | Native source | Note |
|---|---|---|
| `metrics().accepted`, `queued`, `dropped`, `delivered`, `discarded` | Status counters | Same meaning |
| `metrics().requests` | `requests` | Same |
| `metrics().errors` | Timeouts, format, CRC, overflow, stale, duplicate and out-of-order replies, and a failed session | Same classes |
| `metrics().reconnects` | 0 | True: the engine never reconnects |
| `counters`: `requests`, `timeouts`, `stale_replies`, `sequence_gaps` | Same names | |
| `counters`: `bytes_rx`, `bytes_tx` | Same names | Requests and replies only; the Python engine also counts the handshake |
| `counters.frames_valid` | `responses` | |
| `counters.decode_failures`, `integrity_failures` | `format_errors`, `crc_errors` | |
| `counters.duplicate_frames` | `duplicate_replies` | |
| `counters.transport_failures`, `disconnections` | End reason of the session | 0 or 1 |
| `counters.connection_attempts`, `connections`, `reconnect_attempts` | 1; 1 after the handshake; 0 | |
| `counters.frames_tx` | — | Unavailable |
| `rates` | Counters over the session's time | Same definition |
| `rolling_rates` | — | Unavailable |
| `timings.request_classification` | `exchange` histogram | Lifetime count, sum and maximum. There is no recent window: `window_ns` is `None`, so its `count` and `sum_ns` of 0 mean nothing |
| `timings.read`, `parser`, `queue_residence` | — | Unavailable |
| `queue.*` | Status and observation | Same |
| `health` | Session state | `degraded` and `reconnecting` do not occur |
| `health_evidence.last_activity_age_ns` | — | Unavailable |
| `events()` | Runtime events with their own times | The same kinds; copied when the host asks |
| `status`, `failure` | State, outcome, reason and system error | Reason is in the text |
| `CaptureHandle.status`, `progress`, `stage_timing`, `wake_counters` | Capture status and observation | Same structures as the native writer |

The runtime keeps its newest 64 events. A session has fewer unless it starts more than about 25
captures between two calls of `events().get()`; then the oldest are lost.

## What the feasibility probe left out

The probe behind the native-first decision skipped parts of `Client`. Each is now accounted for.

| Operation | Class | A6 |
|---|---|---|
| Samples as checked `Sample` objects | Correctness | Same object. The constructor's checks are replaced by the types of the runtime |
| Accounting of accepted, queued, delivered, dropped, discarded | Correctness | In the runtime, under one lock |
| Ctrl-C, `close` from another thread, use after `close`, `fork` | Correctness | Yes |
| First failure kept and raised to the reader | Correctness | Yes |
| Captures during a session, their handle and errors | API compatibility | Yes |
| Several sessions of one client, generation numbers | API compatibility | Yes |
| Context manager, iteration, timeouts, error types | API compatibility | Yes |
| `metrics`, `observability`, `events`, `status`, `failure` | Observability | Mapped above; missing values are named unavailable |
| Recent percentiles, rolling rates, queue residence | Optional observability | Unavailable |
| Reconnect, text protocol, custom transports | Unsupported | Refused, or reported as a failure |

## Differences a user may notice

- `open` on a serial port takes at least 2.2 s.
- `source_kind` of a serial session describes the device: `physical_usb` for USB serial ports,
  `software_fixture` for a pseudo-terminal, `custom` for the rest. The Python engine says
  `physical_usb` for every serial port.
- `ClientConfig()` has the profile `compat`, so the native engine always needs a profile.
- After a lost link the client must be closed and opened again.
- With `backend="simulator"` a reply takes the wire time of the profile's speed. The Python engine's
  device is a pseudo-terminal, whose time depends on the scheduler.
