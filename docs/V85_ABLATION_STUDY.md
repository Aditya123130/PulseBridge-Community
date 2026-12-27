# V8.5 ablation study: what each part of the adaptive wake policy contributes

> **Later change (stage A0, commit 0c4dcbf):** the owner chose option B. The Python engine now defaults to
> `batch` (64 records, 10 ms); the native engine keeps `immediate`. This document describes the
> state before that. See the [O2 findings](V85_A0_O2_D18_FINDINGS.md).

This study reads the same 448 runs as the research report
([V85_RESEARCH_REPORT.md](V85_RESEARCH_REPORT.md), section 8). Those runs were taken
at commit ca6ee95 with the registered harness `tools/workload_study.py`. No other runs
were taken and nothing was re-run. Every figure is the median over 8 rounds on one WSL2
host. Figures are **provisional**: they compare arms with each other, not with any
acceptance threshold.

## Arms as ablations

The adaptive policy (`adaptive:64:10000`; see
[V85_ADAPTIVE_SCHEDULER_SPECIFICATION.md](V85_ADAPTIVE_SCHEDULER_SPECIFICATION.md))
combines three mechanisms:

1. **Batching.** It wakes the writer once per group of records.
2. **A size target.** The batch size follows the arrival rate: half the 10 ms budget
   divided by the smoothed gap between arrivals, capped at 64.
3. **Collapse.** At low rates the target falls straight to 1.

Each other arm removes some of these mechanisms:

| Arm | Batching | Rate-following target | Collapse at low rate |
|---|---|---|---|
| immediate (V8.4 behaviour) | no | no | (always 1) |
| batch:16:2000 | yes, 16 or 2 ms | no | no |
| batch:64:10000 | yes, 64 or 10 ms | no | no |
| adaptive:64:10000 | yes, up to 64 or 10 ms | yes | yes |

## Results: native engine

Units: wakes per record; CPU µs per record; max queue wait (ms), the median over rounds
of each run's maximum.

| Workload | immediate | batch:16:2000 | batch:64:10000 | adaptive |
|---|---|---|---|---|
| sensor | 1.015 / 115.9 / 0.38 | 0.675 / 71.5 / 2.37 | 0.182 / 63.9 / 10.64 | 0.252 / 74.8 / 4.35 |
| robotics | 1.022 / 118.7 / 0.37 | 0.872 / 78.3 / 2.53 | 0.248 / 64.8 / 10.67 | 0.367 / 81.2 / 4.23 |
| burst | 0.205 / 43.7 / 0.38 | 0.069 / 30.9 / 2.24 | 0.028 / 28.1 / 10.55 | 0.065 / 31.3 / 10.42 |
| mixed | 0.889 / 128.0 / 0.39 | 1.079 / 97.3 / 2.65 | 0.297 / 67.8 / 10.80 | 0.523 / 98.3 / 10.48 |
| low-rate | 1.958 / 444.4 / 0.41 | 2.933 / 480.6 / 2.80 | 2.935 / 488.6 / 10.88 | 1.960 / 430.9 / 0.42 |
| synthetic-market | 0.547 / 82.4 / 0.40 | 0.289 / 48.4 / 2.53 | 0.075 / 43.0 / 10.72 | 0.119 / 48.8 / 10.40 |

## Results: Python engine

| Workload | immediate | batch:16:2000 | batch:64:10000 | adaptive |
|---|---|---|---|---|
| sensor | 1.000 / 218.1 / 0.85 | 0.668 / 152.1 / 2.46 | 0.181 / 121.9 / 10.53 | 0.233 / 149.0 / 4.43 |
| robotics | 0.998 / 224.3 / 0.79 | 0.872 / 163.7 / 2.48 | 0.243 / 132.4 / 10.83 | 0.339 / 175.8 / 4.37 |
| burst ¹ | 0.032 / 64.0 / 2.22 | 0.035 / 63.6 / 2.29 | 0.034 / 64.0 / 10.23 | 0.036 / 65.6 / 10.27 |
| mixed | 0.823 / 240.2 / 0.79 | 1.067 / 198.2 / 2.78 | 0.300 / 144.7 / 10.86 | 0.490 / 199.0 / 10.45 |
| low-rate | 0.995 / 645.8 / 0.82 | 2.391 / 833.2 / 2.97 | 2.756 / 951.1 / 10.95 | 0.995 / 667.0 / 0.89 |
| synthetic-market | 0.470 / 161.7 / 0.85 | 0.298 / 109.6 / 2.70 | 0.082 / 95.2 / 10.84 ² | 0.113 / 112.9 / 10.45 |

¹ All 32 runs were flagged late (median late share 43 to 48%), so the registered
arrival process was not achieved; see section 8.2 of the research report.
² Flagged late in all 8 runs (1.5% late).

Overload is left out of both tables. Every arm on both engines ended with
`queue_limit` after one rejection, and the wake policy made no measurable difference
(research report, section 8.3).

## Findings

1. **Batching alone gives the largest CPU saving.** batch:64:10000 had the lowest CPU
   per record in every workload except low-rate on both engines, and except the
   flagged Python burst cells, where all arms were within about 3%. Its cost is latency:
   it waits out most of the 10 ms budget even when arrivals are periodic (10.5 to
   10.9 ms maximum queue wait).
2. **The rate-following target trades part of that saving for latency.** On periodic
   workloads (sensor, robotics), adaptive kept the maximum queue wait at 4.2 to
   4.4 ms. That is near its target of half the budget, and about 40% of
   batch:64:10000's wait. In exchange it used 17 to 33% more CPU per record than
   batch:64:10000 (native sensor 74.8 against 63.9 µs).
3. **Collapse is what makes adaptive safe at low rates.** At 20 Hz both fixed batches
   were worse than immediate on every measure. For example, native batch:64:10000
   needed 2.9 wakes per record against 1.96, and up to 10.9 ms of queue wait. Adaptive
   matched immediate (1.96 wakes, 0.42 ms). Without collapse, a fixed batch is a
   regression for slow sensors.
4. **A small fixed batch is not a safe middle ground.** batch:16:2000 used more
   wakes than immediate on the mixed workload (native 1.08 against 0.89). The
   reason is that its 2 ms timer fires during quiet periods, and those timed wakes
   outnumber the ones that batching saves.
5. **No arm helps when the producer is the bottleneck.** In the Python-engine burst
   workload all four arms are within about 3% of each other on CPU, and adaptive is the
   most expensive.

## Consequence

No single fixed arm dominates. batch:64:10000 is cheapest but adds about 10 ms of
latency everywhere and regresses at low rates. Adaptive is the only arm that improves
on immediate's CPU for the periodic and bursty workloads on the native engine without
regressing at low rate. That does not satisfy the registered decision rule, because H1
fails on the Python engine. So immediate stays the default and adaptive stays opt-in.
Any default change is the owner's decision.
