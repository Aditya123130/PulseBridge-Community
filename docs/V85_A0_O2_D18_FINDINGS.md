# V8.5 A0 — O2 (Python capture loss) and O3/D18 (Python p99) findings

Status: **O2 decided (option B); Python screen not yet met, work in progress. D18 root-caused (mostly a load artifact), residual open.**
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

**Status.** The screen is **not met**. A pass is not claimed, and no run was selected or
discarded for its result. How to settle it needs an owner decision: a single declared
confirmatory run on a quiet host (counted whatever it shows), a larger declared round count
(a change to the M08 run length), or more cost reduction.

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
