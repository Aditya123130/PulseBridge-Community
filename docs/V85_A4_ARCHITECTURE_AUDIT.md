# V8.5 A4: capture architecture audit

Read from `native/capture_engine.cpp` and `pi/capture.py`. The master plan's language boundaries are unchanged: C++20 data plane, Python as
optional SDK, reference and fallback.

## 1. Native immediate

```mermaid
sequenceDiagram
  participant P as Producer
  participant Q as Bounded queue (one mutex)
  participant W as Writer (other CPU)
  P->>Q: encode and admit one record
  P-->>W: notify (writer is almost always asleep)
  W->>Q: swap the queue buffers
  W->>W: SHA-256 chain, append to 8 KiB buffer
  W->>W: write() at 8 KiB, 64 records or 50 ms
```

## 2. Native colocated

```mermaid
sequenceDiagram
  participant P as Producer on CPU n
  participant W as Writer moved to CPU n
  P->>P: encode, admit, release the mutex
  P-->>W: notify on the same CPU, no interrupt to another CPU
  Note over P,W: The writer runs when the producer sleeps or the scheduler switches
```

## 3. Batch

```mermaid
flowchart LR
  A[admit] --> B{writer asleep and<br/>batch full, half-full queue<br/>or no deadline set?}
  B -- yes --> N[notify] --> T[take whole queue]
  B -- no --> D[deadline: oldest record + budget] --> T
  T --> L[linger one budget if 2 or more were taken]
```

## 4. Adaptive

```mermaid
flowchart LR
  G[admission gap] --> E[EWMA, weight 1/64] --> Q[records expected in half a budget]
  Q --> H{32 admissions since last change<br/>and outside the hysteresis band?}
  H -- yes --> C[at most double or halve]
  H -- no --> K[keep target]
  G --> I{idle gap?} -- yes --> O[target 1; restore after the pause]
```

## 5. Python capture path

```mermaid
flowchart LR
  P[Producer: exchange, analyse, publish] -->|condition lock| D[deque of records]
  D -->|one record at a time| W[Writer: encode, SHA-256, buffered write]
  P --> A[SampleBuffer] --> C[Application consumer]
  G((Interpreter lock)) -.-> P & W & C
```

## 6. Python and native boundary

```mermaid
flowchart LR
  PY[Python host] -->|C ABI 2 through ctypes, one call per record| E[Native engine]
  E -->|status and counters, copied under the mutex| PY
  RT[Native runtime] -->|direct C++ call| E
  E -. never calls back, never needs the interpreter lock .-> PY
```

## 7. Record life cycle

```mermaid
stateDiagram-v2
  [*] --> Offered
  Offered --> Rejected: limit reached, the capture ends
  Offered --> Admitted
  Admitted --> Discarded: cancel or failure
  Admitted --> Written: chained and in the writer's buffer
  Written --> Flushed: write() returned, visible to readers
  Flushed --> Durable: fsync at the end, if requested
  Admitted --> Failed: write error
```

`offered = admitted + rejected` and `admitted = written + failed + discarded + pending` hold at every status call.

## 8. Synchronization and ownership

```mermaid
flowchart TB
  subgraph M[Under the mutex]
    I[incoming buffer, counters, wake policy, waiting flag, stage histograms]
  end
  subgraph S[Writer thread only]
    O[outgoing buffer, line, chain digest, output buffer, file descriptor]
  end
  M -->|swap| S
```

## 9. Where the CPU time goes (`immediate` adds about 61 µs per event in the closed loop)

```mermaid
flowchart LR
  X[Producer's cross-CPU wake<br/>34 to 38 µs] --> Y[Writer wake and sleep] --> Z[Encode about 0.6 µs] --> H[SHA-256: 4.0 µs portable, 1.0 µs with instructions] --> F[write: 0.08 calls per record]
```

## What to keep

| Part | Decision | Reason |
|---|---|---|
| One mutex, two swapped buffers, one writer | Keep | Not a measured bottleneck; invariants are simple and tested |
| No allocation in `offer` | Keep | Verified by the fault check |
| Wake only a sleeping writer | Keep | Same principle as Disruptor, Folly and libzmq |
| Hash chain and format | Keep | Compatibility; only its computation changed |
| Colocated as opt-in | Keep | Passes the CPU limit; its scheduling delay is documented |
| Python writer draining record by record | Keep | Alternatives worsened the median or let the queue grow |
| `immediate` with a cross-CPU wake per record | Weak point | Cannot meet 30 % with this structure; see the A2-F1 report |

# Whole-path audit (fundamental architecture campaign, `0fa4bd3`)

The part above covers the capture engine. This part covers the whole path from the transport to durable storage, read from
`native/runtime/{runtime,session}.cpp`, `native/capture_engine.cpp`, `pi/transport.py` and `pi/capture.py`. Costs are from this
host (WSL2, exploratory). The comparison and the recommendation are in the [topology decision](V85_A4_EXECUTION_TOPOLOGY_DECISION.md).

## A. Execution contexts

```mermaid
flowchart LR
  subgraph N[Native runtime process]
    AC[pb-acquire thread:<br/>write request, read, parse, check, analyse, offer]
    WR[capture writer thread:<br/>encode, SHA-256, write, fsync, close]
    HO[host threads: start, stop, read, status]
  end
  subgraph P[Python host]
    SW[SerialWorker thread] --> CW[pulsebridge-capture thread]
    SW --> OW[output-writer thread]
    SW --> APP[application thread]
  end
  AC --> WR
  AC --> HO
```

## B. Record and buffer ownership

```mermaid
flowchart LR
  R[Receive buffer<br/>owned by the session] -->|copied into| S[pb_rt_sample<br/>on the acquisition stack]
  S -->|copied under the engine mutex| I[incoming queue]
  S -->|copied under the runtime mutex| Q[host sample queue]
  I -->|buffers swapped, no copy| O[outgoing batch<br/>writer only]
  O -->|framed line| B[8 KiB output buffer<br/>writer only]
  B -->|write| K[kernel page cache]
  Q -->|copied by pb_rt_read| H[host buffer]
```

## C. Communication between CPUs

```mermaid
sequenceDiagram
  participant A as Acquisition CPU
  participant K as Kernel
  participant W as Writer CPU (idle)
  A->>A: admit, clear waiting flag
  A->>K: futex wake, one per record in immediate
  K-->>W: interrupt to another CPU
  W->>W: leave idle, take the mutex, swap, frame
  W->>K: futex wait, sleep again
  Note over A,W: About 52 of 59 us per record are this exchange, not work on the record
```

## D. Synchronisation boundaries

```mermaid
flowchart TB
  RM[Runtime mutex: metrics, state, host queue] -->|held while calling offer| EM[Engine mutex: admission, counters, incoming queue]
  EM --> CV1[writer condition variable]
  RM --> CV2[readable condition variable, only with a waiting reader]
  ST[stop token: eventfd and flag] --> AQ[acquisition wait]
```

The runtime mutex is held during `offer`. Anything slow inside `offer` therefore also delays `stop`, `status` and `read`. This is why
storage work must not move into `offer`.

## E. Timing points

```mermaid
flowchart LR
  T0[T0 received] --> T1[T1 parsed] --> T2[T2 classified] --> T3[T3 admitted] --> T4[T4 written to the kernel: readable] --> T5[T5 synced: durable]
```

T4 is reached at 8 KiB, 64 records or 50 ms, whichever comes first, under **every** policy including `immediate`. T5 exists only at the
end of a capture and only with `fsync`.

## F. Storage and durability

```mermaid
stateDiagram-v2
  [*] --> Staged: framed, in process memory
  Staged --> Kernel: write returned
  Kernel --> Durable: fsync at the end
  Staged --> Lost: process killed
  Kernel --> LostPower: power loss before fsync
```

## G. Python and native transitions

```mermaid
flowchart LR
  E1[Python transport and Python capture] -->|0 crossings| E1
  E2[Python transport and native capture] -->|1 ctypes call per record| X[pb_engine_offer]
  E3[Native runtime, Python as reader] -->|1 ctypes call per wake, many samples| Y[pb_rt_read]
```

## H. Failure and recovery

```mermaid
flowchart TB
  F1[Reply missing or damaged] --> C1[counted; third silent request ends the native session as link lost]
  F2[Device session expired by a long pause] --> C2[new handshake, new nonce, same capture]
  F3[Queue, byte, file or time limit] --> C3[offer refused, capture closed, acquisition goes on]
  F4[Write, flush, sync or close error] --> C4[first error kept, queued records counted as discarded or failed]
  F5[Stop] --> C5[admission closes, queue drained, footer, close]
  F6[Cancel] --> C6[queue discarded and counted]
  F7[Python: link lost] --> C7[Python transport reopens and negotiates again]
```

## What each boundary costs, and whether it is needed

| Boundary | Measured cost | Essential? |
|---|---|---|
| Acquisition thread separate from the storage thread | none by itself | **Essential.** `write`, `fsync` and `close` can block for an unbounded time |
| One cross-CPU wake for every record | about 52 µs CPU per record on both CPUs together | **Historical.** The writer once had to do the work of each record. Nothing outside the engine can observe that wake: the record still becomes readable only at the next flush |
| Hashing and framing on the writer | 1.0 µs with SHA instructions, 4.0 µs without, 0.6 µs for encoding | **Historical.** Any single thread may do it, in admission order |
| Engine mutex | not a measured bottleneck | Essential for status, stop and limits; a lock-free queue was rejected earlier |
| Copy into the engine and into the host queue | below 0.1 µs | Essential: each consumer owns its records |
| Output buffer and flush rule | 0.08 writes per record | Essential for CPU; its 50 ms are what delays visibility for sparse data |
| Runtime mutex around `offer` | none while `offer` is short | Accept; forbids storage work inside `offer` |
| ctypes call per record (Python transport, native capture) | paid once per record | Historical: disappears when the native runtime owns the session |
| Interpreter lock shared by producer, consumer and writer | the Python p50 and late-start findings | Essential to the pure-Python fallback, avoidable otherwise |
