# V8.5 stage A4: memory and resource impact

**Current result: E1 is met on `74a1425`. It was not met on `c8c116c`; the cause was a reference cycle, now corrected (A4-F10). See the last section. With the new defaults, `0a26226` meets it again for one hour ([closure report](V85_A4_CLOSURE_REPORT.md#6-verification)).**

Status: **exploratory (WSL2).** A4 adds no allocation, buffer, thread or descriptor. Measured on `04e7eba`.

## Static change

| Item | Change |
|---|---|
| Engine members | `notify_after_unlock_` (bool), `producer_cpu_` (int), `own_cpus_` (`cpu_set_t`, 128 bytes), `placeable_` (bool), `writer_cpu_` (int), `placements_` (u64), `placed_` (time point): about 160 bytes per engine, fixed |
| Queue buffers | Unchanged. Reservation in `start`: `min(max_pending_bytes, Q × M) + M` for each of the incoming and outgoing buffers ([A3 acceptance](V85_A4_A3_FINAL_ACCEPTANCE.md)) |
| Heap in steady state | None added. Placement uses a stack `cpu_set_t` and two system calls, under the mutex, at most once per 10 ms |
| Threads, descriptors | Unchanged: one writer thread and one capture file per capture |
| `pb_wake_config`, `pb_wake_stats`, `pb_engine_*` symbols | Unchanged in size and number. One enum value added |

## Measured: the A4 runtime per policy (closed loop, 8,000 events, 3 repetitions)

`scripts/a4_rss.py` samples `/proc/PID/status` every 20 ms while the runtime runs: `VmHWM` (peak RSS), threads,
descriptors. Output: `a4/rss.json`. All 24 runs exited 0 with complete sessions; every capture was complete.

| Policy | Peak RSS (KiB), 3 runs | Threads | Descriptors |
|---|---|---|---|
| no capture | 10,344 / 10,272 / 10,304 | 3 | 5 |
| `immediate` | 10,516 / 10,500 / 10,684 | 4 | 6 |
| `colocated` | 10,512 / 10,492 / 10,496 | 4 | 6 |
| fixed 4 | 10,492 / 10,476 / 10,564 | 4 | 6 |
| fixed 16 | 10,536 / 10,492 / 10,516 | 4 | 6 |
| fixed 64 | 10,544 / 10,472 / 10,480 | 4 | 6 |
| timeout | 10,588 / 10,544 / 10,584 | 4 | 6 |
| adaptive (64, 2 ms) | 10,552 / 10,512 / 10,408 | 4 | 6 |

Capture adds about 0.2 MiB of resident memory, one thread (the writer) and one descriptor (the file) under every policy.
The policies do not differ beyond run-to-run spread (about 0.1–0.2 MiB). The reserved queue buffers are mostly
untouched at this rate, so they do not count as resident.

## Queue high water (C interface, from the wake analysis)

| Policy | High water at 200 / 1,000 / 3,000 / 10,000 records/s |
|---|---|
| `immediate` | 1 / 2 / 1 / 6 |
| `colocated` | 1 / 4 / 2 / **62** |
| fixed 4 | 1 / 4 / 4 / 6 |
| fixed 16 | 2 / 3 / 8 / 18 |
| fixed 64 | 1 / 5 / 9 / 27 |
| timeout | 1 / 4 / 8 / 26 |
| adaptive | 1 / 1 / 3 / 12 |

All are far below the queue limit. `colocated` holds the most records when the producer saturates its CPU
([wake analysis](V85_A4_WAKEUP_AND_CONTEXT_SWITCH_ANALYSIS.md)). It stays bounded by the configured limit, with an
explicit `queue_limit` refusal beyond it (fault matrix, saturation row).

## CPU

Process CPU per event is in the [matched evidence](V85_A4_MATCHED_BENCHMARK_EVIDENCE.md). `colocated` places the writer
on the producer's CPU. It uses no CPU outside the writer's own starting set, and it restores that set when the policy
changes.

## Allocation baseline

The A3 allocation check (0 steady-state allocations on the acquisition and writer threads) is part of the inherited
suite and passes at `04e7eba` (gate, `a4/verify-2/gate/`). It runs under the default policy. `colocated` adds no
allocating call on the writer path: `sched_getcpu`, `pthread_setaffinity_np` and a stack `cpu_set_t`.

## Limits

RSS was sampled at 20 ms intervals, so a peak shorter than that is still caught by `VmHWM`, which the kernel keeps.
One rate in the closed loop. WSL2 only. Not part of the matched campaign: it ran afterwards, on a quiet machine.

## Corrective campaign

The new adaptive controller adds a few integers per engine and no allocation, thread or descriptor. The A3 allocation check passes on
`94732a0`. Resident memory was **not** sampled again, so the table above still describes `04e7eba`.

Highest queue depth on `94732a0`, three repetitions: `colocated` 12–14 at 3,000/s and 55–63 at 10,000/s; adaptive 2–4 and 11–16;
`immediate` 1–2 and 5–6. All are far below the queue limit.

## Upstream-assisted campaign (`f9fdfc8`)

The new hashing path adds no allocation, thread, descriptor or per-capture state. The allocation check passes.

| Measure | Result |
|---|---|
| Native resident memory, paced loads up to 10,000/s | 14.4 MiB (median of 5) under every policy, the same as without capture |
| Native resident memory, no pacing | 22–23 MiB, from a queue of about 38,000 records; 14.4 MiB without capture |
| Python resident memory, 3,000/s | 39 MiB for V8.4 and for V8.5 |
| Queue high water, native, 3,000/s paced | 2–3 for `immediate`, `colocated` and adaptive; 8 for `batch` 16 |
| Queue high water, busy producer at 10,000/s | 5 `immediate`, 12 adaptive, 19 `batch` 16, 64 `colocated` |

Over one hour the four native policies stay at 4.6 MiB. A Python process that repeats captures grows from 36 to 45 MiB with the native engine
and from 35 to 37 MiB with the Python engine, which **fails E1** ([analysis](V85_A4_TEST_AND_SANITIZER_EVIDENCE_MANIFEST.md)).

## Architecture campaign (`0fa4bd3`): A4-F6 and A4-F7 corrected

- **A4-F6 cause:** the C library raises its threshold for direct mappings after a large block is freed. Later capture buffers then came from the
  shared heap, which kept the pages. The engine now maps its large buffers directly and returns them when a capture ends.
- **A4-F7 cause:** each opened client registered a named logger for the life of the process. The logger is no longer registered.
- Each correction has a regression test, and three planted defects check that the tests notice its removal.
- **One hour on the final code:** All six series pass on 0fa4bd3: four native policies and both Python-hosted engines, just over one hour each. The largest upper bound is 0.76 MiB/h (Python engine) against a limit of 1.

## Final campaign (`c8c116c`): A4-F6 reopened

| One-hour series | Memory, MiB | Slope, MiB/h | Upper bound (limit 1) | E1 |
|---|---:|---:|---:|---|
| `immediate`, `colocated`, `batch:16`, `adaptive` | 4.5 → 4.6 | 0.00 | 0.00 | PASS |
| Python host, native engine | 35.39 → 36.96 | 0.83 | 0.90 | PASS |
| Python host, Python engine | 34.48 → 35.99 | 0.93 | **1.045** | **FAIL** |

The failure stands and the run was not replaced. On `0fa4bd3` the same series passed at 0.76, helped by a drop of about 0.6 MiB in the middle of the run, so that pass had little margin.

**What is known.** In four 150-second trials with many captures, memory in use by Python and by the C allocator stayed flat while resident memory crept up by 0.1 to 0.3 MiB and slowed.
Asking the allocator to return free memory recovered about 0.5 MiB. That points to held but unused memory; it does not prove it.

**A three-hour run then showed steady growth,** by a rule written beforehand, and in **both** engines. The guess above, held but unused memory, was wrong.

**Cause (A4-F10).** The native data plane's analyzer and its six window views referred to each other. Python frees such a cycle only when its garbage collector
runs, and that happened 6 times in 70 minutes. Until then each closed client kept its data plane, about 7 KB. The defect came with the V8.5 data plane; the
capture engines are not involved.

| Evidence, eight copies of the endurance program for 70 minutes | Memory in use, MiB/h |
|---|---|
| Unmodified, three seeds, Python engine | +0.45, +0.69, +0.81 |
| Unmodified, native engine | +1.04 |
| Garbage collected before each reading, two seeds | +0.08, +0.04 |
| Without the periodic source check, two seeds | −0.08, −0.11 |

The last pair happened to collect more often, so it does not clear the cycle: those runs also ended with 40 and 48 uncollected analyzers, the unmodified ones with 84 to 118.
In all eight, freeing them brought memory in use back to 5.7 to 5.8 MB.

**Correction.** The views hold the native plane and the shared lengths instead of the analyzer (`74a1425`). No interface, default or format changes. Two regression tests fail without it.

| Python-hosted series, 3 hours each | Slope, MiB/h | Upper bound (limit 1) | E1 |
|---|---:|---:|---|
| `c8c116c`, Python engine | 1.23 | 1.258 | **FAIL** |
| `c8c116c`, native engine | 1.27 | 1.298 | **FAIL** |
| `74a1425`, Python engine | 0.10 | **0.112** | **PASS** |
| `74a1425`, native engine | 0.06 | **0.072** | **PASS** |

Same program, seed and settings, one run each, 8,982 verified captures and 997 forced kills on `74a1425`. In its last two hours growth is 0.11 and 0.06 MiB/h.
The four native policies were not run again: the correction touches no C++ file. The failed runs are kept (`w/endure-f8`, `w/e1-long`). Nothing longer than three hours was run.
