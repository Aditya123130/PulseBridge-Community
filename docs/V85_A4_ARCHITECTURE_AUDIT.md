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
