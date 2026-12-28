# PulseBridge Community Python SDK

The synchronous SDK adds a lifecycle owner around the existing Protocol 3
acquisition worker. It does not start a dashboard or install process signal
handlers. The supported runtime is Linux, CPython 3.10 through 3.14. PTY
simulation is software evidence. Hosted ARM64 CPython 3.12 is qualified; physical
ESP32/Raspberry Pi qualification and other ARM64 Python minors remain deferred.

## Install and start

Install the Community wheel or run `python -m pip install .` from a complete
source extraction. The installed import namespace is `pulsebridge`, regardless
of the source directory name `pi`.

```python
from pulsebridge import Client, ClientConfig, SampleTimeout

with Client(ClientConfig(backend="simulator", boot_wait=0)) as client:
    try:
        sample = client.read_sample(timeout=2)
        print(sample.symbol, sample.movement_pct, sample.source_kind)
        print(client.metrics())
    except SampleTimeout:
        print("No accepted sample before the deadline")
```

Simulation must be selected explicitly. The default backend is serial; failed
hardware acquisition never silently substitutes simulated data.

For physical input, select the actual Linux device and firmware board profile:

```python
config = ClientConfig(port="/dev/ttyUSB0", board_profile=1)
with Client(config) as client:
    print(client.read_sample(timeout=2))
```

Enumeration is only a list of serial candidates. It does not open devices,
authenticate hardware, or prove Protocol 3 support:

```python
for device in Client.devices():
    print(device.port, device.description, device.hwid)
```

## Public contract

| Interface | Contract |
|---|---|
| `Client(config=None, transport_factory=None, sample_capacity=256, engine="python")` | Own one acquisition generation and a bounded accepted-sample queue. Capacity is 1..65536. `engine="native"` runs the session in the [C++20 runtime](V85_A6_PYTHON_NATIVE_ENGINE.md); it is never chosen automatically. |
| `session_engines()` | Which session engines work here, and why the native one does not. |
| `engine` | The engine of this client. |
| `open(timeout=5)` | Start resources and wait for verified Protocol 3 negotiation; return this client; negotiation failures raise SDK ConnectionError and local startup failures preserve their original exception. |
| `close(timeout=5)` | Request cancellation and bound synchronization waits for owned workers; idempotent after completed cleanup. Filesystem cleanup is synchronous. |
| `with Client(...) as client` | Open on entry, close on exit. Preserve a body exception if cleanup also fails. |
| `read_sample(timeout=1)` | Retrieve the next queued accepted observation, or raise `SampleTimeout`; requires an open session. |
| `read_samples(max_count=64, timeout=1, *, min_count=1)` | Retrieve up to `max_count` queued observations, waiting for `min_count` of them until the timeout; fewer at the timeout, `SampleTimeout` for none. |
| `samples(timeout=1)` | Yield accepted observations until closed; a sample timeout is visible to the caller. |
| `status` | Detached immutable lifecycle state, generation, connection indication, fatal text and cleanup error texts. |
| `failure` | Original fatal exception object when one has been recorded; cleanup errors are separate. |
| `metrics()` | Immutable accepted/queued/dropped/delivered/discarded/request/error/reconnect counters. |
| `capabilities()` | Immutable protocol version, codec-supported profile names, configured backend and synthetic payload declaration. This does not probe a device or custom adapter for profile support. |
| `diagnostics()` | Detached immutable diagnostic values, including lifecycle and failure information. |
| `devices()` | Immutable serial candidate information; no connection attempt. |

Timeout units are seconds, rates are samples per second, host timestamps are
monotonic nanoseconds, and sample latency is microseconds. Timeouts must be
positive and finite. Configuration response timeout is 0.05..2 seconds;
read calls use their own positive finite deadlines. The open timeout bounds the
negotiation wait after local initialization, and failure rollback may additionally
wait for close (five seconds by default). Close timeout bounds synchronization
waits, not synchronous filesystem cleanup. No timeout can forcibly terminate
trusted extension code or an operating-system filesystem call that stalls.

The built-in worker retries transient I/O failures with bounded exponential
backoff. Recovery creates a fresh protocol exchange identity. Restart uses
`close()` followed by `open()`; opening an already active or incompletely stopped
generation raises `InvalidStateError`. Cleanup failures retain their resource
ownership and leave the session closing; a later close retries cleanup before
restart is permitted. A successful close is not reported while resources remain
owned. Python threads cannot be restarted in
place. Each open completion and rollback belongs to its initiating generation.
If another thread closes and replaces that generation while an earlier open is
pending, the stale open raises ConnectionError without changing the replacement
session's state, cancellation event or failure information. Do not share one transport instance between concurrent clients.

Cancellation is cooperative. Built-in reads check cancellation in bounded
intervals. A custom transport that ignores its deadline can outlive a close
deadline; `ShutdownError` reports incomplete shutdown and a new generation must
not start while old resources remain active. This is not a guarantee that
arbitrary Python extension code can be forcibly terminated.

Pull methods are suitable for concurrent callers; one queued sample is consumed
by one reader, not broadcast to every reader. Concurrent consumers divide the
stream. Do not depend on a fixed thread scheduling order.

## Samples, identity and loss

`Sample`, `DeviceInfo`, `SessionStatus`, `Metrics`, and `DiagnosticResult` are
immutable public values detached from mutable worker state. Nested diagnostic
mappings/lists become immutable mappings/tuples. Internal `State` dictionaries,
raw serial handles and worker classes are not SDK extension interfaces.

Samples include accepted index, wire nonce, client generation, request and
sequence identity, boot identity,
symbol, movement, payload source, transport source kind and host timing fields.
`source_kind` distinguishes `physical_usb`, `software_fixture`, and trusted
`custom` adapters. The current physical firmware itself generates synthetic
movements, so payload `source="SYNTHETIC"` does not imply a software transport.
A PTY fixture must never be reported as physical USB performance.

The SDK queue is independent of the dashboard's 100-row view. When capacity is
reached, new samples are dropped from SDK handoff; already queued samples retain
FIFO order. Acquisition continues and `metrics().dropped` increments. The
`accepted` counter includes accepted samples that could not enter the queue.
Applications requiring complete capture must monitor loss and drain promptly.
Metrics provide coherent disposition accounting:
accepted = delivered + queued + dropped + discarded. Close discards any
unread queued samples and counts them in discarded; a new generation starts
new counters and cannot consume a previous generation's queue.
This bounded in-memory stream is not durable storage or replay.

## Typed configuration and precedence

`ClientConfig()` validates only explicit constructor arguments and defaults;
it does not implicitly consult files or environment variables. Use
`ClientConfig.from_sources(config_file, environ, overrides)` for precedence:

1. Built-in profile defaults.
2. JSON configuration file.
3. `PULSEBRIDGE_<FIELD>` environment variables.
4. Explicit override mapping, including zero-valued rates.

Every source is validated before later overrides; invalid input is not silently
hidden by a valid higher-priority value. Unknown keys and duplicate JSON keys
are errors. Files must contain a JSON object of at most 65536 characters.
Configuration validation does not open hardware or start workers.

| Field | Default and range |
|---|---|
| `backend` | `serial`; `serial` or `simulator` |
| `port` | `auto`; nonempty Linux device selection string |
| `profile` | `compat`; `compat`, `demo`, `fast`, `turbo` |
| `board_profile` | 1; integer 1..5 |
| `rate`, `warmup_rate` | Profile defaults; 0..2000; zero disables deliberate pacing |
| `timeout` | 0.25; 0.05..2 seconds |
| `threshold` | 2.0; 0.5..10 |
| `boot_wait` | 1.8; 0..5 seconds |

Baud is derived from the profile, not independently overridden. String fields
use literal environment text; numeric fields use JSON numeric syntax.
Booleans, NaN/infinity and invalid types are rejected.

`pulsebridge config --config settings.json --rate 0` prints effective JSON.
`pulsebridge devices` prints a JSON list. Configuration errors return exit 2
and diagnostic text on stderr. Existing run/doctor/simulate/benchmark commands
retain their existing argument contracts; the new SDK configuration file is
not silently injected into legacy `run` arguments.

## Trusted custom transports

`Transport` is a structural Python protocol. The worker calls:

- `open(stop)`: acquire owned resources or raise; handle partial initialization.
- `read(maximum, timeout, stop)`: return at most `maximum` bytes; empty bytes
  mean timeout; raise `OSError` for EOF/disconnection.
- `write(data, timeout, stop)`: return a positive progress count no greater than
  the input length; partial writes are completed by the worker.
- `configure(baud)`: apply the negotiated link speed or reject unsupported speed.
- `reset_input()`: discard queued received bytes when starting/recovering an exchange.
- `close()`: release resources; tolerate repeated cleanup.

Adapters declare `source_kind`. A custom adapter need not implement `fileno`,
select readiness, serial properties, or any private worker API. Methods must
respect cancellation and supplied deadlines; they must not hold application
locks that another SDK call needs. Transport factories and methods are trusted
local Python code, not sandboxed or remotely loaded plugins.

The example `custom_transport.py` implements deterministic ASCII negotiation,
partial writes and three-byte reads without a file descriptor. It supports
only the compat profile and labels its source `custom`.

## Executable examples and verification

From an environment with the installed package, run:

```sh
python examples/simulated_acquisition.py --samples 3
python examples/device_discovery.py
python examples/serial_acquisition.py --port /dev/ttyUSB0 --board-profile 1
python examples/custom_transport.py
```

Examples import installed `pulsebridge` interfaces. The installed regression
builds a wheel, installs it under a temporary directory, copies each example
outside the repository and runs with no `PYTHONPATH`. Serial help is exercised
without hardware; real serial acquisition requires an attached board and is
not claimed by that test.

The build test requires the project's build tools and can provision the declared
setuptools build backend in an isolated build environment. It does not install
system packages or alter repository Git state.

## Compatibility and deferred work

Protocol 3 wire behavior and existing CLI commands are preserved. The SDK adds
synchronous pull acquisition; asynchronous APIs, dynamic plugin loading,
advanced replay/dashboard, network backends, FPGA/DMA and performance campaigns
remain outside V8.2. Hosted ARM64 CPython 3.12 qualification is software evidence.
Physical Raspberry Pi/ESP32, other ARM64 Python minors, extended soak and broader
LTS/2.0 qualification remain separate, explicitly unverified gates.


## Phase 1 observability development candidate

The additive Client.observability() and bounded Client.events() APIs are described
in [OBSERVABILITY.md](OBSERVABILITY.md). Existing metrics and lifecycle APIs remain
unchanged. The following V8.3 modules extend this foundation with decoded capture,
logical replay and research workflows; consult their contracts and exact-source
local qualification evidence. Publication and external qualification are separate.

## Delivered V8.3 research workflows

The additive research candidate is documented in [RESEARCH.md](RESEARCH.md).
Its comparison, capture inspection/export, evidence verification and unified CLI
use the existing SDK and preserve Protocol3. These workflows were introduced
in V8.3 and are included in V8.4.0. See [V8.4 status](V84_STATUS.md).
