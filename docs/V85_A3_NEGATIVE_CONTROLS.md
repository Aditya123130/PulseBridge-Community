# V8.5 stage A3: negative controls

A planted defect is one wrong change in a copy of the source. The tests must find it, and an unchanged copy must
pass. All sets were run on the A3 source; none was removed except one equivalent mutant, named below.

## Result

| Set | Planted defects | Detected | Unchanged copy |
|---|---|---|---|
| Capture engine (`tools/capture_engine_checks.py --only defects`) | 74 (A2: 71; one removed, four added) | 74 of 74 | Passes |
| Runtime, stage A1 set plus A3 (`tools/runtime_checks.py --only defects`) | 32 (31 + 1) | 32 of 32 | Passes |
| Serial transport, stage A2 set plus A3 (`--only serial-defects`) | 30 (29 + 1) | 30 of 30 | Passes |
| Allocation instrumentation positive control (every run) | 1 | Detected (host, acquisition, writer allocations seen) | — |
| Sanitizer controls: address, undefined, thread | 3 | See [sanitizers](V85_A3_SANITIZER_RESULTS.md) | — |

Evidence: `a3/controls-1` (runtime and serial sets), `a3/controls-3` (engine set), `a3/room-check` (five repeats of one
defect, below).

## A3 planted defects

| Defect | What it breaks | Found by |
|---|---|---|
| *queue buffers not reserved* | Start no longer reserves the queue buffers | `offers_never_allocate` (an allocation on the offering thread) |
| *bounded encoder grows the buffer* | The encoder appends past the reserved capacity | Abort under the failing allocator |
| *no room for the record being encoded* | Reservation without room for one maximum record | `queue_fills_to_its_byte_limit` (refused by length, not by the byte limit) |
| *writer named only when it runs* | Reverts the A2-T12 correction | `writer_named_before_it_runs` |
| `a3_capture_offer_allocates` (runtime) | One allocation in every capture offer | `allocation_check` and the runtime fault check |
| `refused_lock_keeps_descriptor` (serial) | A refused lock leaves the port open | `open_failures` (exact count of descriptors on the port) |

Removed: *allocation failure leaves half a record*. After A3 the encoder never allocates, so that change can no longer
alter behaviour; it is an equivalent mutant, not a control.

## What the controls found

| Finding | Action |
|---|---|
| The first full engine run (`controls-1`) stopped at a stale defect text, *record limit off by one* | Text updated; every defect text is now checked to occur exactly once (`a3_defect_texts.py`: 136 texts, 0 bad) |
| In `controls-2` *no room for the record being encoded* was **missed**, after being detected in `controls-1`. Its detection depended on thread timing: when the writer took one record before it blocked, the buffer never filled to its end | Both A3 queue tests now wait until the writer is held in its first write before the first offer. Five repeats: detected 5 of 5, unchanged copy passing each time. `controls-2` was stopped and is kept; `controls-3` is the full rerun |
