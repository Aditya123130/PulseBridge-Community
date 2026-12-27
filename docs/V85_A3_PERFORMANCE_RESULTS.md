# V8.5 stage A3: performance results

All figures are local and provisional: one WSL2 machine (16 CPUs, kernel 6.18), pseudo-terminals and the software
device, g++ 15.2. None is a hardware or dedicated-host measurement. The method was fixed before the first run
(`a3/PREDECLARED_RULES.md`) and is the A2 method, unchanged: `tools/serial_baseline.py --capture` (12 rounds per run,
three sessions per round: no capture, `immediate`, `batch`; 8,000 events each; rotating order; one-sided 95 % bound of
the paired median, unrounded) and `tools/runtime_baseline.py` once per source. A2 is an export of `0101ee1`; A3 is
`5de54c5`. Runs alternated A2, A3. The wake policy and batching were not changed.

## Capture benchmark, run by run

| Run | Start → end load | `immediate` loss, median (bound) | `immediate` CPU, median (bound) | `batch` loss, median (bound) | `batch` CPU, median (bound) | Timeouts | Status |
|---|---|---|---|---|---|---|---|
| A2-1 | 1.57 → 2.09 | 11.49 % (13.81) | 51.58 % (53.98) | 0.35 % (0.62) | 11.99 % (12.89) | 0 | Valid |
| A3-1 | 1.66 → 0.77 | 11.57 % (12.02) | 50.90 % (53.81) | 1.62 % (2.52) | 15.14 % (16.09) | 0 | Valid |
| A2-2 | 1.61 → 3.05 | 12.78 % (14.82) | 51.38 % (58.77) | 1.38 % (3.67) | 14.49 % (17.14) | 0 | Valid, **disturbed** |
| A3-2 | 2.16 → 2.20 | 13.54 % (14.45) | 55.33 % (59.37) | 3.12 % (4.55) | 16.08 % (17.90) | 0 | Valid |
| A2-3 | 1.67 → 1.53 | 10.40 % (12.11) | 49.79 % (53.28) | 1.60 % (1.98) | 13.38 % (14.47) | 0 | Valid (extra pair) |
| A3-3 | 1.84 → 1.13 | 12.17 % (14.13) | 54.80 % (56.67) | 2.55 % (3.85) | 15.38 % (18.43) | 0 | Valid (extra pair) |

"Loss" is throughput loss against the no-capture session of the same round; "CPU" is added process CPU. Every
session completed and every record is present, so no run is invalid and no round was dropped.

- A2-2 ended at load 3.05. Another project's program (`linux.py` of an emulator, 89 % CPU) was running, so the
  predeclared rule applied: the run is kept, marked disturbed, and the extra pair A2-3/A3-3 was made.
- A3-1 and A3-2 started slightly above the 1.5 start load (1.66, 2.16). The cause was other projects' disk scans
  (`du`), recorded in `a3/perf/*-before.txt`. These runs are reported as they are, not repeated.
- A first A2 runtime baseline was interrupted by a restart of the WSL virtual machine at 07:32 UTC, which I did not
  cause. Its log is kept as `a2-runtime-interrupted-by-vm-restart.log`, and the baseline was run again in full.
- The A3 runs record `dirty=True` only because the A3 documents were uncommitted. The code was `5de54c5`.

## Against the limits

| Mode | Limit | A2 (3 runs) | A3 (3 runs) | Decision |
|---|---|---|---|---|
| `immediate` | Loss ≤ 15 % (bound) | 12.11–14.82 % | 12.02–14.45 % | Pass in every run, both sources; above the 10 % preference |
| `immediate` | Added CPU ≤ 30 % | 49.8–51.6 % median | 50.9–55.3 % median | **Fail, unchanged: A2-F1, assigned to A4** |
| `batch` | Loss ≤ 15 % (bound) | 0.62–3.67 % | 2.52–4.55 % | Pass, within the 5 % stretch in every run |
| `batch` | Added CPU ≤ 30 % | 11.99–14.49 % | 15.14–16.08 % | Pass |

A2-F1 is not re-decided here. The budget is unchanged, and the failure is not reclassified.

## A2 against A3, pooled (exploratory)

The predeclared rules ask whether A3 changed the results; they name no significance test. To answer, I pooled the 36
rounds of each source and ran a two-sided permutation test of the difference of medians (20,000 permutations, seed 1;
`a3/perf/pooled.txt`, script `a3_perf_pool.py`). This analysis was chosen after the runs. It is exploratory, and no
limit decision depends on it.

| Mode | Quantity | A2 median | A3 median | A3 − A2 | p |
|---|---|---|---|---|---|
| `immediate` | Added process CPU | 51.27 % | 53.44 % | +2.17 points | 0.078 |
| `immediate` | Throughput loss | 11.64 % | 12.05 % | +0.40 points | 0.34 |
| `batch` | Added process CPU | 13.12 % | 15.26 % | +2.14 points | 0.007 |
| `batch` | Throughput loss | 0.68 % | 2.25 % | +1.57 points | 0.005 |
| no capture | Process CPU per event | 126.9 µs | 126.5 µs | −0.3 % | 0.83 |

- **`immediate`:** no difference was found. A3 neither improved nor worsened A2-F1.
- **`batch`:** A3 is measurably slower. Throughput loss is about 1.6 points higher and added CPU about 2.1 points higher. This
  is recorded as finding **A3-P1** in the [register](V85_A3_OPEN_FINDINGS_REGISTER.csv). It stays within every limit,
  including the 5 % stretch. Its cause has not been established. The raw per-event CPU of `batch` sessions differs by
  only +1.4 % (p = 0.09), so the effect is small against the run-to-run spread. One candidate, not tested, is the
  encoding into the bounded queue buffer before the writer is woken. A3 does not alter batching to remove it.

## Runtime baseline (`tools/runtime_baseline.py`)

| Quantity | A2 | A3 |
|---|---|---|
| Start, no capture, median (p99) | 231 µs (479) | 235 µs (506) |
| Start with capture, median (p99) | 434 µs (668) | 654 µs (954) |
| Stop with capture, median (p99) | 237 µs (433) | 248 µs (486) |
| Destroy with capture, median (p99) | 12 µs (89) | 39 µs (191) |
| Closed-loop runtime overhead per event, median | 221 ns | 211 ns |
| Paced 3,000/s, `immediate`: process CPU per event | 154.8 µs | 153.0 µs |
| Paced 3,000/s, `batch`: process CPU per event | 106.6 µs | 104.0 µs |
| Paced, peak RSS above idle, `batch` | 692 KiB | 700 KiB |
| Burst, p50 / p99 median of 7 runs | 53 µs / 283 µs | 55 µs / 289 µs |
| Burst, late share above 1 ms, worst run | 0 | 3.9 % (p99 3.3 ms) |
| Dropped records | 0 | 0 |

- Start with capture costs about 220 µs more, and destroy about 27 µs more. This is the expected price of reserving
  and releasing the bounded queue buffers once per session
  ([allocation architecture](V85_A3_ALLOCATION_ARCHITECTURE.md)), in exchange for no allocation while the session
  runs.
- One of the seven A3 burst runs had 3.9 % of events late. During that baseline another project's `git status` and
  `du` were using CPU, and the end load was 2.69 (`a3/perf/a3-runtime-after.txt`). Under the rules this is not a
  disturbed run (end load below 3), so it is reported as measured. The other six A3 runs had no late event.

## Topology

The roadmap's A3 topology question was whether a single-producer, single-consumer ring or a leased pool is needed.
The measurements say no, for this stage:

- The acquisition thread no longer allocates ([allocation baseline](V85_A3_ALLOCATION_BASELINE.md)).
- Closed-loop runtime overhead is unchanged (211 against 221 ns per event).
- The A2 gate placed the correction of the `immediate` CPU cost in the wake policy (A2-F1,
  A4), not in the queue structure, and A3 measured no change there.

No lock-free structure was built, as the stage prompt requires.

## Evidence

`a3/perf/` holds every run's JSON, log, before and after `ps`/load records, `notes.txt`, `pooled.txt` and the
interrupted log. The scripts are `a3_perf.sh`, `a3_perf_resume.sh`, `a3_perf_summary.py` and `a3_perf_pool.py`. The
[evidence manifest](V85_A3_EVIDENCE_MANIFEST.md) lists every file with its SHA-256.
