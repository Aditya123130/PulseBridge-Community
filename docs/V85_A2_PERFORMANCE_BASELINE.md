# V8.5 stage A2: performance baseline

**Provisional development measurements from one laptop (WSL2, 16 CPUs, g++ 15.2).** The device is
software behind a pseudo-terminal. No figure is the bandwidth or latency of a serial line, a USB
adapter or an ESP32, and none is a hard real-time guarantee.

The rules were written before the runs. Every run and round is kept.

```bash
python native/build.py
python tools/serial_baseline.py --out transport.json
python tools/serial_baseline.py --capture --out capture.json
python tools/serial_baseline.py --burst --out burst.json
```

## Native transport against the Python transport

Same software device, same protocol, one request at a time, as fast as possible. Medians of 5 rounds
in rotating order: 20,000 events per native session, about 5,000 per Python session.

| | Native | Python | Python with native parser |
|---|---|---|---|
| Events per second | **3,317** | 2,487 | 2,482 |
| Process CPU per event | **121 µs** | 263 µs | 259 µs |
| Peak memory of the process | 2.8 MiB | 33.3 MiB | 33.5 MiB |

**The native transport handles 33 % more events per second with 54 % less CPU.** This is the benefit
the plan asks for. A faster parser alone gives Python almost nothing, because the parser is not
where the time goes.

Limits of the comparison: the Python process also runs its normal state and analysis for Studio, and
the memory was measured in different sessions. On a real line the wire and the board dominate the
time per event, so the gain in events per second will be smaller. The gain in CPU should remain, but
that has not been measured.

## Input behaviour, closed loop

| | Whole replies | Replies in fragments of up to 11 bytes |
|---|---|---|
| Reads per event | 1.00 | 1.01 |
| Bytes per read | 34.0 | 33.5 |
| Received bytes per second | 112,786 | 112,352 |
| Times the process slept, per event | 2.0 | 2.0 |
| Acquisition thread CPU per event | 107 µs | 108 µs |
| Timeouts | 0 | 0 |

The kernel joins fragments that arrive close together, so this device seldom causes a partial read
in the closed loop. The split tests force them.

## Where the time of an exchange goes

15,000 exchanges at 1,000 per second, from the timestamps in each sample.

| Part | Median | p95 | p99 | p99.9 | Largest |
|---|---|---|---|---|---|
| Producer lateness, before the exchange | 55 µs | 83 µs | 121 µs | 224 µs | 707 µs |
| Writing the request | 42 µs | 47 µs | 84 µs | 118 µs | 186 µs |
| Terminal layer, device and wake-up | 210 µs | 273 µs | 344 µs | 476 µs | 703 µs |
| **Parser, CRC, checks, analysis** | **0.7 µs** | 0.9 µs | 1.2 µs | 5.5 µs | 8.2 µs |
| Whole exchange | 252 µs | 328 µs | 409 µs | 533 µs | 788 µs |

The runtime's own processing is 0.3 % of an exchange. The rest is system calls, the terminal layer,
the scheduler and the device process. The time from arrival to `read` cannot be separated from the
terminal layer here.

## CRC, 32 bytes

| Method | Time | Per byte |
|---|---|---|
| Bit by bit | 543 ns | 17.0 ns |
| One table | 134 ns | 4.2 ns |
| Eight tables | **33 ns** | 1.0 ns |
| Carry-less multiplication | 42 ns | 1.3 ns |

For frames this short the special instruction is not faster than eight tables. No method was changed.

## Start, stop, cancellation

Five rounds, so only the median and the largest value are given.

| | Median | Largest |
|---|---|---|
| Start until running | 2,284 ms | 2,285 ms |
| Stop until terminal | 0.15 ms | 0.29 ms |
| SIGTERM to exit, while waiting | 1.6 ms | 1.8 ms |
| SIGTERM to exit, during the start | 1.8 ms | 2.1 ms |

The start is almost only the wait of 2.2 s and 80 ms that the firmware's session rules need. The
synthetic device of stage A1 starts in 0.2 ms.

## Cost of a capture

Closed loop, 12 rounds with three sessions of 8,000 events each. The bound is the one-sided 95 % bound
of the paired median, the statistic of the V8.5 capture benchmark.

| Bound (median) | `immediate`, the runtime's default | `batch` | Limit |
|---|---|---|---|
| Throughput loss | 12.4 % (11.4 %) | **2.6 %** (1.5 %) | 15 %, preferred 10 %, stretch 5 % |
| Added process CPU | **52.1 %** (49.7 %) | 15.2 % (12.9 %) | 30 % |
| Added CPU of the acquisition thread | 37.3 % (34.9 %) | 5.7 % (4.0 %) | — |

- **`immediate` is above the CPU limit on this path.** `batch` meets both limits, also the stretch goal
  for throughput.
- The cause is the wake-up: at about 3,000 events per second `immediate` wakes the writer thread for
  every record.
- The formal budgets were qualified in stage A0 on another path, the Python host with a loopback
  device. This result does not replace that one, and it is not an acceptance of the runtime either.
- The policy did not change, because the owner kept it for stage A4. Until then use `--wake batch` when
  CPU matters.
- One `immediate` round of 12 was far slower (45 % loss). It is included.

At a fixed 3,000 events per second, medians of 3 rounds:

| | No capture | `immediate` | `batch` |
|---|---|---|---|
| Process CPU per event | 133 µs | 183 µs (+38 %) | 149 µs (+12 %) |
| Acquisition thread CPU per event | 117 µs | 145 µs | 121 µs |
| Records written, rejected | — | 6,001, 0 | 6,001, 0 |

Durable storage (`fdatasync`) is not part of any figure here; its cost was measured for the capture
engine in the V8.5 campaign.

## Stage A1 figures on the stage A2 source

One run of `tools/runtime_baseline.py` on commit `acdc1fa`, idle machine, synthetic device. The
qualified commit has the same `native/` and `pi/` content.

| | Stage A1, two runs | Stage A2 |
|---|---|---|
| Runtime overhead per event | 204–206 ns | 213 ns, pairs from 166 to 298 |
| `start` until running, without and with a capture | 208–213, 393–395 µs | 172, 344 µs |
| Process CPU per event at 3,000 events/s, no capture | 78–81 µs | 80 µs |
| The same with `immediate`, with `batch` | 142–143, 94–97 µs | 143, 98 µs |
| Peak memory over an idle process, with a capture | 0.7 MiB | 0.7 MiB |
| Late bursts, worst of 7 runs | 4.9 % and 0 % | 0 % |

The overhead is 7 to 9 ns higher, less than the spread between pairs. One run cannot tell a small cost
from noise, so no claim is made in either direction.

## Conditions

| Item | Value |
|---|---|
| Source | `native/` and `pi/` identical to the qualified commit; checksums in `a2/measure/m2-source.sha256` |
| Load before the run | 1.47 at the start check, limit 1.5. The tool then compiles its programs and recorded 1.72 |
| First attempt, `m1` | Stopped: it stood still because of defect [A2-02](V85_A2_DEFECT_REGISTER.md). No result |
| Evidence | `a2/measure/` |
