# V8.5 stage A4: writer scheduling comparison

Status: **exploratory (WSL2).** Alternatives and their implementation: [ADR](V85_A4_ADR.md). Two sources of evidence:

- cost in the closed serial loop, 20 matched blocks ([matched evidence](V85_A4_MATCHED_BENCHMARK_EVIDENCE.md));
- wake counts, batch sizes and queue wait at paced rates through the C interface
  ([wake analysis](V85_A4_WAKEUP_AND_CONTEXT_SWITCH_ANALYSIS.md)).

Each batching policy below uses a 2 ms budget. Those runs are batching results. They are not `immediate` results.

## Cost (closed loop, about 3,000 records/s, 20 blocks; median and 95 % CI)

| Policy | Semantics | Added CPU | Loss | Limits met (CPU ≤ 30 %; loss ≤ 15 / 10 / 5 %) |
|---|---|---|---|---|
| `immediate` | per record | 51.0 % (49.3–52.6) | 11.5 % (11.0–12.2) | CPU **no**; loss 15 % yes, 10 % no |
| `colocated` | per record | 24.7 % (23.4–26.2) | 8.5 % (7.5–9.1) | CPU yes; loss 15 % and 10 % yes; 5 % no |
| fixed 4 | batch of 4 or 2 ms | 18.8 % (17.8–19.7) | 3.5 % (2.6–4.2) | all |
| fixed 16 | batch of 16 or 2 ms | 12.0 % (11.4–13.1) | 0.7 % (−0.2–1.4) | all |
| fixed 64 | batch of 64 or 2 ms | 12.1 % (11.8–12.4) | 0.4 % (−0.4–1.0) | all |
| timeout | 2 ms only | 12.3 % (11.1–12.9) | 0.9 % (0.3–1.6) | all |
| adaptive (64, 2 ms) | EWMA target | 24.1 % (23.0–26.2) | 5.2 % (4.0–5.9) | CPU yes; loss 15 % and 10 % yes; 5 % no |

## Latency and wakes (paced, C interface; from `a4/wakes.json`)

| Policy | Max queue wait at 1,000 / 3,000 / 10,000 per s | Notifies per record at 10,000 per s | Max batch at 10,000 per s |
|---|---|---|---|
| `immediate` | 0.44 / 0.31 / 0.56 ms | 0.947 | 6 |
| `colocated` | 3.3 / 0.29 / **6.2 ms** | 0.911 | 62 |
| fixed 4 | 2.6 / 1.2 / 0.58 ms | 0.249 | 6 |
| fixed 16 | 2.3 / 2.5 / 1.7 ms | 0.062 | 17 |
| fixed 64 | 4.0 / 2.9 / 2.7 ms | 0.000 | 27 |
| timeout | 2.2 / 2.4 / 2.6 ms | 0.000 | 26 |
| adaptive (64, 2 ms) | 0.40 / 0.89 / 1.0 ms | 0.113 | 11 |

The 2 ms budget is a scheduling target, not a deadline. The worst waits above it (fixed 64: 4.0 ms at 1,000/s) are
timer and scheduler delay on WSL2. They are within the engine's bound of budget plus scheduling slack, which the fault
matrix checks at 500 ms.

## Ranking and dispositions

| Policy | Disposition | Evidence |
|---|---|---|
| `colocated` | **Kept, opt-in. Corrective candidate for A2-F1 under `immediate` semantics.** It meets the 30 % CPU limit with its whole CI (≤ 26.2 %) and the 10 % preferred loss limit, but not the 5 % stretch | It halves the cost of `immediate` and keeps one wake per record. Cost: when the producer saturates its CPU, the writer waits for that CPU. Maximum queue wait was 6.2 ms at 10,000/s, against 0.56 ms for `immediate` |
| `immediate` | Kept as the default, unchanged. Fails the CPU limit (A2-F1) | 51.0 % |
| fixed 16 | Kept: the cheapest per-record cost together with fixed 64 and timeout, and a bounded latency | 12.0 %, 0.7 % |
| fixed 64 | Kept. Same cost as fixed 16, but holds records longer at low rates | 12.1 %; maximum wait 4.0 ms at 1,000/s |
| timeout | **Not recommended.** No cost advantage over fixed 16 or 64, and every record waits for the budget at all rates | 12.3 %; every row waits about the full budget |
| fixed 4 | **Not recommended** as a general policy. It costs 7 points more than fixed 16 and still batches | 18.8 % |
| adaptive (64, 2 ms) | **Kept, opt-in, not recommended as a default.** Lowest batching latency at every rate, but in the closed loop it costs twice fixed 16. At about 3,000/s it settles on a target near 3 (B/2 ÷ gap), so it wakes more often | 24.1 %; 0.40–1.0 ms maximum wait. It oscillates at small targets (A4-F1: 272 target changes in 9,000 admissions at 3,000/s) |
| empty-to-nonempty | Equivalent to `immediate` (ADR). Not a separate policy | `notifies ≤ batches` in all 28 runs |
| bulk enqueue | Rejected without ABI approval (ADR) | — |

## Owner decisions this comparison informs

1. Whether `colocated` becomes the native default, or is accepted as the A2-F1 resolution while `immediate` stays the
   default. It is not a default today.
2. Whether to expose `colocated` to Python `CaptureConfig`. It is not exposed today.
3. `adaptive` stays opt-in. Nothing here argues for making it the default.

## Limits

One host (WSL2, 16 CPUs), one closed workload, the pty software device, one budget (2 ms). Batching policies with longer
budgets were not compared here: the A2 and A3 `batch` defaults are already characterised in those stages. Bare-metal
cross-CPU wakes are usually cheaper, so on bare metal `immediate` may cost less and `colocated` may gain less.

## Corrective campaign: revised dispositions

Results: [matched evidence](V85_A4_MATCHED_BENCHMARK_EVIDENCE.md). These replace the rows above where they differ.

| Policy | Disposition |
|---|---|
| `immediate` | Default, by owner decision. Fails the CPU limit (49.8 %): A2-F1 open |
| `colocated` | Approved as an explicit opt-in, in C, C++ and Python (native engine only). Meets the CPU limit (24.7 %). Long waits if the producer saturates its CPU (A4-R1) |
| fixed 16, fixed 64 | The cheapest options (12.0–12.6 %) where a bounded delay is acceptable |
| adaptive (64, 2 ms) | Opt-in. No longer oscillates (A4-F1 corrected), but adds 31.0 % CPU, over the limit (A4-F4). **Not recommended at about 3,000/s**: fixed 16 costs less than half |
