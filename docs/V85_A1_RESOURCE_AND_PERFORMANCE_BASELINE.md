# V8.5 stage A1: resource and performance baseline

**These are provisional development measurements from one laptop (WSL2, 16 CPUs, g++ 15.2).** The
device is a software fixture in the same process. Nothing here is a hardware, hosted or
dedicated-host result, and A1 does not claim any V8.5 performance target.

Commit `a37188cf67985718a9ea6da59d9e15db02aa3269`, two runs on an idle machine, one after the other.
The qualified commit `8469c3d` has the same `native/` and `pi/` content.
The tool marks both `dirty`: only files in `docs/` differed. Ranges are the medians of both runs.

```bash
python tools/runtime_baseline.py --out baseline.json
```

## Lifecycle cost (microbenchmark)

2,000 lifecycles without a capture and 500 with one, in one process.

| Step | Median, no capture | Median, with capture | Largest p99 |
|---|---|---|---|
| `create` | 9.6–9.8 µs | 10.1 µs | 30 µs |
| `start` until running | 208–213 µs | 393–395 µs | 581 µs |
| Stop until terminal | 123–125 µs | 199–210 µs | 378 µs |
| `destroy` | 8.4–8.5 µs | 10.1–10.9 µs | 84 µs |

## Stability over repeated lifecycles

| | No capture, 2,000 | With capture, 500 |
|---|---|---|
| Memory after 25 % | 2,972–3,024 KiB | 3,104–3,124 KiB |
| Memory at the end | 3,004–3,056 KiB | 3,104–3,124 KiB |
| Threads, descriptors at the end | 1, 3: as at the start | 1, 3: as at the start |

The 32 KiB growth without a capture is under 0.02 KiB per lifecycle and stops after 75 %. This is not
an endurance result; E1 for the runtime belongs to stage A5.

## Cost per event (microbenchmark)

Closed loop, 400,000 exchanges, 12 alternating pairs. The floor is the same device and data plane in
a plain loop, without the runtime.

| | CPU per event |
|---|---|
| Floor | 649–653 ns |
| Runtime | 857–861 ns |
| **Runtime overhead** (paired) | **204–206 ns**, pairs from 186 to 234 ns |

The overhead pays for locks, the host queue, metrics, clocks and a host thread that reads.

## CPU and memory at 3,000 events/s (synthetic workload)

Five rounds of 6,000 events, order alternating.

| | No capture | Capture, `immediate` | Capture, `batch` |
|---|---|---|---|
| Process CPU per event | 78–81 µs | 142–143 µs | 94–97 µs |
| Of that, acquisition thread | 62–65 µs | 102 µs | 65–66 µs |
| Threads | 2 | 3 | 3 |
| Peak memory over an idle process | 0.6 MiB | 0.7 MiB | 0.7 MiB |
| Samples dropped | 0 | 0 | 0 |
| Records in the file | — | All 30,005 | All 30,005 |

- Most CPU here is the cost of sleeping until the next request is due, not of the runtime's work.
- With `immediate`, capture raises process CPU by about 75–82 %; with `batch`, by about 20 %. This is **not**
  the CPU budget of 30 %, which is defined for the closed-loop host path with a loopback device. It
  shows that on a path this cheap the wake policy decides the cost. It is input for stage A4.

## Allocation

| | Allocations on the acquisition thread after start |
|---|---|
| No capture | 0 |
| With a capture | 32 here, 14 to 15 on a hosted x86-64 runner (finding A1-04, stage A3) |

Counted by `tests/native/runtime_check.cpp`. It fails if the first number is not 0 or the second
reaches 64. The second hardly depends on the length: 1,500 and 6,000 samples were compared.

## Budgets that A1 can check

| Budget | Limit | Measured | Result |
|---|---|---|---|
| Threads without, with capture | 2, 3 | 2, 3 | Met |
| Memory over an idle process | 16 MiB | 0.7 MiB | Met |
| No allocation after start, acquisition thread | 0 | 0 without a capture, 32 with | **Met without a capture only** |
| Capture loss, capture CPU | 15 %, 30 % | Not measured on the runtime | Stages A2 and A4 |
| Studio cost | 5 % | — | Stage A7 |
| Memory growth over one hour | 1 MiB/h | — | Stage A5 |

## V85-D13: burst workload

The runtime's producer sends the burst schedule (250 requests, 50 µs apart) from its own thread. Late
means more than 1 ms after the request was due. Seven runs of 4,000 events in each baseline:

| | Baseline 1 | Baseline 2 |
|---|---|---|
| Late share, median | 0 % | 0 % |
| Late share, worst run | **4.9 %** | 0 % |
| p99 lateness, median | 0.34 ms | 0.30 ms |

For comparison, the Python harness had medians of 0.6 % to 13.9 % with the Python engine. The native
producer is clearly closer, but one run of 14 was 4.9 % late. **D13 stays open.** The study's own
harness has not been moved to this producer, and the cause of that run is not known.

## V85-D22: median latency cost of batching

Not addressed in A1, as decided. The runtime uses the native engine, whose default stays
`immediate`. The obligation remains with stage A4.
