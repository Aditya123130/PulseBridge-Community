# V8.5 stage A4: A3-P1 investigation

Status: **not reproduced under matched conditions. Proposed disposition: closed, as a comparison effect rather than a
code effect.** Exploratory evidence (WSL2). Owner confirmation is needed to close it.

## The finding

A3 reported `batch` capture about 1.57 points of extra throughput loss and 2.14 points of extra added CPU against A2
(p ≈ 0.005 to 0.007). That comparison pooled A2 measurements from the A2 stage with A3 measurements taken later, in a
separate campaign. A3 did not establish a cause ([A3 results](V85_A3_PERFORMANCE_RESULTS.md)).

## Method

The A4 campaign built the exact sources A2 `0101ee1`, A3 `5de54c5` and A4 `04e7eba`, each with its own build script
and the same compiler. All three ran in **the same 20 blocks**, in rotated order, on the same device build, with the
same workload and the same load gate ([matched evidence](V85_A4_MATCHED_BENCHMARK_EVIDENCE.md)). For every block we
took each source's overhead against its own no-capture run in that block, then the difference between sources. The
statistic is the median of the 20 per-block differences, with a 95 % bootstrap CI (10,000 resamples, seed 85004).
Script: `scripts/a4_p1.py`. Output: `a4/campaign/a3p1.json`.

## Results (percentage points; median, 95 % CI)

| Comparison | Added CPU | Throughput loss |
|---|---|---|
| A3 `batch` − A2 `batch` | **−0.23** (−1.53 to 0.50) | **−0.32** (−1.24 to 0.39) |
| A3 `immediate` − A2 `immediate` | 1.38 (−0.80 to 2.74) | 0.75 (−0.56 to 1.30) |
| A4 `batch:16:2000` − A3 `batch` | −1.20 (−1.88 to 0.63) | 0.37 (−2.08 to 1.26) |
| A4 `immediate` − A3 `immediate` | −0.32 (−2.40 to 2.09) | 0.59 (−2.17 to 2.12) |

No-capture baseline, A3 ÷ A2 per block: process CPU per event 1.00 (1.00 to 1.01); events per second 1.00 (0.98 to
1.00).

## Reading

- The A3 − A2 `batch` interval excludes the reported +2.14 CPU points and +1.57 loss points. Under matched conditions
  A3 `batch` costs the same as A2 `batch` within about 1.5 points.
- The most likely explanation of A3-P1 is the unmatched comparison itself: two campaigns at different times, with
  different background load and host state. We cannot prove that from today's data. We can show that the code
  difference does not reproduce it.
- The untested candidate named by A3 (encoding into the bounded queue buffer before the wake) does not show up as a
  cost either. Nothing was changed to remove it.
- A4 does not change the cost of `batch` or `immediate` against A3, within the same intervals.

## Limits

Exploratory: WSL2, one machine, one closed workload with the pty software device. A difference smaller than about
1.5 points could still exist and stay undetected at n = 20. It would remain within every limit.

## Closure

**Closed as not reproduced, by owner decision (2026-12-22).** The original A3 measurements and the investigation above are kept
unchanged. A difference below about 1.5 points still cannot be excluded.
