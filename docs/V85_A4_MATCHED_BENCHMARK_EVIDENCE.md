# V8.5 stage A4: matched benchmark evidence

Status: **exploratory (WSL2 laptop host, software pty device). Not a formal performance qualification.** Rules were
fixed before the first run (`a4/PREDECLARED_RULES.md`). Source under test: `04e7eba1dedc7d58d75e4dce0d0ec315dbfcab3c`
(tree `f2ebec0083b42f35701102962b9be95dab10edb5`), compared in the same blocks with the A2 qualified source `0101ee1`
and the A3 source `5de54c5`, each built by its own `native/build.py` (g++ 15.2).

## Procedure

- Workload: the A2/A3 closed serial loop (`tools/serial_baseline.py` `native()`), 8,000 events, pty software device
  (one device build for all sources), `--queue 65536`, capture `--capture-queue 65536`, fsync off, file in a private
  temporary directory.
- 14 variants in every block, order rotated by one position per block; each capture run is paired with the `none` run of
  its own source in the same block.
- Pilot of 10 blocks; the rule gave n = clamp(ceil((1.96 × s / 2)^2), 20, 60) = **20 blocks** (pilot s of the
  `colocated` CPU overhead was small). Blocks 10–19 were then run; n was not changed afterwards.
- Load: 1-minute load below 2.0 before each block (14 waits, longest 50 s; highest load at a block start 1.74). Nothing
  else ran (the full verification had finished; the wake and Python runs came after).
- Failed runs: **0** in the final campaign. A first launch failed on every run with a harness error
  (`'Device' object has no attribute 'report'`, read before the device closed). It produced no measurements, was stopped,
  is kept in `a4/campaign/harness-error-1/`, and the harness was corrected before the pilot.
- Statistic: median of per-block paired values; 95 % percentile-bootstrap CI (10,000 resamples, seed 85004).

## Results (20 blocks; all captures complete, written = admitted, 0 refused)

| Source / policy | Events/s | Process CPU / event | Added CPU (95 % CI) | Loss (95 % CI) | Voluntary / involuntary switches per event |
|---|---|---|---|---|---|
| A4 none | 3,252 | 124.1 µs | — | — | 2.01 / 0.000 |
| A4 `immediate` (default) | 2,873 | 186.8 µs | **51.0 %** (49.3–52.6) | 11.5 % (11.0–12.2) | 3.01 / 0.000 |
| A4 **`colocated`** | 2,987 | 155.1 µs | **24.7 %** (23.4–26.2) | 8.5 % (7.5–9.1) | 3.01 / 0.800 |
| A4 fixed 4 (`batch:4:2000`) | 3,146 | 146.9 µs | 18.8 % (17.8–19.7) | 3.5 % (2.6–4.2) | 2.26 / 0.000 |
| A4 fixed 16 (`batch:16:2000`) | 3,240 | 139.3 µs | 12.0 % (11.4–13.1) | 0.7 % (−0.2–1.4) | 2.26 / 0.000 |
| A4 fixed 64 (`batch:64:2000`) | 3,244 | 138.7 µs | 12.1 % (11.8–12.4) | 0.4 % (−0.4–1.0) | 2.26 / 0.000 |
| A4 timeout (`batch:65536:2000`) | 3,224 | 139.3 µs | 12.3 % (11.1–12.9) | 0.9 % (0.3–1.6) | 2.26 / 0.000 |
| A4 adaptive (`adaptive:64:2000`) | 3,096 | 155.0 µs | 24.1 % (23.0–26.2) | 5.2 % (4.0–5.9) | 2.37 / 0.000 |
| A3 none | 3,252 | 123.9 µs | — | — | 2.01 / 0.000 |
| A3 `immediate` | 2,877 | 187.2 µs | 51.1 % (49.4–52.2) | 11.3 % (10.6–12.4) | 3.01 / 0.000 |
| A3 `batch` (16, 2 ms) | 3,237 | 139.4 µs | 13.0 % (12.3–13.3) | 0.1 % (−0.6–2.1) | 2.26 / 0.000 |
| A2 none | 3,267 | 123.4 µs | — | — | 2.01 / 0.000 |
| A2 `immediate` | 2,905 | 184.3 µs | 49.5 % (48.5–51.1) | 11.0 % (10.6–11.9) | 3.01 / 0.000 |
| A2 `batch` (16, 2 ms) | 3,231 | 139.0 µs | 12.6 % (11.7–13.8) | 1.0 % (−0.1–1.9) | 2.25 / 0.000 |

Limits: loss ≤ 15 % mandatory, ≤ 10 % preferred, ≤ 5 % stretch; added CPU ≤ 30 %.

| Policy | CPU ≤ 30 % (upper CI) | Loss ≤ 15 % | ≤ 10 % | ≤ 5 % |
|---|---|---|---|---|
| `immediate` (default) | **No** (52.6 %): A2-F1 reproduced | Yes | No (12.2 %) | No |
| `colocated` (`immediate` semantics) | **Yes** (26.2 %) | Yes | Yes (9.1 %) | No |
| fixed 4 | Yes | Yes | Yes | Yes (4.2 %) |
| fixed 16, fixed 64, timeout | Yes | Yes | Yes | Yes |
| adaptive (64, 2 ms) | Yes | Yes | Yes | No (5.9 %) |

## Reading

- `colocated` halves the added CPU of `immediate` (51.0 → 24.7 %) while keeping one wake per record (3.01 voluntary
  switches per event, as `immediate`). Its involuntary switches (0.80 per event) show the writer and the producer
  sharing a CPU, which is the intended mechanism.
- Batching policies are cheaper still, but they are not `immediate`; they are reported as batching results only.
- `adaptive` with a 2 ms budget settles near a target of 3 at about 3,000 events/s (B/2 ÷ gap), so it behaves like a
  small fixed batch with more wakes. It is not better than fixed 16 or 64 here.
- A2, A3 and A4 `immediate` and `batch` agree within their intervals: A4 did not change those paths' cost
  ([A3-P1](V85_A4_A3P1_INVESTIGATION.md)).
- Not measured here, and why: queue high water and wake counters (the runtime summary does not report them, and adding
  them would change runtime output). They were measured through the C interface instead
  ([wake analysis](V85_A4_WAKEUP_AND_CONTEXT_SWITCH_ANALYSIS.md)). p50/p95/p99/p99.9 of the capture path are not
  produced by this closed loop; Python latency percentiles are in the [Python p99 report](V85_A4_PYTHON_P99_REPORT.md).
  Process RSS was not sampled in this campaign; see [memory and resources](V85_A4_MEMORY_AND_RESOURCE_IMPACT.md).

## Raw data

`a4/campaign/runs.jsonl` (280 runs, one JSON line each, with the runtime's capture summary), `programs.json` (sources
and binaries), `pilot-evaluation.json`, `evaluation.json`, `a3p1.json`, `pilot.out`, `main.out`, `load-start.txt`,
`load-end.txt`. Scripts: `scripts/a4_campaign.py`, `a4_campaign_eval.py`, `a4_p1.py`. Seeds: bootstrap 85004; the
workload is deterministic.
