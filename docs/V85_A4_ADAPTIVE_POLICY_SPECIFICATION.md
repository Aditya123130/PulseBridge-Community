# V8.5 stage A4: adaptive wake policy specification

Status: **specification of the implemented policy** (`PB_WAKE_ADAPTIVE = 2`, `--wake adaptive[:N[:US]]`, Python
`wake_policy='adaptive'`). Unchanged in A4 apart from this record. **Opt-in: it is not a default** and stays so until the
owner approves otherwise. Source: `native/capture_engine.cpp` (`observe_gap`, `must_wake`, `take_batch`,
`wait_locked`); the Python engine mirrors it (`pi/capture.py`).

## Parameters

| Name | Meaning | Range |
|---|---|---|
| `max_batch` (N) | Upper bound of the target batch | 1..65536 |
| `budget_ns` (B) | Longest intended wait of the oldest queued record before the writer takes the queue | 1 ns..flush interval |

## State (bounded, fixed size)

`ewma_gap_` (u64 ns), `last_admit_` (u64), `target_` (1..N), `since_target_` (u64 admissions since the last change),
`armed_`, `waiting_`, `linger_until_`, `first_queued_`. No allocation; nothing grows with time or rate.

## Rules

| Input required by §7 | Rule as implemented |
|---|---|
| Arrival EWMA | At each admission: gap = time since the previous admission, capped at 1 s; `ewma += (gap − ewma) / 16` (integer, signed) |
| Target | `wanted = clamp(B / 2 / max(ewma, 1), 1, N)`: the records expected in half the budget |
| Hysteresis | The target changes only when `wanted` differs from it by at least `max(1, target / 4)` |
| Minimum dwell | ... and only after 32 admissions at the current target |
| Collapse | When `wanted` is 1 the target drops to 1 at once (low rate: no record waits for a batch that will not fill) |
| Oldest age | The writer takes the queue no later than B after the oldest queued record was admitted (`due = first + B`), plus scheduling delay |
| Occupancy | A waiting writer is woken when the queue reaches the target, or at half the record or byte limit (`pressure()`), whichever comes first |
| Linger | After taking 2 or more records the writer keeps a deadline one budget ahead, so the next records need no notify |

## Properties and how each is verified

| Property | Argument | Verification |
|---|---|---|
| No lost wakeup | `waiting_` and `armed_` are set and read under the engine mutex. A waiting writer without a deadline covering every queued record (`!armed_`) is woken by the next admission | Planted defect "unarmed writer not woken for a held record" (engine and Python); TSan |
| No indefinite wait | Every queued record is covered by a deadline at most B away, and stop, cancel and failure wake the writer | `test_a_partial_batch_is_written_within_the_budget`; the A4 matrix's low-rate case (each record taken within B plus scheduling slack) |
| No starvation | The writer takes the whole queue; ordering is FIFO; admission never waits for the writer | Order checks of every verified capture |
| Bounded notifications | At most one notify per writer wait (`waiting_` cleared at the notify) | `notifies <= batches` in the wake measurements ([analysis](V85_A4_WAKEUP_AND_CONTEXT_SWITCH_ANALYSIS.md)) |
| No oscillation | The dwell limits changes to one per 32 admissions; hysteresis needs a 25 % difference; the EWMA (1/16) smooths single gaps. A collapse needs `ewma >= B / 2`, which one short gap cannot cause | `test_adaptive_grows_at_high_rate_and_collapses_when_idle`; `target_changes` reported per run. **Not met at small targets (A4-F1):** the 25 % band rounds to 1 below a target of 8, so at 3,000/s with B = 2 ms the target changed 272 times in 9,000 admissions, close to the dwell bound of 281 ([analysis](V85_A4_WAKEUP_AND_CONTEXT_SWITCH_ANALYSIS.md)). Bounded, with no lost wakeup or starvation, but oscillating |
| Low-rate partial batch flushes | Partial batches are taken at the budget and then follow the unchanged flush rule (flush interval) | A4 matrix low-rate case; `test_a_partial_batch_is_written_within_the_budget` |
| Safe fallback | `immediate` (default) and fixed `batch` stay selectable at any time; `set_wake` applies at the writer's next wait | `concurrent_use_with_wake_policies` (policy changed while producers run) |

## Explicit limits

- B bounds the wait to the writer's take, not to durability. Durable (synced) still follows the capture's sync rule.
- Scheduling delay on a general-purpose OS is not bounded; the budget is a target, not a real-time guarantee.
- Adaptive does not place the writer. `colocated` is a separate, `immediate`-semantics policy.
