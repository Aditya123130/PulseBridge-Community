# Deterministic decoded replay

Replay contract version 1 reads complete decoded capture schema 1 files. It does
not replay UART bytes, drive the Protocol 3 parser, rerun an analysis algorithm,
or reproduce physical timing. This contract is delivered in V8.3; unpublished V8.4
performance work is tracked in [status](V84_STATUS.md). Historical capture overhead
figures refer to their original software workloads, not a current device benchmark
or a universal overhead bound.

```python
from pulsebridge import ReplaySession, ReplaySource

with ReplaySession(ReplaySource('recording.jsonl')) as replay:
    replay.start()
    while (event := replay.read(timeout=5)) is not None:
        print(event.record.seq, event.record.logical_ns, event.elapsed_ns,
              dict(event.record.payload))
    assert replay.status().complete
```

`ReplaySource` is a trusted-local path descriptor. `prepare(timeout=5)` copies
the bounded regular input into an exclusively owned private temporary directory,
checks device/inode/size/mtime/ctime around the copy, hashes the copied bytes and
exhausts the existing strict capture validator before exposing output. The
original can subsequently change without changing this run. Symlinks and FIFOs
are rejected where no-follow support is available. This does not authenticate
input against a malicious filesystem or privileged process. Integrity is not
authorship. Snapshots are temporary, not an fsynced archival copy.

Incomplete, recovered and legacy files are rejected before execution. Partial
replay is an explicitly deferred optional extension; no missing data or timing is
invented. Validated source provenance includes its SHA-256, byte length, capture
and acquisition-session UUIDs, original generation, schema/mode and completion.
Replay has a separate UUID and run_generation=1. Owners are single-use: a new run
requires a new ReplaySession. Old workers cannot retarget a replacement owner.

The states are created, preparing, ready, running, paused, exhausted, completed,
cancelled, failed and closed. `prepare` is legal only from created. `start` (also
`resume`) runs from ready/paused; `pause` freezes admission at the condition-lock
boundary, while already queued output remains readable. `step(timeout=5)` admits
one source record then pauses, including recorded lifecycle events. End-of-stream
may require one further step to discover it. `advance_to(logical_ns, timeout=5)`
admits all records through an inclusive absolute recorded timestamp and pauses
before a later record; use a concurrent consumer when this exceeds queue capacity.
Bounded controls are serialized; a second pending control is rejected rather than
arbitrarily reordered. A timed-out control remains owned and may later finish;
cancel explicitly to stop it. `start` does not promise consumer completion.

Origin is the first selected source timestamp, known after preparation (None for
an empty capture). The event clock is None until first admission, then the last
admitted source logical_ns. elapsed_ns is exactly logical_ns minus origin_ns.
Equal timestamps preserve contiguous sequence order. No wall-clock pacing,
floating-point time, clamping or sleeping across logical gaps is used. An advance
horizon is not an invented event timestamp. Values are uint64; configured maximum
duration limits the last-minus-first delta. Recorded cancelled lifecycle payloads
are data, not commands to the replay owner.

`ReplayConfig` defaults:1024 queued records,8MiB accounted source-line bytes,
1,000,000 eligible records, uint64 logical span and existing ReaderLimits
(1GiB file,64KiB line,16KiB metadata,4096-byte strings, depth8,128 keys/array
entries). A single output larger than the queue byte budget rejects preparation,
preventing an unfulfillable wait. Limits validate before resources. One extra
bounded reader record may be staged outside the queue; parser/header/footer and
temporary codec buffers are separately bounded. Encoded source-line bytes are
not a Python heap/RSS ceiling or the size of the ReplayEvent wrapper. No history
or unbounded scheduler/command queue is retained. Queue pressure backpressures
execution; it does not drop records or allocate a growing backlog.

Status provides validated records/copy bytes during preparation. Eligibility is
unknown until full validation succeeds. Execution records_read includes a
possible lookahead; processed=admitted means placed once into the output queue.
At coherent status boundaries after preparation, with S=eligible:

```text
S = not_executed + admitted
admitted = delivered + discarded + pending
pending = queued outputs
```

No filtering or post-validation record-rejection population is implemented.
A staged record remains not_executed until admitted. delivered means returned by
read, not processed by user code. Consumer exceptions must exit the context or
call close; there are no arbitrary consumer callbacks. Exhausted means the
selected input was consumed; complete additionally requires successful cleanup,
no errors/cancellation and every output delivered. Empty input can complete with
no clock or output. Cancellation discards queued output and preserves the
untouched suffix; previously delivered output cannot be revoked.

read returns None at clean terminal exhaustion/cancellation and raises
ReplayTimeout on a finite empty-queue wait or ReplayError on failure. Invalid
states raise ReplayError; invalid numeric bounds reject bool, NaN/infinity and
out-of-range values. Errors remain sanitized status codes, with separate primary,
shutdown and cleanup diagnostics. close(timeout=5) is idempotent. It never kills
a blocked filesystem operation. A timeout retains the worker/resources; call
close again. Snapshot and iterator cleanup are attempted independently, failed
resources remain owned for retry, and cleanup failure cannot become complete.
No filesystem or external callback executes under the owner's condition mutex.

Deterministic projections include source identity/digest, sequence, kind,
logical time and exact integer payload. Exclude independent replay UUIDs and
wall durations from equality; retain them as observations. Physical hardware,
ARM64 and hosted qualification of this integrated source remain unverified.
