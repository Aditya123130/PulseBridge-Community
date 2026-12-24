# Decoded-session capture

This API was introduced in V8.3. V8.4.0 adds the optional native engine and lifecycle
corrections, and preserves Protocol 3, the format and the existing synchronous SDK.
For the qualification scope, see [V8.4 status](V84_STATUS.md).
It records decoded samples and a capture-start lifecycle fact. It does not record
raw transport boundaries, every observation event, or hardware timing. It is not
a replay engine, remote ingestion service or durable replacement for TraceRecorder.

```python
from pathlib import Path
from pulsebridge import Client, ClientConfig, CaptureConfig, CaptureReader

with Client(ClientConfig(backend="simulator", profile="fast")) as client:
    capture = client.start_capture(Path("new-session.jsonl"),
                                   config=CaptureConfig(fsync=True))
    sample = client.read_sample(timeout=2)
    status = capture.stop(timeout=5)
    if status.writer_alive or not status.complete:
        raise RuntimeError("Capture is incomplete; retain its status and file")

summary = CaptureReader("new-session.jsonl").verify()
```

## Ownership and admission

Each capture owns a new UUID, one Client session UUID and acquisition generation.
Only one writer may remain active per Client. Replacement is prohibited while an
old writer is alive. Handles never retarget on restart. An open Client is required
for `start_capture`; stopped handles remain usable for status/wait operations.

Capture sees newly published samples; it does not consume the application queue
or retroactively copy samples already queued before attachment. Its fixed internal
bounded admission precedes application visibility. Lock order is Client -> buffer
-> capture where nested; capture never acquires Client/State/buffer locks. No file
IO, thread join, external logger or arbitrary callback executes in admission.
Fixed-schema validation and an exact encoded-size walk are bounded CPU work,
not zero overhead. Hash chaining and file IO occur only in the writer. The Python
engine also encodes JSON there; the native engine encodes once, at admission.
Admission also closes before the uint64 offer counter would become unrepresentable;
attempts beyond that closed boundary do not enter the offered population.

Stopping closes admission atomically. Stale-generation and post-closure attempts
are outside the offer population and cannot change terminal counts. Cancellation
discards queued admitted records; an already in-flight write may finish. Writer
failure or pressure stops capture visibly without stopping live acquisition.

At each coherent `status()` boundary:

```text
offered = admitted + rejected
admitted = written + failed + discarded + pending
pending includes queued and in-flight records
```

The start lifecycle record belongs to this population; header/footer do not.
Rejected records were never admitted. Failed records have a write failure;
discarded records were admitted but abandoned under cancellation/failure. A partial
line is not written. A full write can still fail later flush/sync/cleanup. No
rejection/discard/failure can yield a complete capture. Successful terminal status
requires no live writer, zero pending and successful finalization/cleanup.

`stop(timeout=5, cancel=False)` drains normally; `cancel=True` requests discard.
`wait(timeout=None)` explicitly permits unbounded consumer waiting. Finite waits
never terminate a blocked filesystem call. A timeout reports a live owner and
separate drain/cleanup diagnostics, not successful completion. Repeated stop is
idempotent once terminal. Primary write/flush/sync failure, timeout and close error
are separate sanitized finite codes; private exception strings are not serialized.
Client close cancels capture and prohibits restart while resources remain active.

## Capture engines

Two engines implement this contract and write the same format. The Python engine is
the reference and is always available. The optional native engine (C++20, Linux only)
takes less time on the acquisition thread. Choose with `start_capture(path, engine=...)`
or `pulsebridge capture record --engine ...`:

| Value | Behavior |
|---|---|
| `auto` (default) | Native if it is installed and compatible, otherwise Python |
| `python` | Always the Python engine |
| `native` | The native engine, or `CaptureError` before any file is created |

`handle.engine` names the engine in use. After a fallback, `handle.engine_fallback`
gives the reason: `unsupported_platform`, `not_installed`, `load_failed` or
`incompatible`. `pulsebridge.capture_engines()` and `pulsebridge capture engines`
report the same without starting a capture.

The choice is final once a capture starts. If the native engine is usable but fails
to start or fails while recording, that failure is reported; the capture is never
moved to the other engine. A native handle also has `native_counters()`, with
writer waits, flushes and the first system error number.

### Writer wake policy and stage timing (V8.5)

Both engines default to `batch` with 16 records (owner decision of 2026-12-24; see the
[A4 closure report](V85_A4_CLOSURE_REPORT.md)). The budget is 2 ms on the native engine and 10 ms on
the Python engine, capped at `flush_interval_s`. V8.4 woke the writer for every record; set
`wake_policy='immediate'` to keep that. Explicit values are never changed, and a capture keeps
its policy from start to stop.

| Policy | Use it for | `CaptureConfig` | `pulsebridge-runtime --wake` |
|---|---|---|---|
| `batch:16` | The default; sustained data from about 1,000 records/s | unset | unset |
| `batch:64` | Lowest CPU use; records become readable later | `wake_policy='batch', wake_batch_records=64, wake_budget_s=.01` | `batch:64:10000` |
| `immediate` | The writer takes each record at once; most CPU, over the 30 % limit | `wake_policy='immediate'` | `immediate` |
| `colocated` | One wake per record at less CPU; native engine only | `wake_policy='colocated'` | `colocated` |

Give `batch:64` its budget too: on the native engine 64 records alone still wait at most 2 ms.
`adaptive` is experimental and not qualified: it does not satisfy the 30 % limit on added CPU.
The `batch` and `adaptive` policies let records wait up to `wake_budget_s` so that one wake takes several.
Records are written in the same order to the same file, and the accounting is unchanged.
The cost is latency: the time from admission to a flush grows from at most the flush
interval to at most the budget plus the flush interval.
`handle.wake_counters()` reports wakes, notifies and batch sizes. For the rules and
measurements, see the [scheduler specification](V85_ADAPTIVE_SCHEDULER_SPECIFICATION.md)
and the [bottleneck analysis](V85_CAPTURE_BOTTLENECK_ANALYSIS.md). `adaptive` is
experimental.

`wake_policy='colocated'` (V8.5 A4, opt-in, native engine only) keeps `immediate`'s one
wake per record but lets the writer wait on the CPU of the last admission, which lowers the
cost of each wake. It is not the default. The Python engine refuses it with `ValueError`,
so with `engine='auto'` and no native engine the capture fails at creation rather than
running under another policy. See the [A4 ADR](V85_A4_ADR.md).

`handle.stage_timing()` reports, for every written record, the time from admission to:

| Stage | Ends when |
|---|---|
| `queue_wait` | the writer takes the record from the queue |
| `write` | its line is in the writer's buffer |
| `flush` | the flush that hands the buffer to the operating system returns; readers can see the record from then |

There is also `sync_ns`, the final `fsync`, which is `None` without `fsync`.

- Each stage has a count, mean, maximum and bit-length histogram.
- Percentiles are the upper bounds of their histogram bucket. A percentile is `None`
  until enough records exist to show it: 1 for p50, 100 for p99 and 1,000 for p99.9.
- Flush times are kept for at most 4,096 records between two flushes. A record beyond
  that is counted in `dropped`, not timed.
- With `stage_timing=False`, nothing is measured and every value is `None`.

The default wheel is pure Python and needs no compiler. To add the native engine:

```sh
python native/build.py                                  # for a source checkout
PULSEBRIDGE_BUILD_NATIVE=1 python -m build --wheel      # a platform wheel
```

The second command fails if the engine cannot be compiled; it never falls back to a
pure wheel. The library has no dependency beyond the C library. One wheel serves all
supported Python versions on its platform, but needs a C library at least as new as
the build machine's, so build on the oldest system you intend to support. See
[status](V84_STATUS.md) for the platforms actually tested.

`CXX` selects another compiler, which must target 64-bit Linux. With a cross-compiler
that can target an older C library, such as [Zig](https://ziglang.org), one machine can
build for others. Name the platform yourself, because the build cannot see it:

```sh
PULSEBRIDGE_BUILD_NATIVE=1 CXX="zig c++ -Wno-unused-command-line-argument -target aarch64-linux-gnu.2.28" \
  python -m pip wheel . --no-deps -w dist -C--build-option=--plat-name=manylinux_2_28_aarch64
```

A library for the wrong machine is refused as `load_failed`.

The C interface in `native/pb_capture.h` is versioned and private to this package.
The version and structure sizes are checked before use, and a mismatch counts as
`incompatible`. Do not call it directly. A capture does not survive `fork`: the
child must not use an inherited handle of either engine.

### Progress (V8.5 A5)

`handle.progress()` returns the counts of this moment, also while the capture runs: records offered, admitted, rejected,
written, flushed, durable, failed, discarded and pending, the queue's high water, the age of the oldest waiting record and
the time under pressure. Reading it never waits for the disk; it holds the capture's lock for one short copy. What each number means, and which sums always hold, is in the
[runtime contract](V85_A5_RUNTIME_CONTRACT.md).

### Threads and states

Two threads touch a native capture. The acquisition thread admits records; one writer
thread, owned by the engine, hashes and writes them. Any thread may ask for status,
stop or cancel. Locks are always taken in this order:

1. the session's sample buffer, which also attaches the capture;
2. the handle's lock, which guards the one argument structure reused by every offer;
3. the engine's lock.

The writer takes only the third, never calls Python and never waits for the GIL, so a
thread holding the GIL can safely wait for the engine's lock. The writer holds that
lock only to take a batch and to count a record, never while hashing or writing.

| From | To | When |
|---|---|---|
| `recording` | `stopping` | stop or cancel was asked for, or a limit or error ended admission |
| `recording`, `stopping` | `complete` | everything admitted is written, flushed and closed, with no error |
| `recording`, `stopping` | `cancelled` | a cancel came before the writer fixed the footer's content; queued records are discarded. A later cancel changes nothing, also after a stop that timed out |
| `recording`, `stopping` | `failed` | the first error is kept; later ones never replace it |
| `stopping` | `incomplete` | a stop ran out of time and the writer finished later without another error |

The last four are final. A stop that times out leaves `stopping`, and the writer keeps
the file.

The cancel boundary is the moment the writer fixes the footer's content, under the
engine's lock, in both engines. Before it, a cancel still discards queued records and
the capture ends `cancelled`, even after a stop that timed out: a timeout isn't an end.
After it, nothing is left to discard, so a cancel changes nothing: a stop that timed
out ends `incomplete`, and an untimed one `complete`. The boundary protects only the
label. A write, flush, sync or close error after it still ends the capture `failed`.

A sample belongs to the capture if its offer takes the engine's lock after
the capture was attached and before a stop does. An engine is freed only after its
writer ended and no handle refers to it. Nothing restarts a capture; a new one needs a
new file.

See [qualification](CAPTURE_QUALIFICATION.md) for the tests and how to repeat them.

## Resource limits

| CaptureConfig field | Default | Valid range |
|---|---:|---|
| max_pending_records | 1024 | integer 1..65536 |
| max_pending_bytes | 8 MiB | integer 1..256 MiB |
| max_record_bytes | 64 KiB | integer 256..65536 |
| max_file_bytes | 256 MiB | integer 1..1 TiB; start additionally requires record bound + 32768-byte control reserve |
| max_duration_s | 3600 | finite positive, at most 86400 |
| flush_records | 64 | integer 1..65536 |
| flush_interval_s | 0.05 | finite positive, at most 60 |
| fsync | false | boolean |
| wake_policy | `batch` | `immediate`, `batch`, `adaptive`, or `colocated` (native only) |
| wake_batch_records | 16 (Python engine with `adaptive`: 64) | integer 1..65536; the batch size, or the adaptive maximum |
| wake_budget_s | engine default: Python 0.010, native 0.002, each capped at `flush_interval_s` | finite positive, at most 60; unless the resolved policy is `immediate` or `colocated`, at most `flush_interval_s` |
| stage_timing | true | boolean |

The native engine reserves its memory at start, including 16 bytes per
`max_pending_records` for admission times and 32 KiB of flush times for stage timing.
After start the writer allocates nothing. Queue count and byte limits include an
in-flight record. Encoded reservation sizes
are conservative logical limits, not exact Python heap/RSS bounds. Queue, record,
file and duration exhaustion use visible fail-stop, never silent drop or indefinite
backpressure. File reservation includes bounded header/footer space. Retained
payloads are copied flat typed primitives, with at most 16 fields and 4096 UTF-8
bytes per string. There is no raw RX capture, arbitrary metadata or user callback.

ReaderLimits defaults are 1 GiB file, 64 KiB line, 16 KiB header, 4096-byte strings,
depth 8 and 128 keys/array entries. All are positive integers, configurable up to
1 TiB, 64 KiB, 16 KiB, 4096, 32 and 1024 respectively. Declared file/line limits
also apply. Parsing bounds a line before decode, nesting before JSON recursion,
integer token length before conversion, and rejects duplicate keys/nonfinite data.
Public immutable record construction permits the reader's maximum depth 32 and
1024 keys/array items; the reader still enforces its selected, usually lower limits
before construction. Unsupported mutable objects, cycles and non-mapping payload
roots are rejected rather than retained in a nominally immutable public value.
Streaming records do not require whole-file arrays. Consumers should iterate to
exhaustion or call verify before relying on whole-file completion/integrity.

## JSONL version 1

Each UTF-8 line is `{ "data": BODY, "sha256": HEX }`, canonicalized with sorted
keys, compact separators and ASCII escapes, then newline. Hash is SHA-256 of the
previous hexadecimal hash as ASCII, newline, and canonical BODY. Initial previous
hash is 64 zeroes. This detects accidental edits/order changes, not malicious
rewriting with recomputed hashes. Golden tests pin bytes and hashing.

The header declares `pulsebridge.capture`, integer version 1, decoded mode, capture
and session UUIDs, positive generation, units, finite file/record limits and the
requested durability flag. Data records carry contiguous positive `seq`, monotonic
host `logical_ns`, matching identities, kind and bounded payload. Logical admission
order is not physical occurrence order across threads.
It also declares Protocol 3, the actual package software version and the host
monotonic admission clock domain. The configuration digest is explicitly null and
device provenance explicitly unavailable; neither is invented from sample labels.
Per-sample source kind remains the actual SDK connection classification.

Samples retain SDK identity fields and host timestamp nanoseconds. Movement is a
signed integer in millionths of a percent (`movement_micro_pct`); latency is rounded
nanoseconds (`latency_ns`). Rounding to scaled integers is explicit quantization,
not lossless reconstruction of arbitrary floating-point values. uint32 wire fields
are checked; other numeric fields are bounded integers. Future browser consumers
must preserve Python's exact integers rather than convert uint64 to JS Number.
No current browser capture ingestion is implemented.

The footer declares coherent terminal counts, cancellation and data completeness.
Missing or loss-declaring footer is incomplete. File verification cannot prove
successful subsequent fsync or close: only the external owner status observes
those outcomes. `synced` means the requested descriptor fsync call succeeded;
there is no directory fsync or universal power-loss guarantee. File close alone
does not imply durability. Flush interval is a batching target subject to scheduler
and filesystem delays, not a hard real-time bound.

Strict readers reject invalid header, version, types, bounds, identities, sequence,
hashes, footer counts, unknown required kinds, missing completion and trailing
content. They do not silently repair malformed values. `legacy=True` explicitly
reads bounded legacy TraceRecorder JSON dictionaries with finite floats, no invented
identity, unverified integrity and no completion claim; the legacy writer is unchanged.

## Recovery and local security

`recover_capture(source, destination=None, limits=ReaderLimits())` reports a bounded
validated prefix, last sequence, byte boundary, reason, source SHA-256 and missing
completion evidence. It stops at the first unverified line and never scans forward
to invent continuity. An optional destination is exclusively created and receives
header/data only, with no completion footer; the report never labels recovery as
an original complete recording. Source is not modified.

Paths are explicit trusted-local paths, with no sandbox-root claim. Parent
directories and filesystem providers must be trusted; final output symlinks and
existing files are refused using exclusive creation, with mode 0600 subject to OS
support. No remote file serving, archive decompression or record-controlled commands
exist. Files and row strings may contain research data; choose paths accordingly.
Concurrent hostile source mutation is not authenticated by a hash chain. Physical
storage, power-loss, ARM64, extended endurance and hosted qualification require
their separately documented evidence. Published V8.3 evidence does not establish
release qualification for the changed V8.4 source.
