# V8.5 stage A4: Python p99 report (D18) and V85-D22

Status: **exploratory (WSL2).** Python p99 at matched load: **no regression** under the declared rule. Python
regressions that remain: **p50 with capture (V85-D22, open)**, **late starts with capture** and **p99.9 at rate 0**.
The default measured here is `batch:64:10000`; since 2026-12-24 it is `batch:16:10000`, which corrects the late
starts and leaves the other two ([closure report](V85_A4_CLOSURE_REPORT.md)). None of them is hidden behind native results. Every figure here is from the **Python engine**: the native engine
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

## Corrective campaign: hot-path inventory and migration decisions

| Operation (Python engine) | Where | Class | Decision |
|---|---|---|---|
| Sample snapshot | `_snapshot_from_row` | Per event, producer | Keep: one immutable copy shared by the queue and the capture |
| Admission: lock, bounds, record size, queue, notify | `CaptureHandle._offer` | Per event, producer | Keep: about 7 µs warm, about 20 µs in the paced loop, where it runs cold after a sleep |
| Hash chain (SHA-256) | `chain_line` | Per record, writer | Already native code in `hashlib` |
| Canonical JSON, write, accounting | `_consume`, `_line` | Per record, writer | Keep: about 13 µs warm for the whole writer. The C++20 engine already does all of this for users who select it |
| Wake decision and adaptive target | `_wait_locked`, `_AdaptiveTarget` | Per record | Keep: it must match the C++ controller exactly |
| Serial read, decode, admission | the opt-in C++ runtime | Per event | Already migrated in A1 to A3; not the Python default |

**No further operation was migrated.** The capture path already has a complete C++20 implementation, `engine='native'`.
Moving single steps of the Python engine into C++ would make a compiler necessary for the Python default, or create a
second, hybrid path to verify, and the measurements below show no step whose cost explains the regressions.

Attempted reductions, all rejected on measurement and none committed (`c/c5/`):

| Attempt | Result |
|---|---|
| One lock acquisition per written record instead of two | Writer CPU ratio 0.992 (0.920–1.061) with timing on and 1.014 (0.898–1.141) off, 16 alternating pairs: no benefit |
| Release the interpreter lock after each written record | p99 456 against 327 µs, more late starts, CPU 352 against 313 µs per event: worse |
| Interpreter switch interval of 0.5 ms | p99 595 and 1,263 against 288 and 298 µs: worse |

## Corrective campaign: D18 repeated on `94732a0`

Same procedure and rule, V8.4 `4898118` against `94732a0`, 12 blocks per arm, load about 1 (`c/c7/d18-3000/`, `c/c7/d18-0/`).
Ratios V8.5 ÷ V8.4 with Python capture (95 % bounds):

| | 3,000/s, timing on | 3,000/s, timing off | Rate 0, timing on | Rate 0, timing off |
|---|---|---|---|---|
| **p99** (the rule) | **0.830** (0.806–0.857) | 0.852 (0.834–0.874) | 0.638 (0.602–0.654) | 0.603 (0.591–0.653) |
| p50 (V85-D22) | **1.113** (1.106–1.117) | 1.115 (1.114–1.121) | 0.699 (0.695–0.705) | 0.699 (0.696–0.705) |
| p99.9 (A4-F2) | 0.852 (0.818–0.875) | 0.894 (0.878–0.964) | **1.262** (1.186–1.281) | 1.092 (1.060–1.132) |
| CPU per event | 0.841 | 0.840 | 0.615 | 0.598 |
| Late starts per block, V8.4 → V8.5 (A4-F3) | 4 → **518** | 4 → 246 | — | — |

Capture off at rate 0: p99.9 1.194 (1.176–1.257) timing on, 1.226 (1.225–1.295) off. **Verdict: NO_REGRESSION** for p99. The
p50, p99.9 and late-start regressions all reproduce. The corrective campaign did not remove them.

## Corrective campaign: V85-D22 cause

The p50 increase is mostly a change in **which events the median falls on**, not slower processing. Each event either
follows a sleep, so its caches are cold, or starts at once because the loop is behind schedule. Medians of 5 rounds of 9,000
events at 3,000/s on a quiet machine (`c/c5/quiet-1.jsonl`, load 0.6; the probe wraps methods, so compare columns, not
absolute values):

| | V8.4 | V8.5 |
|---|---|---|
| p50, all events (the D22 metric) | 129.9 µs | 145.7 µs |
| p50 of events after a sleep | 225.2 µs | **151.9 µs** |
| p50 of events in a backlog | 108.2 µs | **99.4 µs** |
| Share of events after a sleep | 25 % | 69 % |
| p50 from the scheduled start | 487.0 µs | **305.0 µs** |
| p99 from the scheduled start | **913.7 µs** | 1,287.6 µs |

V8.5 is faster in both groups, and is usually caught up, so more of its events belong to the slower, cold group. The rows from
the scheduled start are diagnostics and do not replace the declared metric, whose result is still +11 %. They also show a cost:
the p99 from the scheduled start is about 40 % worse in V8.5. That is A4-F3.

**Disposition: V85-D22 stays open**, with a cause confirmed on a quiet machine and three rejected corrections.

## Corrective campaign: A4-F3 cause and a candidate correction

A late start is an event that begins more than 1 ms after its scheduled time. The default `batch:64:10000` lets the writer take
up to 64 records at once; while it hashes and writes them it competes with the acquisition loop for the interpreter lock.
Shrinking the batch removes the effect (`c/c5/quiet-2.jsonl`; 4 rounds of 9,000 events at 3,000/s, load about 1; medians):

| Python wake policy | Late starts | p50 | p99 | p99 from the scheduled start | CPU per event |
|---|---|---|---|---|---|
| V8.5 `batch:64:10000` (default) | **148.5** | 145.5 µs | 278.8 µs | 1,280 µs | 291.8 µs |
| V8.5 `batch:8:10000` | **2** | 145.3 µs | 261.0 µs | 684 µs | 301.1 µs |
| V8.5 `immediate` | 2 | 132.7 µs | 303.1 µs | 720 µs | 350.1 µs |
| V8.4 | 6.5 | 129.4 µs | 308.0 µs | 919 µs | 343.9 µs |

- `batch:8:10000` removes the late starts for about 3 % more CPU per event and does not change p50. It does **not** fix V85-D22.
- `immediate` also brings p50 close to V8.4, but gives up the CPU saving.
- Any user can select either today. **The default was not changed**: that needs the owner's approval, and a full D18 run with
  the new default. This is a 4-round diagnostic, not that qualification.

**Disposition: A4-F3 stays open**, with its cause supported and a candidate correction awaiting an owner decision.

## Corrective campaign: A4-F2 cause

Rate 0, 5 rounds of 15,000 events per variant, quiet machine (`c/c5/tail-2.jsonl`; `scripts/c5_tail.py`). p99.9, median:

| Variant | V8.4 | V8.5 |
|---|---|---|
| Capture off, with the consumer thread | 929 µs | 1,149 µs |
| Capture off, **without** the consumer thread | 212 µs | **180 µs** |
| Python capture, with the consumer thread | 3,690 µs | 4,387 µs (4,029 µs with garbage collection off) |

Without the thread that consumes samples, the tail is small and V8.5 is the faster version. The tail therefore comes from the
two threads competing for the interpreter lock. V8.5 runs about 1.7 times as many events per second in this diagnostic, so it
meets that competition more often per second. Garbage collection is not the cause: no collection ran in the median run, and
disabling it did not remove the tail. An earlier run (`tail-1`) is invalid because of unrelated load and is not used. At matched
load the p99.9 is better than V8.4 (0.852).

**Disposition: A4-F2 stays open** as a rate-0 regression with a supported cause. No correction was found that keeps the design.

## Upstream-assisted campaign: batch sizes compared (A4-F3, V85-D22, A4-F2)

Same tool, boundary and pairing as the D18 procedure above, rules fixed first (`u/PREDECLARED_RULES.md`). Every value is the Python
engine with a 10 ms budget. The Python engine hashes with `hashlib`, so the native SHA-256 change of this campaign does not affect it, and
these runs are also the matched V8.4 comparison of the final candidate. No capture failed or was incomplete; load at most 1.42. Raw data:
`u/python/campaign.jsonl`; reproduce with `scripts/u_py.py` and `scripts/u_py_eval.py`.

**Steady 3,000 events/s, 12 blocks of 30,000 events.** Ratios to V8.4, paired per block, 95 % CI:

| Batch | p50 | p99 | p99.9 | CPU per event | Late starts per block | Writer wakes per record |
|---|---|---|---|---|---|---|
| V8.4 (absolute) | 128.8 µs | 313.4 µs | 403.1 µs | 343.7 µs | 0–47 | — |
| 1 (`immediate`) | **1.005** (0.998–1.021) | 0.999 (0.969–1.007) | 1.002 (0.959–1.033) | 1.019 (1.018–1.020) | 0–154, median 0 | 0.379 |
| 4 | 1.121 (1.117–1.129) | 0.952 (0.929–0.966) | 0.990 (0.918–1.042) | 0.934 (0.931–0.938) | 0–12 | 0.182 |
| 8 | 1.124 (1.115–1.134) | 0.901 (0.878–0.936) | 0.958 (0.912–0.996) | 0.875 (0.872–0.877) | **0–12** | 0.100 |
| 16 | 1.119 (1.114–1.124) | 0.897 (0.841–0.919) | 0.944 (0.884–0.980) | 0.853 (0.851–0.857) | **3–21** | 0.049 |
| 32 | 1.112 (1.108–1.126) | 0.863 (0.836–0.886) | 0.918 (0.885–0.945) | 0.840 (0.836–0.844) | 369–500 | 0.045 |
| **64 (default)** | 1.120 (1.115–1.129) | 0.869 (0.830–0.907) | 0.915 (0.879–0.959) | 0.842 (0.837–0.849) | **547–677** | 0.051 |

**Other loads, 6 blocks each.** Ratios to V8.4:

| Batch | Bursts of 64: p99 | Bursts: p99.9 | Bursts: CPU | Unpaced: p99 | Unpaced: p99.9 | Unpaced: CPU | 200/s: CPU |
|---|---|---|---|---|---|---|---|
| 1 | 0.501 | 0.826 | 0.672 | 0.739 | 1.089 (1.070–1.163) | 0.597 | 0.946 |
| 4 | 0.533 | 0.841 | 0.671 | 0.674 | 1.166 (0.990–1.224) | 0.593 | 0.813 |
| 8 | 0.455 | 0.816 | 0.668 | 0.786 | 1.066 (1.012–1.130) | 0.603 | 0.862 |
| 16 | 0.531 | 0.822 | 0.672 | 0.749 | 1.158 (0.908–1.179) | 0.600 | 0.782 |
| 32 | 0.637 | 0.848 | 0.686 | 0.718 | 1.100 (1.069–1.159) | 0.595 | 0.791 |
| **64** | **0.384** | **0.390** | 0.662 | **0.538** | **1.248** (1.114–1.332) | 0.597 | 0.792 |

At 200/s no latency difference is clear, and there are too few events for tail percentiles. Resident memory is equal for every batch size
(39 MiB steady, 36 MiB in bursts, 36–37 MiB unpaced). In bursts all 64 events are due together, so late starts are meaningless there.

### What the comparison says

- **A4-F3.** Batches of 16 or fewer remove the late starts. 16 costs about 1 % more CPU than 64, 8 about 4 %.
- **It is a trade-off, not a free gain.** In bursts, the p99.9 of 8 or 16 is about twice that of 64 (2.2 ms against 1.1 ms), though
  still better than V8.4 (2.7 ms).
- **V85-D22.** No batch size from 4 upwards changes p50: about +12 % (+15 µs) for all of them. Only batch 1 restores it, and it gives up
  the whole CPU saving (1.019 against 0.842) and the p99 gain.
- **A4-F2.** Unpaced p99.9 is above V8.4 for every size in the median. The intervals of 4 and 16 include 1; those of 1, 8, 32 and 64 do
  not. V8.5 handles about 6,900 events/s there against 4,124, so the loads differ.

### Choices on the trade-off curve at 3,000/s

| Choice | p50 | p99 | CPU | Late starts | Burst p99.9 |
|---|---|---|---|---|---|
| Keep 64 | +12 % | −13 % | −16 % | about 580 | 1.1 ms |
| 16 | +12 % | −10 % | −15 % | about 9 | 2.2 ms |
| 8 | +12 % | −10 % | −13 % | about 0 | 2.2 ms |
| 1 | +0.5 % (within noise) | 0 % | +2 % | about 0 | 2.3 ms |

**The default is unchanged** (`batch:64:10000`), and an explicit user setting always wins. If late starts matter more than bursts, 16 is
the recommended value. That is the owner's decision.

### Where the tail comes from (A4-F2)

| Source of delay | Finding |
|---|---|
| Interpreter lock | Main cause: without the consumer thread the p99.9 falls from 1,149 to 180 µs (section above) |
| Writer | A writer that yields every 8 records (`b64q8`) lowered the unpaced p99.9 to 0.622 (0.571–0.697) |
| Queue | That prototype let the queue grow to 16,226 records and memory to 56 MiB, with a worst case of 13.9 ms |
| Serialization | `hashlib` holds the lock below 2,048 bytes; a line has about 520, so hashing blocks the other threads |
| Operating system | Not separated: no kernel tracing on this host |

`b64q8` is **rejected** by the rule fixed beforehand: at 3,000/s it costs more CPU than the default (0.875 against 0.842), and it moves the
backlog into memory. A4-F2 stays open. The installation still needs no compiler.

## Architecture campaign: adaptive batching and native ownership

252 runs; the table is in the [topology decision](V85_A4_EXECUTION_TOPOLOGY_DECISION.md), raw rows in `v/py/`.

- An adaptive batch controller for the Python engine was tried as a prototype. It nearly removes late starts, but p50 does not improve, CPU is above
  `batch:16` and p99.9 in bursts is 22 % above `batch:64`. It fails the rule fixed before the run and is **rejected**.
- V85-D22, A4-F2 and A4-F3 stay **open**. Defaults are unchanged.
- A session owned by the existing native runtime has about half the p50 and a third of the CPU at a steady 3,000/s. It uses its own synthetic device,
  and it changes who acquires the data, so it is a proposal and not a correction of the Python engine.
