# Immutable observability and structured events

Observability is delivered in the published V8.3 baseline, alongside decoded capture,
logical replay, supported faults, diagnostics and the separate Studio interface.
Unpublished V8.4 qualification is source-specific; see [status](V84_STATUS.md).
Protocol 3 and existing `Client.metrics()`/`Client.diagnostics()` are unchanged.
No physical hardware qualification is claimed.

## Public API

```python
from pulsebridge import Client, ClientConfig, EventTimeout, InvalidStateError

with Client(ClientConfig(backend="simulator", boot_wait=0)) as client:
    with client.events(capacity=256) as events:
        sample = client.read_sample(timeout=2)
        snapshot = client.observability()
        print(snapshot.session_id, snapshot.generation, snapshot.health)
        print(snapshot.counters["bytes_rx"])
        print(snapshot.metrics.delivered, snapshot.queue.high_water)
        print(snapshot.rolling_rates["samples_delivered"].per_second)
        try:
            event = events.get(timeout=0)
            print(event.event_seq, event.kind)
        except EventTimeout:
            pass
        # InvalidStateError means the generation ended and pending events drained,
        # or this subscription was explicitly cancelled.
```

`observability()` returns an immutable, slotted `ObservabilitySnapshot`.
Counters, timings, rates, health evidence and availability are read-only detached
maps; nested values and the copied `SampleMetricsObservation` are frozen/slotted.
Retained snapshots do not change with subsequent acquisition. Existing `Metrics`
is not modified: snapshot sample values have the same eight named fields, but
use a separate immutable value type. New observation types are exported from
the installed package as well as `pi` during source development.

Each open creates a new UUID session identity and increasing Client generation.
Connections/reconnections inside that generation retain its identity. A snapshot
racing restart can return the captured old generation, never a mixture with a
replacement's sample queue. Lifecycle, transport counters and sample state are
observed at separate boundaries: this is not a globally atomic transaction.
The sample metrics/queue pair is copied coherently under the existing buffer
condition and State lock. A slow snapshot sorts bounded timing copies outside
those locks. It may still contend briefly while copying observations.

## Counters and populations

| Identifier | Unit and increment boundary |
|---|---|
| `bytes_rx` | Bytes actually returned by valid bounded transport reads, including control traffic; empty timeout reads add zero |
| `bytes_tx` | Actual successful write progress, including partial progress before a later failure and initial control delimiters |
| `frames_tx` | Complete known handshake or request writes; not initial delimiter bytes or partial messages |
| `frames_valid` | CRC/format and request/boot/sequence-accepted responses, before downstream analysis; not all raw wire frames |
| `integrity_failures` | Existing decoder CRC-rejection events, not a physical cable diagnosis |
| `decode_failures` | Existing format/framing rejection events; lost framing can prevent an exact bad-frame count |
| `stale_replies` | Existing nonce/request/boot identity rejections |
| `duplicate_frames` | Exactly repeated sequence identities; out-of-order rejections are not counted as exact duplicates |
| `sequence_gaps` | Inferred missing sequence positions; not proof of physical packet loss |
| `requests` | Issued sample request attempts, before the write; handshake is separate |
| `timeouts` | Exhausted response waits, excluding cancellation |
| `connection_attempts` | Worker link/open attempt entries, including a failing custom factory |
| `connections` | Successful negotiations, published before readiness is signaled |
| `reconnect_attempts` | Every attempt after the first within the generation |
| `disconnections` | A ready attachment lost during acquisition; intentional close does not add a failure |
| `transport_failures` | Actual caught OSError/serial transport exceptions; a three-timeout recovery trigger is not counted again as a distinct IO failure |

Legacy error totals remain legacy notification counts, not a sum of mutually
exclusive new categories. Local ValueError processing/configuration recovery is
an `operation_failure` event, not fabricated transport IO. Successful reconnects
remain visible as existing `snapshot.metrics.reconnects` (successful connections
minus one). Unsupported-message counts, exact invalid-wire-frame totals,
effective payload bytes and physical one-way latency are unavailable when the
existing parser/clock does not establish them; consult `snapshot.availability`.

Sample-stage accounting is separate. Existing `metrics.accepted` counts samples
processed into the handoff stage, including later drop-new overflow:

```
accepted = queued + delivered + dropped + discarded
```

`queue.offered` counts nonclosed push calls; direct internal buffer pushes are
not protocol decode observations. Public acquisition uses publish/State.add and
then push. Queue capacity, occupancy/high-water, drops and close discards keep
the existing policy. `samples_decoded` rate uses identity-accepted responses;
accepted and delivered rates use their own handoff boundaries. No equation
equates bytes, decoded frames, analyzed samples and delivered samples.

New integer counters saturate at uint64 and latch `overflowed_counters`; dependent
rates become unavailable. Old State/Metrics counters retain their old semantics.
Unobserved values are not represented as a measured zero.

## Timing and throughput

All durations are integer nanoseconds. `read` surrounds actual read calls (which
can include blocking/waiting); `parser` surrounds decoder feed/classification;
`request_classification` runs from before request write to successful analysis
completion, including transport waits and host work; `queue_residence` measures
buffer insertion to extraction. Delivery is not arbitrary later caller work.
Parser rejection paths and successful-response timings have different populations.
No device clock is subtracted from a host clock.

Each timing holds at most 2000 observations. Recent count/min/max/sum and exact
nearest-rank p50/p90/p95/p99 describe that ring; recent mean is sum/count when
count>0. Separate generation totals have their own count/min/max/sum and overflow
flag. P99.9 remains unavailable because a 2000-value ring cannot provide the
required 10000-observation population. `window_ns` is the span of observation
timestamps, not the sum of durations. Empty populations have unavailable values.

`rates` are generation-lifetime counts divided by elapsed monotonic time,
including negotiation/reconnection. Close freezes their elapsed denominator.
`rolling_rates` use ten fixed 100ms buckets: current partial bucket plus nine
previous buckets, a mature observed interval from 900ms to just under one second.
Idle rates decay to zero; zero elapsed and the unopened generation0 are unavailable.
Each rate includes count, actual window_ns and per_second. No unbounded list of
per-sample throughput timestamps is retained. Report rate/window together rather
than calling this an exact sliding-second event log.

Health is a projection of existing facts, not another session state machine:
known fatal failure takes precedence; otherwise closed/stopping/opening map to
stopped/stopping/starting; an open disconnected worker is reconnecting, stale or
no-valid-data is degraded, and a ready current attachment is active. Evidence
includes connected/worker_alive, last activity age, finite link label and timeout
count. `lifecycle` retains the original closed/opening/open/closing values.
Source kind describes the latest successfully negotiated attachment, or the
configured intent while none has negotiated. A generation may contain reconnect
traffic from more than one source: top-level source is not per-frame provenance.
Process CPU/RSS/thread/FD metrics remain unavailable in this SDK snapshot; no
new monitoring thread or heavy dependency was added. Benchmarks measure them
externally with their actual platform scope.

## Structured events and ownership

Each event has schema1, session UUID, generation, event_seq, logical_ns, finite
kind/component/severity/reason and bounded immutable details (currently optional
positive `count` only). No raw packets, arbitrary exception text, credentials,
paths or user-provided logging callbacks are included. Logical time is admission
time since the generation origin; sequence breaks ties. It is not UTC or a
globally ordered physical observation timestamp.

Events include starting/active/stopping/stopped, transport opening/opened/failure,
reconnect started/completed, worker failure, first sample-queue overflow, and
operation failure. Existing logging remains separate, with its existing local
trust and storage limitations. There is no new disk logger or callback dispatcher.

Each store keeps the latest32 events. `events(capacity=256)` seeds a subscription
with that retained history in sequence order, then enqueues future events.
History evicted before subscription is not guaranteed delivery; sequence gaps
identify missing earlier records. Capacity is1..4096 and at most8 active
subscriptions exist per generation. Admission is drop-new and never waits for
consumer progress. Small capacity may reject catch-up history as well as future
events; check status rather than assuming startup was delivered.

Subscription status distinguishes offers (named generated), admitted, delivered,
dropped, pending and discarded. Offers include historical replay into that
subscription, not global generation event production:

```
generated = admitted + dropped
admitted = delivered + pending + discarded
```

`get(timeout=None)` is an explicitly blocking consumer call; finite nonnegative
timeouts are supported, zero polls. Timeout raises EventTimeout. Store close
wakes waiters and allows admitted pending events to drain, then InvalidStateError.
Subscription close discards pending values, releases the slot, and wakes waiters.
Neither close owns/closes the transport. A restart never retargets an old
subscription to the new generation. User exceptions after get() execute entirely
outside acquisition. There is no callback registration API to fail inside the
communication thread.

The existing lock order buffer condition → State.lock remains. Observation
operations acquire only their generation store condition, never reverse into
Client/State/buffer, never perform IO and never call an arbitrary observer.
Worker joins occur outside these locks. Retained snapshots/subscriptions do not
own retired worker/adapter resources.

## Qualification boundaries

See the external Phase1 qualification package for exact candidate fingerprint,
test/coverage/compatibility counts, paired performance results and gate statuses.
Performance overhead has not been certified by a physical hardware benchmark.
Capture/replay security, firmware changes, hosted CI and hosted ARM64 are outside
this local Phase1 authorization. Existing recorder limitations and V8.2 release
triage remain separate; the observability foundation does not fix recorder loss.
