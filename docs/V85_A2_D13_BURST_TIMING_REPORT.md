# V8.5 stage A2: burst timing report (V85-D13)

**The native producer is accepted as the generator of the burst workload. The study itself has not
been repeated with it, so V85-D13 stays open for that one step.**

The question was why requests of a burst sometimes start late, and whether the runtime causes it.
Stage A1 left one run of 14 with 4.9 % late requests, unexplained.

## Rules, set before the run

- Burst: 250 requests, 50 µs apart, repeated to 4,000 events. Late means more than 1 ms, as in
  `tools/workload_study.py`.
- 15 pairs on an idle machine: the runtime with its synthetic device, and a bare timer that follows
  the same schedule without the runtime.
- Accepted if **every** valid runtime run has at most 1 % late requests and the causes are recorded.
- A run is invalid only if its session is incomplete. Lateness is never a reason.
- 5 more pairs with two busy processes per CPU are an experiment on the cause, not an acceptance.

## Idle machine

| | Runtime | Bare timer |
|---|---|---|
| Runs, invalid | 15, 0 | 15, 0 |
| Late requests of 60,000 | 11 | 0 |
| Late share, worst run | **0.15 %** (limit 1 %) | 0 % |
| Lateness, median of the runs' p99 | 0.65 ms | 0.56 ms |
| Lateness, largest | 1.21 ms | 1.00 ms |

12 of the 15 runtime runs had no late request; the others had 6, 4 and 1.

## Producer or runtime?

Every sample carries its due time, start and end, so each late request has a recorded cause.

| Cause | Idle | Under load |
|---|---|---|
| The thread was woken late | 2 | 117 |
| Backlog behind a late wake-up | 9 | 7,702 |
| The exchange before it took too long | **0** | **0** |

An exchange with the synthetic device takes 1.3 µs in the median, against 50 µs between requests. No
late request was caused by the runtime's own processing.

## Under load

| Late share | Runtime | Bare timer |
|---|---|---|
| Median of 5 runs | 35.7 % | 19.7 % |
| Worst run | 55.5 % | 22.0 % |

- Competing load alone makes even a bare timer late. One late wake-up delays the rest of its burst,
  because 250 requests are due within 12.5 ms.
- The runtime suffers more than the bare timer. It does more work per request. In the worst run the
  scheduler took the CPU away from it 1,050 times.
- The A1 run with 4.9 % fits this pattern, but it did not record causes. **Load is the likely
  explanation, not a proven one.**

## Status of V85-D13

| Part | Status |
|---|---|
| Native producer that offers the burst on time on an idle machine | Done, rule met |
| Producer lateness measured apart from processing time | Done: `due_ns`, `request_started_ns`, `lateness` |
| Cause of late requests | Late wake-ups by the scheduler |
| Single A1 run with 4.9 % | Not reproduced in 15 runs; cause not proven |
| Burst comparison of the M15 study, repeated with this producer | **Open.** Belongs to stage A8 with the full qualification |

Remaining obligation: repeat the burst workload of the study with the native producer, and report
the late share with each run. A run on a loaded machine must be reported with its lateness.

This is one laptop under WSL2. It says nothing about a dedicated host or hard real-time behaviour.

```bash
python tools/serial_baseline.py --burst --out burst.json
```

Evidence: `a2/measure/m2-burst.json`, with every run.
