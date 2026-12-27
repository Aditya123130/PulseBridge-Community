# V8.5 performance comparison report

> **Later change (stage A0, commit 0c4dcbf):** the owner chose option B. The Python engine now defaults to
> `batch` (64 records, 10 ms); the native engine keeps `immediate`. This document describes the
> state before that. See the [O2 findings](V85_A0_O2_D18_FINDINGS.md).

V8.4 (4898118, `v8.4.0`) against the V8.5 head (b9a3b6f), measured on the same host on
the same day.

**Status: provisional.** Every figure comes from one WSL2 laptop, not a dedicated host. The
formal measurement (G5) is in the
[deferred qualification handoff](V85_DEFERRED_QUALIFICATION_HANDOFF.md). The raw files and
their SHA-256 sums are in the
[benchmark raw evidence manifest](V85_BENCHMARK_RAW_EVIDENCE_MANIFEST.md).

## 1. Host path, capture off: the data plane gains

Command, identical for both versions:

```sh
python tools/hostpath_bench.py --engines ENGINES --captures off,python,native \
  --events 30000 --warmup 3000 --blocks 6 --seed 1 --out FILE
```

- V8.4 runs with `--engines python`, because it has no native data plane. V8.5 runs with
  `--engines python,native`.
- The versions alternated, V8.4 then V8.5, twice, so slow drift on the host affects both.
  That gives 12 blocks per arm.
- Medians are over blocks. The ranges are the smallest and largest block.

| Arm | Events/s | CPU per event | Host p50 | Host p99 |
|---|---|---|---|---|
| V8.4, Python data plane | 7,069 (6,886–7,185) | 142.6 µs | 53.5 µs | 308 µs (249–491) |
| V8.5, Python data plane | 12,137 (11,800–12,446) | 82.9 µs | 42.3 µs | 193 µs (170–211) |
| V8.5, native data plane | **13,148** (12,849–13,359) | **76.6 µs** | **37.2 µs** | **169 µs** (158–175) |

Change from V8.4 to the V8.5 native data plane:

| Measure | Change | Earlier figure |
|---|---|---|
| Throughput | **1.86×** | 1.86× |
| CPU per event | **−46 %** | −45 % |
| p50 | **−30 %** | −30 % |
| p99 | **−45 %** | −47 % |

The earlier figures compared the V8.4 baseline from the start of the campaign with the
first V8.5 build. The same-day measurement reproduces them, and the gains are preserved.

The V8.5 *Python* data plane is also 1.72× faster than V8.4. Part of the gain comes from
host-path fixes that both engines share, and not only from the native code.

## 2. Host path, capture on

The same runs as section 1. Capture uses the default `immediate` wake policy.

| Arm | V8.4 | V8.5, native data plane | Change |
|---|---|---|---|
| Python capture: events/s | 4,190 | 5,675 | +35 % |
| Python capture: CPU per event | 243.8 µs | 180.1 µs | −26 % |
| Python capture: p50 | 98.6 µs | 80.5 µs | −18 % |
| **Python capture: p99** | **1,570 µs** (1,426–1,667) | **1,877 µs** (1,611–2,005) | **+20 % (worse)** |
| Native capture: events/s | 3,547 | 4,727 | +33 % |
| Native capture: CPU per event | 306.9 µs | 235.5 µs | −23 % |
| Native capture: p50 | 162.2 µs | 141.3 µs | −13 % |
| Native capture: p99 | 663 µs | 669 µs | +1 % (within spread) |

In all 72 capture-on blocks:
- every event was accepted, with none dropped and no sequence gap;
- every capture completed, with nothing rejected, failed or discarded.

### The Python-capture p99 regression (V85-D18)

With Python capture, tail latency is worse in V8.5, even though throughput, CPU and p50
all improved. The block ranges barely overlap, so this is not noise.

An interleaved ablation at b9a3b6f ran stage timing off and on, two passes each, 12 blocks
per arm:

| Python capture, native data plane | p99 | Events/s | CPU per event |
|---|---|---|---|
| V8.4 (from the table above) | 1,570 µs | 4,190 | 243.8 µs |
| V8.5, stage timing off | 1,722 µs | 5,657 | 180.8 µs |
| V8.5, stage timing on (default) | 1,850 µs | 5,615 | 182.1 µs |

- **Stage timing** accounts for about +7 % of p99 under Python capture. It has no
  measurable effect on throughput or CPU.
- **Native capture** shows no stage-timing effect: p99 is 675 µs off and 670 µs on.
- **The remaining ~10 %** is not explained by this experiment. One plausible cause is
  that V8.5 delivers events about 35 % faster to a Python writer that shares the
  interpreter lock. That would make the comparison one of different load levels, not of
  equal load. This has not been tested, so it is recorded as a hypothesis only.

The finding is open in the [defect register](V85_DEFECT_REGISTER.md). It does not affect
the native capture engine, which is the recommended engine.

The off arm of the Python data plane has one outlier block (p99 484 µs at 9,731 events/s).
Medians are used, so it does not change the conclusion.

## 3. Capture loss and CPU against the screens

The screens are 15 % mandatory, 10 % preferred and 5 % stretch throughput loss, and at
most 30 % extra CPU. The method uses open-loop arrivals, Williams-balanced order and
paired bootstrap confidence intervals. The results, from the
[architecture decision](V85_CAPTURE_ARCHITECTURE_DECISION.md), are medians with the
one-sided 95 % upper bound in brackets:

| Wake policy | Native loss | Python loss | Python CPU upper bound |
|---|---|---|---|
| immediate (default) | 9.2 % (11.8) | 32.7 % (35.0) | 62.1 % |
| batch, 16 records | 6.5 % (7.6) | 20.0 % (22.2) | 34.3 % |
| batch, 64 records | 4.9 % (7.8) | 15.3 % (17.6) | 22.8 % |
| adaptive | 6.3 % (8.2) | 17.7 % (18.4) | 23.9 % |

- **The native engine** meets the mandatory screen under every policy, with an upper
  bound of 11.8 % or less. It meets the preferred 10 % screen under `batch:16`,
  `batch:64` and `adaptive`, but not under the default `immediate`, whose median is 9.2 %
  and upper bound 11.8 %. No policy meets the 5 % stretch screen. `batch:64` has a
  median of 4.9 %, but its upper bound is 7.8 %.
- **The Python engine** does not meet the 15 % mandatory screen under any policy. The
  best result is `batch:64`, at 15.3 % with an upper bound of 17.6 %. It meets the 30 % CPU
  screen only under `batch:64` and `adaptive`. The gap is reported, not hidden, and the
  thresholds are unchanged. This is an open owner decision.

## 4. Adaptive scheduler

`adaptive` is opt-in, and the default stays `immediate`.

| Comparison | Native engine | Python engine |
|---|---|---|
| Loss: adaptive vs immediate | 6.3 % vs 9.2 % | 17.7 % vs 32.7 % |
| Loss: adaptive vs batch:64 | 6.3 % vs 4.9 % | 17.7 % vs 15.3 % |

Adaptive loses less than `immediate` on both engines, but more than a fixed `batch:64`.
The M15 study tested what a fixed batch cannot do, per workload; see the
[research report](V85_RESEARCH_REPORT.md):
- **H3:** at a low rate, adaptive's p99 queue wait stays near `immediate`. Its upper
  bound was 0.52 ms (native), against 16.8 ms for a fixed batch. It held on both engines,
  on the Python engine at the measurement boundary.
- **H2:** its longest queue wait outside overload stayed at 10.8 ms or less.
- **H1:** it reduces wakes and CPU per record at 1 kHz or more on the native engine, but
  failed on the Python engine for the burst workload (V85-D13).

The registered decision rule required H1 to H3 on both engines, so the study does not
recommend `adaptive` as the default.

Changing the default needs the owner's approval. The evidence supports keeping
`immediate` as the default and offering `adaptive` or `batch` where throughput matters
more than per-record latency.

## 5. Reproducing

- `perf_compare.sh` creates a temporary V8.4 worktree and builds both versions. It copies
  the V8.5 `hostpath_bench.py` into the V8.4 tree with two adjustments:
  - it passes only the `CaptureConfig` fields that V8.4 has (V8.4 has no wake policy and
    no stage timing);
  - it skips reading wake counters, which happens after the measured block.
- The script then alternates the versions, and removes the worktree on exit.
- `ablate_stage_timing.sh` runs the stage-timing ablation.
- Both scripts are kept with the evidence.
