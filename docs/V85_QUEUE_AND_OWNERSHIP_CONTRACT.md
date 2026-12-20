# V8.5 queue and ownership contract

Status: implemented and verified on the development branch; not released.

This contract states the rules every capture engine must keep, where each rule is
enforced, and what checks it. The ownership table, the bounds and the failure behaviour
are in [V85_OVERLOAD_AND_RESOURCE_POLICY.md](V85_OVERLOAD_AND_RESOURCE_POLICY.md). They
are not repeated here.

The contract is the V8.4 contract. V8.5 adds the writer wake policies (`batch`,
`adaptive`). They change only when the writer wakes. They change no rule below, and each
rule is tested under all three policies.

## Rules

| # | Rule | Python engine (`pi/capture.py`) | Native engine (`native/capture_engine.cpp`) |
|---|---|---|---|
| Q1 | **Single ownership.** An admitted record is in exactly one place: queued, being written, written, failed or discarded. No record is shared between the SDK handoff and the capture. | `_offer` appends the record once. `_consume` pops it before writing. `_discard_locked` pops it before counting it. | The writer swaps a whole batch out under the lock. `discard_locked` counts from the first unwritten index. |
| Q2 | **Bounded occupancy.** Pending records never exceed `max_pending_records`, and pending bytes never exceed `max_pending_bytes`. The check runs before the record is admitted. | `elif self._pending >= self.config.max_pending_records` | line 417, same comparison |
| Q3 | **Accounting.** `offered = admitted + rejected` and `admitted = written + failed + discarded + pending`, at every coherent status. | Counters change only under the condition lock. | Counters change only under `mutex_`. |
| Q4 | **Admission closes once.** After stop, cancel or the first failure, no record is admitted. Offers after closing are not counted. | `if generation != self.generation or self._closed: return False` | same check before counting |
| Q5 | **Pressure fails the capture, not acquisition.** A full queue rejects the record and ends the capture (`queue_limit`, `byte_limit`). The producer never blocks. | `_fail_locked(code)` | same codes |
| Q6 | **Terminal consistency.** A finished capture has nothing pending. Its state is exactly one of `complete`, `cancelled`, `failed` or `incomplete`. `complete` requires a written footer whose counts equal the final counts, with no rejection, failure, discard or cancel. | Footer `complete=not (primary or cancelled or rejected or discarded or failed)`; `status()` checks complete first. | line 622 fixes the footer content (`decided_`) |
| Q7 | **A late cancel changes nothing.** Once the footer content is decided, cancel no longer counts. A completed capture cannot be relabelled cancelled. | `self._cancelled or (cancel and not self._decided)` | line 227, same expression |
| Q8 | **Stability.** Nothing observable changes after the writer has terminated. | `_request_stop` is ignored once `_terminated` is set. | same |
| Q9 | **Progress.** Every capture reaches a final state: through drain and footer, a failure, or cancel. A deadline that expires while a filesystem call is blocked reports `drain_timeout` or `cleanup_timeout`. It keeps writer ownership and does not abandon the record. | `wait` | `pb_engine_join` |
| Q10 | **Lock order.** The transport thread takes the handoff lock, then the capture lock. The capture never takes the handoff lock. | `pi/sdk.py` `publish` | the engine has one lock |

## Verification

| Check | Rules | What it shows | Evidence |
|---|---|---|---|
| Queue model, `tools/capture_queue_model.py` (`tests/test_capture_queue_model.py`) | Q1–Q4, Q6–Q9 | Every interleaving of offer, take, write, write failure, discard, footer, stop and cancel, up to 10 offers and a bound of 4: 1,113 states and 3,457 transitions, no violation. Five planted model defects are each found with a counterexample trace (below). | `m14-tsan/queue-model.json` |
| Engine contract tests, both engines, three wake policies | Q1–Q9 | The rules on the real engines, including `test_cancel_accounts_for_every_record` and `test_stalled_writer_hits_queue_limit_without_blocking_acquisition` | full suite |
| Cross-engine differential (`DifferentialTests`) | Q3, Q6 | Both engines produce the same counts and final states for the same inputs | full suite; hosted `differential` shards |
| C++ fault program (`tests/native/capture_engine_check.cpp`) | Q1, Q3, Q5, Q6, Q9 | Write, flush, sync, close, allocation and thread-join faults, cancel during a batch, and a late cancel after a timed-out stop | fault program; 66 planted engine controls |
| ThreadSanitizer: fault program and the native contract tests | Q1, Q3, Q10 | No data race in the fault program or in 166 native contract tests. TSan must report two planted races, in which the status reader and the wake statistics reader each lose their lock; both are reported. | `m14-tsan/` |
| `test_the_transcribed_rules_are_still_the_engine_rules` | — | Fails if a guard the model was transcribed from changes, so the model cannot silently drift from the code | full suite |

### Planted model defects

| Defect | Rule broken | Shortest counterexample |
|---|---|---|
| Discard counts a record but leaves it queued | Q1 ownership | admit, reject (invalid), discard |
| Admission compares with `>` instead of `>=` | Q2 occupancy | admit one record more than the bound |
| An offer is admitted after admission closed | Q4 admission | reject (invalid, which closes admission), then admit |
| A cancel still counts after the footer was decided | Q7 | reject (invalid), decide footer, cancel |
| A write failure ends without discarding the queue | Q6 terminal | admit, admit, take, write fails |

The fourth defect is only visible because the model also requires the cancel flag to
agree with the decided footer. Q7 has two guards in the code: the cancel guard, and
`status()` checking complete first. Removing only the second changes nothing reachable,
so it is not used as a control.

## Limits

- The model checks the stated model, not the product. These are outside it:
  - timing and byte limits;
  - file contents;
  - the shutdown and cleanup codes, so the `incomplete` state;
  - the native batch swap.

  The engine tests, the fault program and the differential cover them.
- The model is transcribed from the Python engine. The native engine is held to the same
  rules by the differential and by line-for-line equivalent guards, not by a separate model.
- Power loss is not covered (see [V85_OVERLOAD_AND_RESOURCE_POLICY.md](V85_OVERLOAD_AND_RESOURCE_POLICY.md#not-covered)).
