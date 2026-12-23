# V8.5 stage A4: adaptive wake policy specification

Status: **specification of the implemented policy** (`PB_WAKE_ADAPTIVE = 2`, `--wake adaptive[:N[:US]]`, Python
`wake_policy='adaptive'`). **Opt-in: it is not a default** and stays so until the owner approves otherwise. The target
controller was replaced in the A4 corrective campaign (`94732a0`, finding A4-F1); the wake, take and linger rules are
unchanged. Source: `native/capture_engine.cpp` (`AdaptiveTarget`, `must_wake`, `take_batch`, `wait_locked`); the Python
engine mirrors the controller with the same integer arithmetic (`_AdaptiveTarget` in `pi/capture.py`).

## Parameters

| Name | Meaning | Range |
|---|---|---|
| `max_batch` (N) | Upper bound of the target batch | 1..65536 |
| `budget_ns` (B) | Longest intended wait of the oldest queued record before the writer takes the queue | 1 ns..flush interval |

## State (bounded, fixed size)

`AdaptiveTarget`: `ewma` (u64 ns), `last` (u64), `since` (admissions since the last change), `resume` (target remembered
across an idle gap), `idle`. Engine: `target_` (1..N), `armed_`, `waiting_`, `linger_until_`, `first_queued_`. No allocation; nothing grows with time or rate.

## Rules

| Input required by §7 | Rule as implemented |
|---|---|
| Arrival EWMA | At each admission: gap = time since the previous admission, capped at 1 s; `ewma += (gap − ewma) / 64` (integer, signed) |
| Target | `q = B / 2 / ewma`, computed in quarters: the records expected in half the budget, clamped to 1..N |
| Hysteresis | Up when `q ≥ 1.5 × target + 0.5`; down when `q ≤ target / 1.5 − 0.5` |
| Bounded step | One change at most doubles or halves the target |
| Minimum dwell | Changes only after 32 admissions at the current target, except the idle collapse |
| Idle collapse | A gap of at least B and at least 16 × `ewma` is idleness, not rate: the target drops to 1 at once and the gap does not enter the EWMA. A second such gap in a row is a low rate and does enter it |
| Restore | 32 admissions after an isolated idle gap, the target held before it is restored if the current rate still supports it |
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
| No oscillation | The up and down thresholds are separated at every target from 1 upwards, so an integer rounding boundary cannot flip the target; the EWMA (1/64) smooths single gaps | Model evaluation against criteria declared first (below); shared admission trace that both engines must reproduce exactly; planted defects for dwell, hysteresis, restore and idle collapse in both engines; `target_changes` in the wake runs ([analysis](V85_A4_WAKEUP_AND_CONTEXT_SWITCH_ANALYSIS.md)) |
| Low-rate partial batch flushes | Partial batches are taken at the budget and then follow the unchanged flush rule (flush interval) | A4 matrix low-rate case; `test_a_partial_batch_is_written_within_the_budget` |
| Safe fallback | `immediate` (default) and fixed `batch` stay selectable at any time; `set_wake` applies at the writer's next wait | `concurrent_use_with_wake_policies` (policy changed while producers run) |

## A4-F1: cause, correction and evidence

**Cause.** The first controller had two paths to oscillation. Its 25 % band, `max(1, target / 4)`, rounds to one record
below a target of 8, and its collapse to 1 ignored the dwell. At 3,000 records/s with B = 2 ms the target changed 272
times in 9,000 admissions, close to the dwell bound of 281.

**Criteria** were declared before any candidate was evaluated (`c/c4/CRITERIA.md`): at most 4 changes per 10,000
admissions at stationary rates, tracking within a factor of 2, steps settled within 512 admissions, growth from idle
within 256, collapse on any gap of at least B, at most 2 changes per burst cycle, and a bounded step. **One criterion was
amended after the first evaluation**: "2 changes per burst cycle" and "at most doubling" cannot both hold for N = 64, so the
restore after an isolated idle gap is exempt from the bounded step. The amendment and its reason are recorded there.

| Offline model, 110 cases (Poisson and exponential arrivals, steps, bursts, idle) | Cases failed | Most changes after warm-up |
|---|---|---|
| First controller | 44 | 628 |
| Corrected controller | **0** | within the criteria |

Evidence: `c/c4/sim-1.json` (a rejected candidate, 29 failures), `c/c4/sim-2-candidate.json`, `c/c4/defects*.json`.

## Explicit limits

- B bounds the wait to the writer's take, not to durability. Durable (synced) still follows the capture's sync rule.
- Scheduling delay on a general-purpose OS is not bounded; the budget is a target, not a real-time guarantee.
- Adaptive does not place the writer. `colocated` is a separate, `immediate`-semantics policy.

## Upstream-assisted campaign: A4-F4

The controller was **not** changed. Its cost fell because the writer's digest is faster on CPUs with SHA instructions.

| `adaptive:64:2000`, 20 matched blocks | Added CPU (limit 30 %) | Loss |
|---|---|---|
| Portable SHA-256 | 31.7 % (30.7–32.1): fails | 7.1 % |
| SHA instructions | **28.3 %** (27.8–29.0): meets | 6.5 % |

**Condition:** this holds only on x86-64 CPUs with SHA instructions. On other CPUs the policy must be assumed to stay over the limit. It
was also measured at one closed-loop rate only, about 3,000 events/s.

### Changing loads

Five blocks of five scenarios on `f9fdfc8` (`u/phase/candidate.jsonl`, `scripts/u_phase.py`), 100 captures, all complete with
written = admitted and no refusal. Descriptive only: no acceptance limit was set for these loads.

| Load on `adaptive:64:2000` | Target at the end | Target changes per phase | Longest wait of the run |
|---|---|---|---|
| Steps 200 → 1,000 → 3,000 → 8,000 → 3,000 → 200/s | 1, 1, 2, 6, 3, 1 | 0, 0, 1, 4, 3, 1 | 2.0–2.1 ms |
| Alternating 500/s and 6,000/s, eight phases | 1 and 5 | 0–1 and 3 | 2.1 ms |
| Bursts of 64 between two phases of 1,000/s | 2 in the bursts, then 1 | **199** in 6,400 events, then 3 | 1.3–1.5 ms |
| Saturated producer at 3,000, 10,000 and 20,000/s, then back to 3,000/s | 2, 9, 14, 4 | 2, 5, 3, 3 | 2.0–2.1 ms |
| 32 busy processes on 16 CPUs | 1, 4, 1 | 0, 25–36, 114–143 | 10.9–13.9 ms |

- **Steady loads and steps are stable**, and the policy recovers: the target returns to 1 at low rates.
- **Under bursts it is not stable.** The target changes about twice per burst of 64. The changes are bounded by the dwell of 32 admissions,
  and neither the records nor the longest wait suffer, but the A4-F1 correction covers steady loads, not bursts.
- **The settled target depends on the path.** At 3,000/s it is 2 when the rate rises and 3–4 when it falls, because of the hysteresis. That
  changes the CPU cost: 54 µs per event on the way up, 39–44 µs on the way down.
- **At low rates it saves nothing** against `immediate` (82 µs per event for both at 1,000/s). `batch` 16 costs 41 µs there.
- On an overloaded host every policy except `colocated` waits 9–14 ms (`immediate` 10.7–10.8 ms), so that wait comes from the host's
  scheduling, not from the policy.
