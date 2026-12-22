# V8.5 stage A4: Python p99 report (D18) and V85-D22

Status: **exploratory (WSL2).** Python p99 at matched load: **no regression** under the declared rule. Python
regressions that remain: **p50 with capture (V85-D22, open)**, **late starts with capture** and **p99.9 at rate 0**.
None of them is hidden behind native results. Every figure here is from the **Python engine**: the native engine
takes no part in these runs.

## Procedure (unchanged from A0)

- `tools/hostpath_bench.py`, Python data plane, capture off and Python capture (the Python default
  `batch:64:10000`), V8.5 stage timing on and off. 30,000 events plus 3,000 warm-up, 6 blocks, two alternating passes:
  12 blocks per arm.
- V8.4 `4898118` is exported with `git archive` to `/tmp/pb-a4-v84-src`. Both versions run the same copy of the tool.
  The two compatibility edits of A0 are applied to the V8.4 copy only: it ignores wake settings it does not have, and
  reports no wake counters.
- Script: `scripts/a4_d18.sh` (A0's `d18_paced.sh` with the V8.4 export moved off the worktree), driven by
  `a4_d18_run.sh`. V8.5 source: the clean worktree at `04e7eba` (`v85-dirty.txt` is empty).
- Rule (declared in A0, unchanged): the ratio of host p99, V8.5 ÷ V8.4 with Python capture, paired by pass and block;
  median with a percentile bootstrap (20,000 resamples, seed 840204). No regression if the one-sided 95 % upper bound,
  timing on, is at most 1.00. Regression confirmed if the lower bound is above 1.00. Unresolved otherwise. All blocks
  count.
- Two definitions:
  - **3,000 events/s paced**: the matched-load definition of A0, which the rule applies to;
  - **rate 0, closed loop**: the original definition under which the historical ~20 % regression was reported. Each
    version runs at its own throughput there, so the loads differ.

## 3,000 events/s (matched load): `a4/d18-3000/`

| Python capture | V8.4 | V8.5, timing on | V8.5, timing off |
|---|---|---|---|
| p99, median of 12 blocks | 311.8 µs | 273.5 µs | 276.1 µs |
| **p99 ratio** (95 % bounds) | — | **0.876** (0.846–0.900) | 0.889 (0.879–0.905) |
| p50 | 127.1 µs | 142.6 µs | 143.4 µs |
| **p50 ratio** | — | **1.119** (1.117–1.122) | 1.127 (1.120–1.130) |
| p99.9 ratio | — | 0.909 (0.864–0.942) | 0.950 (0.916–0.980) |
| CPU per event, ratio | — | 0.838 (0.836–0.841) | 0.835 (0.834–0.836) |
| Late starts (> 1 ms) per block, median | 17 | **605** | 256 |

| Capture off | V8.4 | V8.5, timing on | V8.5, timing off |
|---|---|---|---|
| p99 ratio | — | 0.956 (0.941–1.016) | 0.962 (0.928–1.030) |
| p50 ratio | — | 0.910 (0.906–0.915) | 0.909 (0.893–0.918) |
| Late starts per block, median | 2 | 4 | 2 |

**Verdict: NO_REGRESSION** (upper bound 0.900). This repeats the A0 result at `de2de73` (0.795, upper 0.855).

## Rate 0 (the original definition): `a4/d18-0/`

| Python capture | V8.4 | V8.5, timing on | V8.5, timing off |
|---|---|---|---|
| p99 | 1,674 µs | 963 µs | 953 µs |
| p99 ratio | — | 0.593 (0.530–0.622) | 0.580 (0.548–0.604) |
| p50 ratio | — | 0.687 (0.684–0.694) | 0.698 (0.694–0.698) |
| **p99.9 ratio** | — | **1.295** (1.205–1.364) | **1.075** (0.997–1.138) |
| CPU per event, ratio | — | 0.597 | 0.583 |

Capture off at rate 0: p99 0.627, p50 0.789, **p99.9 1.202** (1.174–1.235) timing on and 1.205 (1.158–1.238) timing
off.

The historical ~20 % p99 regression at rate 0 **does not reproduce**: V8.5's p99 is about 40 % lower. Rate 0 does show
a **p99.9 regression**: about +20 % with capture off, so it is in the Python data plane and not in the capture. Stage
timing adds to it with capture on (1.30 against 1.08). V8.5 runs about 1.4 times faster at rate 0, so its tail is
measured at a higher load than V8.4's. That is the reason A0 moved the rule to matched load. It remains a measured
result and is registered.

## What is separated from what

| Question | Answer |
|---|---|
| Native improvements counted here? | None. These are Python-engine runs only |
| Stage timing (on against off) | p99: no effect at matched load (0.876 against 0.889). p50: none. Late starts with capture: about 2.4× more with timing on (605 against 256 per block). p99.9 at rate 0 with capture: 1.30 against 1.08 |
| Python capture integration (V8.5 change against V8.4) | p99 better, CPU 16 % lower, **p50 about 12 % worse (V85-D22)**, late starts much more frequent |
| Data plane without capture | p50 and p99 better at matched load; p99.9 worse at rate 0 |

## V85-D22: p50 with Python capture

A0 traced the p50 increase to the batching default (`batch:64:10000`, owner option B): records wait for a batch, and
the writer's batch work lands on the host path at different moments. At `04e7eba` the ratio is 1.119, the same as A0's
1.116. A4 did not change the Python engine's scheduling. `colocated` is native only, and the Python `CaptureConfig` is
unchanged. So D22 is **open** and is carried to the gate as an owner decision: accept the trade-off (p99 −12 %, CPU
−16 %, p50 +12 %), or choose another Python default.

## Limits

One WSL2 laptop, a loopback device, two rates. The late-start counts depend on the host's scheduling noise; they are
reported, not tested against a rule. Load before each rate: `a4/d18-3000.load-before`, `a4/d18-0.load-before`. Nothing
else ran during the runs.
