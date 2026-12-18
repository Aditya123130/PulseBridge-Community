# PulseBridge Community architecture

PulseBridge Community is a focused ESP32-to-Linux research toolkit for USB-serial
communication, Protocol 3 validation, decoded capture, deterministic replay,
diagnostics and reproducible software and hardware experiments. This document
describes the V8.4.0 source. It covers only components present in this repository.

![PulseBridge V8.4 architecture diagram](docs/images/architecture-v8.4.png)

*Architecture diagram (not a screenshot), derived from the V8.4.0 source.*

## System path

```text
ESP32 firmware (Protocol 3, CRC-16)          pi/simulator.py (explicit software fixture)
        │ USB serial / UART                          │ Linux PTY
        └──────────────► pi/transport.py ◄───────────┘
                               │
                         pi/protocol.py         framing, CRC, identity, sequence checks
                               │
                          pi/engine.py          host processing and rolling analysis
                               │
        ┌──────────────────────┼─────────────────────────────┐
   pi/app.py              pi/session.py                  pi/benchmark.py
   dashboard runtime      SDK Client generations         pi/doctor.py
   pi/http_server.py      pi/adapters.py (transports)
   pi/static/ (UI)              │ optional decoded capture
                         pi/capture_selection.py  engine="auto" | "python" | "native"
                          ┌─────┴──────────────┐
                   pi/capture.py         pi/_capture_native.py ── native/ (C++20, versioned C ABI)
                   Python engine         native engine (Linux x86-64 / ARM64)
                          └─────┬──────────────┘
                         pi/capture_format.py   one shared hash-chained file format, strict readers
                                │
        pi/replay_source.py, pi/replay.py  ─►  pi/faults.py, pi/fault_transform.py
        pi/diagnostics.py, pi/diagnostic_rules.py, pi/comparison.py, pi/experiment.py
        pi/evidence.py, pi/exports.py
                                │
        pi/studio.py, pi/studio_broker.py, pi/studio_http.py, pi/studio_storage.py
        authenticated loopback Engineering Studio (pi/static/studio.*)
```

`pi/cli.py` and `pi/research_cli.py` provide the `pulsebridge` command. The public
Python surface is the `pulsebridge` package API documented in [SDK](docs/SDK.md),
[CLI](docs/CLI.md) and the research guides. Modules whose names start with an
underscore, and the native C interface, are internal.

The public Community Edition intentionally excludes the larger private V8
workstation's brokerage, autonomous research, deployment, hosted-AI and
account-management subsystems.

## Firmware

The canonical sketch is `firmware/PulseBridgeESP32/PulseBridgeESP32.ino`, with explicit
board configuration in `board_config.h` and the generated `version.h`. The firmware
implements:
- Protocol 3 framing and CRC-16/CCITT-FALSE;
- session negotiation and request/replay handling;
- bounded parsing;
- deterministic seeded synthetic workloads;
- diagnostic counters.

Board and profile selection is explicit rather than guessed. See
[START_HERE.md](START_HERE.md) and [PROTOCOL_SPEC.md](PROTOCOL_SPEC.md).

## Host

- `pi/transport.py` owns serial and PTY transport behaviour and bounded reads.
- `pi/protocol.py` owns Protocol 3 framing, CRC validation, parsing, identity checks
  and protocol semantics.
- `pi/engine.py` owns the host-side processing path and rolling analysis.
- `pi/app.py` provides the dashboard runtime; `pi/http_server.py` serves `pi/static/`.
- `pi/benchmark.py` and `pi/software_benchmark.py` run benchmarks.
- `pi/doctor.py` runs environment and device diagnostics.
- `pi/simulator.py` provides the explicit software fixture.
- `pi/legacy.py` contains explicit legacy compatibility paths. Protocol 3 never silently
  downgrades to a legacy protocol.

## Capture engines

Decoded capture has two engines behind one API. [Capture](docs/CAPTURE.md) is the
authoritative guide.

**Shared by both engines:**
- the public API (`start_capture`, `CaptureHandle`, `capture_engines()`, `pulsebridge
  capture`);
- the immutable sample snapshot handed to the capture (`pi/_sample_snapshot.py`);
- the file format, its hash chain and the strict readers (`pi/capture_format.py`);
- the result models (`pi/capture_models.py`);
- the admission and disposition accounting contract;
- the terminal states.

**Engine-specific:**
- the queue, the writer thread and the hashing implementation:
  - Python: `pi/capture.py`;
  - native: `native/capture_engine.cpp`, loaded through `pi/_capture_native.py`;
- native-only counters (`native_counters()`).

**Selection** happens in `pi/capture_selection.py`:
- `auto` uses the native engine when it is installed and compatible, and otherwise
  falls back to Python. The fallback reason is recorded as `unsupported_platform`,
  `not_installed`, `load_failed` or `incompatible`.
- `native` fails before any file is created if the native engine is unavailable.
- The choice is final once a capture starts. A capture is never moved between engines.

**Compatibility:**
- The native library exposes a versioned C ABI (`native/pb_capture.h`, interface
  version 2). The version and structure sizes are checked before use.
- V8.3 and V8.4 read each other's capture files.
- Protocol 3 and the public SDK and CLI contracts are unchanged from V8.3.

**Lifecycle:** capture start, stop, cancel, timeout and writer-failure handling, and
the terminal status each one reports, are defined in [Capture](docs/CAPTURE.md). V8.4
corrected several terminal-status cases; see [CHANGELOG.md](CHANGELOG.md).

## Validation layers

PulseBridge deliberately separates four kinds of evidence:

1. **Software validation:** Python and native tests, and CI.
2. **Protocol validation:** framing, CRC, replay and session, corruption, timeout and
   parser behaviour.
3. **Software-fixture validation:** Linux PTY simulation through the real host parser.
4. **Physical validation:** ESP32, USB cable, Raspberry Pi/Linux host, power and thermal
   state, and the measured physical transport.

Passing software or PTY tests does not prove physical USB latency.

## Timing boundary

Benchmark results must state the exact timing boundary being measured. Host
request-to-classification timing is not exchange latency, network latency,
order-execution latency, or an unsynchronized ESP-to-Pi timestamp subtraction. The ESP
`micros()` value is metadata only.

See [BENCHMARK_METHODOLOGY.md](BENCHMARK_METHODOLOGY.md),
[HARDWARE_VALIDATION_CHECKLIST.md](HARDWARE_VALIDATION_CHECKLIST.md) and
[PROTOCOL_SPEC.md](PROTOCOL_SPEC.md) before publishing performance claims.


## Package version and raw recorder

`pi/version.py` is the authoritative software version, separate from wire
protocol VERSION=3. Packaging reads it directly. `tools/check_versions.py`
checks a generated firmware INFO header and visible release metadata.

`pi/recording.py` provides bounded asynchronous raw recording: at most 4096
queued records, each at most 8192 encoded bytes. Saturation, write errors and
incomplete shutdown are explicit telemetry. Acquisition never silently replaces
a failed physical input with the simulator.

Snapshot row mappings are copied before returning to API callers; packet rows
contain scalar protocol/analysis values. Percentile sorting occurs outside the
state mutex. Full-run exact quantiles belong to a bounded raw-trace analysis;
the live dashboard retains a 2000-sample quantile window and cumulative
mean/min/max, with explicit population labels.

The small modules remain directly runnable and support package-relative imports.
The package CLI selects simulation explicitly and preserves legacy source-script
entry points. No private workstation modules are runtime dependencies.


### Recorder shutdown diagnostics

TraceRecorder.add() reports bounded queue admission, not an eventual-write or
persistent-storage guarantee. close() stops admission and waits at most five
seconds for the writer, including file cleanup. It returns None even when that
wait expires; callers must inspect telemetry. closed means admission is closed,
not that writing or cleanup completed. writer_alive identifies unfinished writer
ownership. Repeated close calls can wait again; only the writer closes its file.

error preserves the first write/flush or file-cleanup failure; when neither
exists it falls back to shutdown_error. shutdown_error independently retains the
first observed close deadline (pending drain versus cleanup with no pending
records). cleanup_error preserves a raised file-close failure. A later concrete
write failure can therefore replace the generic deadline in error without
erasing shutdown_error. Diagnostic strings are local exception text and may
contain operating-system details; they are not sanitized for public export.

After a deadline the existing policy can discard previously admitted records.
An in-flight write may still complete. written counts full write+flush returns;
dropped aggregates admission rejection, write failure and accepted rows discarded
after an error/deadline. pending includes unfinished queue tasks and in-flight
work; zero pending does not imply cleanup completed or that records succeeded.
Counts can change while writer_alive is true; telemetry is not a new atomic
terminal record-disposition contract. The benchmark continues to reject any
trace loss, pending records or error. No fsync or power-loss durability is
promised. This paragraph describes the raw TraceRecorder contract only.
Decoded CaptureHandle separately provides explicit admission/disposition accounting,
validated completion and recovery; see [capture](docs/CAPTURE.md).

## SDK and research ownership

`pi/session.py` owns synchronous Client generations and application sample handoff;
`pi/adapters.py` supplies serial, explicit simulator and trusted custom transports.
`pi/capture.py` owns an independent decoded capture queue and writer.
`pi/replay_source.py`, `pi/replay.py` and the fault modules implement validated,
deterministic logical processing. Diagnostic, comparison and evidence modules
consume those explicit populations. `pi/studio_broker.py` and `pi/studio_http.py`
provide the authenticated loopback Studio; the legacy dashboard is a separate,
unauthenticated service with its existing trust limitations.

Application sample handoff and capture share private immutable sample values (the
E1 snapshot handoff, integrated in V8.4.0). It reduces copying of enriched rows; it is
not a public model, a zero-copy guarantee or a demonstrated throughput improvement.
