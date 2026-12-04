# PulseBridge Community architecture

PulseBridge Community is a focused ESP32-to-Linux/Raspberry Pi research toolkit for USB/UART communication, Protocol 3 validation, synthetic market-data movement generation, latency instrumentation, and reproducible software/hardware experiments.

## System path

```text
ESP32 firmware
    ↕ USB serial / UART
pi/transport.py
    ↓
pi/protocol.py
    ↓
pi/engine.py
    ↓
pi/app.py / pi/benchmark.py / pi/doctor.py
    ↓
browser dashboard or recorded benchmark output
```

The public Community Edition intentionally excludes the larger private V8 workstation's brokerage, autonomous research, deployment, hosted-AI, and account-management subsystems.

## Firmware

The canonical sketch is `firmware/PulseBridgeESP32/PulseBridgeESP32.ino` with explicit board configuration in `board_config.h`. Firmware implements Protocol 3 framing, CRC-16/CCITT-FALSE, session negotiation, request/replay handling, bounded parsing, deterministic seeded synthetic workloads, and diagnostic counters.

Board/profile selection is explicit rather than guessed. See `START_HERE.md` and `PROTOCOL_SPEC.md`.

## Host

- `pi/transport.py` owns serial/PTY transport behavior and bounded reads.
- `pi/protocol.py` owns Protocol 3 framing, CRC validation, parsing, identity checks, and protocol semantics.
- `pi/engine.py` owns the host-side processing path and rolling analysis.
- `pi/app.py` provides the small Community dashboard/runtime.
- `pi/benchmark.py` provides benchmark execution.
- `pi/doctor.py` provides environment/device diagnostics.
- `pi/simulator.py` provides a software fixture for protocol testing.
- `pi/legacy.py` contains explicit legacy compatibility paths; Protocol 3 does not silently downgrade.

The browser assets used by the Community dashboard are under `pi/static/`.

## Validation layers

PulseBridge deliberately separates four kinds of evidence:

1. **Software validation** — Python/native tests and CI.
2. **Protocol validation** — framing, CRC, replay/session, corruption, timeout and parser behavior.
3. **Software-fixture validation** — Linux PTY simulation through the real host parser.
4. **Physical validation** — ESP32, USB cable, Raspberry Pi/Linux host, power/thermal state and measured physical transport.

Passing software or PTY tests does not prove physical USB latency.

## Timing boundary

Benchmark results must state the exact timing boundary being measured. Host request-to-classification timing is not exchange latency, network latency, order-execution latency, or unsynchronized ESP-to-Pi timestamp subtraction. The ESP `micros()` value is metadata only.

## Persistence and scope

This Community Edition is not the full PulseBridge V8 workstation and does not expose its private trading, brokerage, autonomous deployment, research-database, or hosted-AI architecture. Documentation in this repository describes only components that are present here.

See `BENCHMARK_METHODOLOGY.md`, `HARDWARE_VALIDATION_CHECKLIST.md`, and `PROTOCOL_SPEC.md` before publishing performance claims.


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

This isolated V8.4 integration candidate uses the correctness-qualified E1 private
immutable handoff under Option C authorization. Frozen Q and E1 inputs remain
unchanged. Integration is not production promotion, controlled performance
acceptance or publication; see [status](docs/V84_STATUS.md). The handoff is not
a new public model or a zero-copy guarantee.
