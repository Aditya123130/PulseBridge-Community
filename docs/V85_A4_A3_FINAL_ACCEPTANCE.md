# V8.5 stage A4: A3 final acceptance record

Status: **A3 accepted for correctness and implementation (A4 entry check).** No mandatory A3 correctness gate is
unresolved. A3 performance is accepted as exploratory only, with A3-P1 tracked separately
([investigation](V85_A4_A3P1_INVESTIGATION.md)). This record is separate from performance qualification.

Source checked: A3 code `5de54c5e5a1fc432e7cb10b79115d1800c5c0d14` (tree `5efe1cd753f12f9a1f83f487d3b870e405fff2c7`), A3
documents `7d1964f` (documentation only: `git diff --stat 5de54c5 7d1964f` lists `docs/` files only). Hosted: four
successful runs on `5de54c5`; on `7d1964f`, Community verification 51009226496 and V8.5 development checks 51009226516,
both successful. The one open pull request, #19 (head `046a80b`, V8.4 qualification evidence, "do not merge"), neither
contains `7d1964f` nor is an ancestor of it (merge base `ac1118e`); it is untouched. Record: `a4/baseline.txt`.

## Starting checkpoint

| Check | Result |
|---|---|
| Branch head = origin = `7d1964f`, clean worktree | Yes |
| `git fsck` of the objects in use, integrity script | Pass (no new Git error) |
| ext4 error counts (sda 0, sdb 0, sdd 1 pre-existing O7) | Unchanged |
| Physical C: free | 105.8 GiB (normal band) |

## Targeted independent review of the A3 change (`0101ee1..5de54c5`)

The A3 diff of `native/capture_engine.cpp` and `native/json.h` was read in full, without relying on the A3 records:

| Area | Finding |
|---|---|
| `Bounded` append wrapper | Appends never grow the buffer; overflow sets a sticky flag and the record is refused (`PB_RECORD_TOO_LARGE` path). No partial record can be admitted |
| Reservation in `start` | `room = min(max_pending_bytes, Q × M) + M`, reserved for the incoming and the outgoing buffer. With the validated bounds (Q ≤ 65,536, M ≤ 65,536, B ≤ 2^28) the product cannot overflow 64 bits, and each buffer is at most 256 MiB + 64 KiB (512 MiB in all, the documented maximum) |
| Ownership | One mutex; the writer owns `outgoing_` between swaps, producers own `incoming_` under the mutex. A buffer is never shared without the mutex |
| Wakeup protocol | `waiting_` is set under the mutex before the wait and read under it by producers; the wait re-checks the queue. No lost wakeup |
| `noexcept` encoding | Encoding functions take `Bounded&` and cannot throw; no exception crosses the C ABI |
| Writer naming (A2-T12) | Named in `start` before it runs |

**Result: no defect found.**

## §3 items

| Item | Disposition | Evidence |
|---|---|---|
| Bounded buffer leases or equivalent | **Equivalent:** double buffer swapped under one mutex. No lease objects, generations or pool exist, by design | A3 writer synchronisation review; review above |
| Explicit ownership | Pass | Review above |
| Pool exhaustion | Equivalent: queue full and record too large are explicit (`queue_limit`, refusal counted), never a silent drop | A3 resource exhaustion results; A4 matrix saturation case |
| Generation wraparound | Equivalent: no buffer generations. The 64-bit counters stop at their limit with `PB_COUNTER_LIMIT` (planted, tested) | `counter_limit` engine check |
| No stale leases, duplicate ownership, lost wakeups | Pass: no leases; single owner per buffer; wakeup protocol above; TSan clean | A3 sanitizer results; A4 sanitizers |
| Bounded memory | Pass: 2 × (min(B, Q × M) + M) reserved at start, no growth | A3 memory bound analysis |
| ASan, UBSan, TSan with controls | Pass in A3; repeated on the A4 source | [Sanitizers](V85_A4_TEST_AND_SANITIZER_EVIDENCE_MANIFEST.md) |
| Native rolling analytics precision and reset equivalence | Pass: inherited differential tests (native against Python analytics) and reset tests in the full suite | Full suite, A3 and A4 |
| Allocation and copy measurements | Pass: 0 steady-state allocations on acquisition and writer threads (14 scenarios); one copy per record into the queue buffer | A3 allocation baseline |
| Topology comparisons | Recorded in A3 (in-process engine, runtime, Python engine) | A3 performance results |
| Lifecycle and capture compatibility | Pass: capture bytes unchanged; lifecycle tests unchanged and passing | A3 ABI compatibility |

## A3-N1 (accepted by the owner: deterministic refusal at start)

| Requirement | Verified |
|---|---|
| Checked size arithmetic | Yes: the bounds above make `Q × M` and the reservations overflow-free; `acceptable()` refuses anything outside them |
| Documented maximum configuration | Yes: 512 MiB of reserved queue buffers (Q = 65,536, M = 65,536, B = 2^28), in the A3 allocation architecture and memory bound analysis |
| Clear diagnostics | Yes: `ENOMEM` from `pb_engine_start`; the runtime reports `capture_start_failed` with `THREAD_FAILED`/`os_error` ENOMEM |
| Safe cleanup after partial initialisation | Yes: engine check "start fails with ENOMEM and no live allocation"; runtime check removes the created file |
| No leaks, correct terminal state | Yes: ASan on those checks; state `failed`, no writer thread |
| No silently reduced capacity | Yes: the configuration is either reserved in full or refused |
| Smaller configurations still available | Yes: `largest_configuration_stays_virtual` and every default-size test |
| No unsafe lazy allocation | Yes: none introduced |

## Decision

A3's correctness gate is closed. A4 may proceed under the owner's A4 authorisation. Carried into A4: A2-F1 (open
nonconformance), A3-P1 (non-blocking while within budgets), V85-D22 (median latency of batching).
