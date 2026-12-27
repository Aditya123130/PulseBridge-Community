# V8.5 A0 — O2 (Python capture loss) and O3/D18 (Python p99) findings

Status: **O2 decided (option B); the declared confirmatory run is a provisional exploratory PASS (Python bound 14.79 %, limit 15 %) after earlier failed runs. D18 is assessed separately and is not resolved by it.**
Evidence is exploratory (WSL2 host, not a dedicated host). Raw data is kept in the campaign
evidence archive under `a0/` (file names below). No threshold, measurement boundary or engine
selection was changed.

## O2 — where the Python engine's capture cost goes

Client path as `tools/capture_benchmark.py run --mode client` uses it (simulator, fast profile,
rate 0, default `CaptureConfig`), 3,000 samples per run, µs of wall time per event. Diagnostic
variants replace parts of the engine **for timing only** (their files are not valid captures).

| Variant (Python engine) | µs/event | loss vs no capture |
|---|---|---|
| no capture | 720–764 | — |
| as shipped, `immediate` | 1,061–1,124 | ≈ 33 % |
| no JSON encoding and no size walk | 976–997 | ≈ 26 % |
| writer only waits, pops and counts (zero work) | 919–960 | ≈ 22 % |
| `setswitchinterval(0.001)` (diagnostic only) | 1,082–1,094 | no gain |
| producer never notifies; writer wakes every 50 ms | 801–890 | ≈ 10–14 % |
| that, plus no encoding and no size walk | 810–858 | ≈ 10–13 % |

Per-thread CPU (`a0/client_split-immediate.jsonl`): the Python writer costs about 223 µs of CPU and
4 voluntary context switches per record. The receiver thread rises from about 460 to about
685 µs per event, which is consistent with lock handoffs on every record. The native writer costs
about 23 µs and 1 switch.
Single-threaded costs (`a0/writer_micro-aad66d9.txt`):

| Step | µs per call |
|---|---|
| `encode_line` | 13.1 |
| `_record_size` | 10.4 |
| `_snapshot_from_row` | 4.6 |

**Conclusions**

1. Under the default `immediate` policy, the per-record writer wake is the dominant cost. A
   Python writer that does no work at all still loses about 22 %. Making the writer faster
   therefore cannot reach the mandatory 15 % under `immediate`. This follows from CPython's
   global interpreter lock: the receiver, the simulator and the writer threads share one
   process.
2. Without per-record wakes, which is the batching policies' behaviour, the floor is about
   10–14 % (point estimates). Removing all writer work does not lower it further. The remaining
   cost is producer-side admission on the receiver thread.
3. A rejected attempt: encoding the canonical body once at admission (as the native engine
   does). It gave no measurable gain (`a0/client_ablate-o2step1.jsonl`). It also moved custom
   snapshot `to_dict` failures onto the producer, and three existing tests caught that. It was
   reverted; its diff is kept in `a0/o2-step1-rejected/`.

**Owner decision required (O2).** The mandatory ≤ 15 % Python capture loss is not achievable
under the default `immediate` policy without changing the engine's wake semantics or its process
model. The measured options are:

- **A.** Evaluate the Python engine's 15 % requirement under a batching wake policy (opt-in),
  keeping `immediate` as the default. This needs the paired benchmark to confirm the 95 % upper
  bound (the last recorded value is 17.57 % for `batch:64:10000`, and the point estimates above
  are 10–14 %).
- **B.** Make a batching policy the Python engine's default while the native engine keeps
  `immediate`. This changes a default and needs approval.
- **C.** Move the Python engine's writer into a separate process (no shared interpreter lock).
  This is an architecture change with new failure and cancel semantics, and needs approval and
  an ADR.
- The threshold is not reduced, and the native engine is not substituted.

### Owner decision O2: option B, and the work since

The owner chose **B**. The Python engine now defaults to `batch` (64 records, 10 ms budget
capped at the flush interval); the native engine keeps `immediate`. Explicit settings are kept,
and `wake_policy='immediate'` still gives the V8.4 behaviour (now covered by its own contract
test class). `tools/capture_benchmark.py --wake` defaults to `default`, each engine's own.

Under batching, per-record work became the main cost again (`a0/o2b/client_ablate-batchdefault.jsonl`):
removing the exact-size walk saved about 38 µs per event and removing the writer's encoding about
37 µs, against about 10 and 13 µs single-threaded. Measured inside the live client
(`a0/o2b/publish_split.jsonl`), every receiver-side step runs about 5× slower than alone, so the
work removed from that path counts several times over. Changes, all with identical output and
accounting:

- A valid sample has a fixed schema (13 payload fields, each an exact `int` or `str`). Its
  canonical JSON is one template: integers as `repr`, as `json.dumps` writes them, and strings
  through `json`'s own `ensure_ascii` string codec. The writer encodes valid samples from it;
  every other record takes the general path.
- Admission sizes a valid sample from per-capture constants and the snapshot values with the
  same formula (1.9 µs, was 10.4 µs). The snapshot reads row fields with one `itemgetter`
  (3.5 µs, was 4.7 µs).
- Tests (`tests/test_capture_sample_fastpath.py`): about 3,000 random valid samples (escapes,
  controls, BMP and supplementary characters, 64-bit and negative integers) give the same
  bytes and size as the general encoder; written lines equal the reference chain; a real
  capture reserves exactly the bytes it writes; other shapes take the general path.

Paired client benchmark under the original definitions (12 balanced rounds, 1,500 samples,
seed 85, `--wake default`):

| Run | Code | Python loss, median | Python 95 % upper bound | Native upper bound |
|---|---|---|---|---|
| `a0/o2b/default-r1` | batching default only | 15.59 % | 17.21 % (fails 15 %) | 11.72 % |
| `a0/o2b/default-r2` | plus template encoding and sizing | 15.45 % | 16.39 % (fails 15 %) | 12.04 % |
| `a0/o2b/default-r3` | plus trimmed admission | 10.83 % | 14.41 % — **invalid**, see below | 14.51 % |
| `a0/o2b/default-r4` | same code as r3 (commit 0c4dcbf) | 8.63 % | 15.22 % (fails 15 %) | 12.74 % |

Python's CPU-overhead screens pass in every run (upper bounds 18.75–24.51 %, limit 30 %).

r3 ran while an unrelated BurstShield sanitizer and test run used the CPUs. Its own control arm
shows it (`none-again` interval −7.99 to 9.13 %, against −2.07 to 3.06 % in r1), so it is kept
but not counted (`a0/o2b/default-r3-INVALID.txt`). r4 had no such process. It fails by its own
rule, but its median fell to 8.63 % while single rounds ranged from −61.6 % to +32.9 %,
and r2 had rounds of +38.8 % and +50.9 % (with +39.1 % in its control). These look like host
interference on this desktop WSL2 machine, not engine behaviour. The point estimates now sit
well below 15 %, but on this host the upper bound is decided by noise.

**Status before the confirmatory run.** The screen was **not met**. A pass was not claimed, and no run was selected or
discarded for its result. How to settle it needs an owner decision: a single declared
confirmatory run on a quiet host (counted whatever it shows), a larger declared round count
(a change to the M08 run length), or more cost reduction.

### Confirmatory run (owner option A), 2026-12-21

One run under `V85_A0_O2_CONFIRMATORY_PROTOCOL.md`, declared and committed before execution.
Source 67c455f, tree b256e3d5. Evidence: `a0/o2-confirm/` (raw rounds, report, both monitor logs,
snapshots before and after, `verdict.json`).

**Verdict: PASS (provisional, exploratory).** No validity criterion was violated: source and
library unchanged, 12 of 12 rounds, no outside process near the load limits, AC power throughout,
no new WHEA, crash, kernel or ext4 event, and `git fsck` passed.

| Engine | Loss, median | Loss, 95 % upper bound (unrounded) | CPU overhead bound | Complete CPU bound |
|---|---|---|---|---|
| Python | 12.48 % | **14.7946 %** (limit 15 %) | 17.61 % (limit 30 %) | 17.23 % |
| Native | 11.98 % | 12.9447 % | 17.16 % | 17.52 % |

How far this goes:

- The margin is 0.21 points. 3 of 12 Python rounds and 1 of 12 native rounds are above 15 % on
  their own. The bound limits the median, not every run.
- r1, r2 and r4 failed and stay on record. r1 and r2 ran older code; r4 ran the same engine code
  and failed at 15.22 % on a noisier host (its rounds ranged from −61.6 to +32.9 %; here from
  10.9 to 16.4 %). The two results on this code are therefore one FAIL and one PASS.
- The quiet median (12.48 %) is higher than r4's 8.63 %, so r4's low median was noise too.
- Both engines miss the preferred 10 % target.
- Formal dedicated-host qualification remains deferred.
- The tested commit failed hosted CI for two reasons found afterwards (V85-D20 and V85-D21). The
  D20 fix changes no per-record function: `a0/d20/hotpath-same.txt` compares the bytecode of
  every function in `pi/` with 67c455f.

## O3 / D18 — Python p99 against V8.4 at matched load

The earlier ~20 % p99 regression was measured closed-loop (rate 0). At rate 0 each version runs
at its own throughput, so the two load levels differ. `tools/hostpath_bench.py` now has `--rate`
(open-loop paced arrivals; an event counts as late when it starts more than 1 ms after its
scheduled time, as in `tools/workload_study.py`). Both versions ran the same tool copy at
3,000 events/s:

- Python data plane, capture off and Python.
- V8.5 with stage timing on and off.
- Two alternating passes of 6 blocks, 30,000 events each (`a0/d18-paced-3000/`).

| Python capture, median of 12 blocks | host p99 |
|---|---|
| V8.4 (4898118) | ≈ 308 µs |
| V8.5, stage timing on | ≈ 330 µs |
| V8.5, stage timing off | ≈ 327 µs |

At matched load the regression is about 6–7 %, not 20 %. Stage timing accounts for about 1 %
(within block-to-block noise). About 6 % remains unexplained on this host. Some blocks had
large late counts (the host's scheduling noise), and those are kept in the raw data.

The residual will be re-measured once the O2 decision fixes the Python engine's wake
behaviour, since the V8.5 changes to that path (wake policy and stage timing) are the
candidates. Regression coverage: the paced comparison is reproducible with `--rate`, and the
raw logs are retained.

### Re-measurement after option B: rule declared before the run

Same procedure as above (`scripts/d18_paced.sh`, 3,000 events/s, two alternating passes of 6
blocks, 30,000 events each), at the commit that adds this text. Statistic: the ratio of host p99
between V8.5 and V8.4 with Python capture, paired by pass and block (12 pairs); its median, with a
percentile bootstrap (20,000 resamples, seed 840204). All blocks count.

- **No regression at matched load**: the one-sided 95 % upper bound of the V8.5/V8.4 ratio, stage
  timing on (the default), is at most 1.00.
- **Regression confirmed**: the one-sided 95 % lower bound is above 1.00.
- **Unresolved** otherwise.

p50, p99.9, CPU per event, late counts and the capture-off arm are reported beside it. Batching may
move the latency of the capture itself (admission to write), which this host p99 does not include.

### Result of the re-measurement

Run once at de2de73 on 2026-12-21, 06:05 to 06:20 UTC. All 12 pairs count. Every event was accepted
and every capture is complete.

| Python capture, 3,000 events/s | V8.4 | V8.5, timing on | V8.5, timing off |
|---|---|---|---|
| p99, median of blocks | 336.7 µs | 275.1 µs | 275.6 µs |
| p99 ratio to V8.4 (one-sided 95 % bounds) | — | **0.795** (0.747 to 0.855) | 0.808 (0.741 to 0.922) |
| p50, median of blocks | 130.2 µs | 145.4 µs | 146.0 µs |
| p50 ratio to V8.4 (bounds) | — | **1.116** (1.114 to 1.120) | 1.130 (1.117 to 1.135) |
| CPU per event, ratio to V8.4 (bounds) | — | 0.863 (0.858 to 0.871) | 0.868 (0.858 to 0.879) |

**Verdict under the declared rule: no regression.** The upper bound, 0.855, is below 1.00.

- **Cause.** The gap was 8 % before 0c4dcbf and is gone after it. That commit made the Python writer
  wake in batches and shortened admission. This supports the explanation that the tail came from a
  writer waking for each record and competing for the interpreter lock. The section
  below separates the two changes.
- **p50 is worse.** With capture on, the median host path is about 15 µs slower than in V8.4. It was
  not slower before 0c4dcbf (ratio 0.992). This is registered as V85-D22.
- **Load.** The run started on an idle machine, but other builds on it resumed during pass 1.
  Their mean load, in percent of one CPU, was:

  | Pass | V8.4 | V8.5, timing on | V8.5, timing off |
  |---|---|---|---|
  | 1 | 30 | 11 | 140 |
  | 2 | 197 | 189 | 111 |

  In pass 1 V8.4 had somewhat more load than V8.5 with timing on; in pass 2 the load was similar.
  V8.5 has the lower p99 in all 12 pairs, so the load does not explain the verdict. It does make the absolute values less reliable.
- **Limits.** One WSL2 laptop, one rate, a loopback device. It is not a formal performance result.

### Batching against immediate in the same code (V85-D22)

An exploratory comparison at de2de73 on an idle machine, with Python capture at 3,000 events/s. Only
the wake policy differs. 8 pairs of 15,000 events, in alternating order (`a0/d22-p50/`).

| Policy | p50 | p99 | CPU per event |
|---|---|---|---|
| `immediate` | 127.8 µs | 313.1 µs | 349.0 µs |
| `batch:64:10000` (Python default) | 142.8 µs | 250.4 µs | 287.5 µs |

- Batching raises p50 in every pair (5 to 22 %) and lowers p99 in every pair (10 to 23 %).
- With `immediate`, p50 is at the V8.4 level. So the batching default causes the p50 increase, and most of the p99 gain.
- The likely mechanism is not proven: a batch keeps the writer busy for longer without a pause, and
  events that arrive meanwhile share the interpreter lock with it.
- This is the cost of owner decision O2, option B. That decision was made for capture throughput
  loss, before this p50 cost was known. `wake_policy='immediate'` avoids it.
