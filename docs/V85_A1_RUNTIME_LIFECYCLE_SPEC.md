# V8.5 stage A1: runtime lifecycle

Implements the approved lifecycle of the [ADR](V85_A0_NATIVE_RUNTIME_ADR.md#lifecycle). The code is
`native/runtime/runtime.cpp`.

## States

| State | Meaning |
|---|---|
| `created` | Configuration validated, memory reserved. No thread, link or file |
| `running` | The link is ready, the capture (if any) records, requests are sent |
| `stopping` | Nothing more is admitted. The capture drains or discards |
| `finalizing` | The capture's queue is empty. Its outcome is being decided, once |
| `terminal` | Nothing changes any more. Results stay readable |

A runtime only moves forward. It runs one session; a new session needs a new runtime.

## Transitions

| From | Event | To | Effect |
|---|---|---|---|
| — | `create` | `created` | An invalid config creates nothing |
| `created` | `start` succeeds | `running` | |
| `created` | `start` fails | `terminal`, `failed` | Everything opened is closed, a new capture file is removed, the first error is kept |
| `created` | stop or cancel, not started | `terminal`, `cancelled` | |
| `created` | stop or cancel during `start` | `terminal`, `cancelled` | `start` returns `ECANCELED`; cleanup as for a failure |
| `running` | stop | `stopping` | Capture records drain. Queued samples stay readable |
| `running` | cancel | `stopping` | Queued records and samples are discarded and counted |
| `running` | limit, end of schedule, lost link | `stopping` | As stop. A lost link ends `failed` |
| `stopping` | cancel | `stopping` | As cancel, for what is still queued |
| `stopping` | stop | `stopping` | None |
| `stopping` | the capture's queue is empty | `finalizing` | |
| `finalizing` | stop or cancel | `finalizing` | None: rules D09 to D11 |
| `finalizing` | the capture's writer has ended | `terminal` | The outcome is set |
| `terminal` | anything except `destroy` | `terminal` | None |

## Calls by state

| Call | `created` | `start` in progress | `running` | `stopping`, `finalizing` | `terminal` |
|---|---|---|---|---|---|
| `start` | Starts | `EPERM` | `EPERM` | `EPERM` | `EPERM` |
| `request_stop` | 0, ends | 0, ends the start | 0 | 0 | 0, no effect |
| `wait` | `EPERM` | Waits | Waits | Waits | 0 |
| `read` | `EPERM` | Waits | Waits | Remaining samples, then `ENODATA` | Same |
| `read_batch` | As `read` | | | | |
| `capture_start` (A6) | `EPERM` | `EPERM` | Starts, or `EBUSY` | `EPERM` | `EPERM` |
| `capture_stop`, `capture_wait` (A6) | `EPERM` | `EPERM` | 0 / waits; `EPERM` without a capture | Same | Same |
| `status`, `metrics`, `events`, `observe`, `capture_status` | 0 | 0 | 0 | 0 | 0 |
| `destroy` | 0 | `EBUSY` | `EBUSY` | `EBUSY` | 0 |

`destroy` is also `EBUSY` until every call of `start` and `capture_start` has returned.

An error changes no state, except `EIO` and `ECANCELED` from `start`, which leave the runtime
terminal. A `wait` or `read` timeout only reports the timeout.

## Outcome

Decided once, on the acquisition thread, in this order:

1. `failed`, if the first cause is a session error.
2. `cancelled`, if the session never ran because of a stop.
3. With a capture that did not complete: `cancelled` after a cancel, otherwise `incomplete`.
4. Without a capture: `cancelled` after a cancel.
5. Otherwise `complete`. A cancel that arrives after the footer changes nothing.

A capture that fails while the session runs does not stop acquisition, as in the Python SDK. The
session then ends `incomplete`.

The first cause is kept in `reason`. Later causes never replace it.

## Rules

| # | Rule |
|---|---|
| L1 | States only move forward |
| L2 | `terminal` has exactly one outcome, and nothing changes after it |
| L3 | `start` always returns, and only once with success |
| L4 | The first cause is kept |
| L5 | No sample is accepted after a stop or cancel returned |
| L6 | samples = queued + delivered + dropped + discarded, in every snapshot |
| L7 | A stop never discards; a cancel counts what it discards |
| L8 | After a failed or cancelled start, no thread, descriptor or file is left |
| L9 | The capture outcome is decided once, and a late cancel does not change it |
| L10 | A capture starts only in `running`; if a stop wins, its file and thread are gone (A6) |
| L11 | At most one writer runs at a time (A6) |
| L12 | A stop ends every blocked read, also while the capture cannot finish (A6) |

`tools/runtime_lifecycle_model.py` explores every interleaving of a small instance (host calls,
acquisition steps, capture writer): 371 states without a capture, 5,450 with one, and 86,381
with captures started and stopped during the session (A6), no violation.
It must also find each of 16 planted rule changes. A test compares the rules in the model with the
text of `runtime.cpp`, so the two cannot drift apart unnoticed. The model covers small instances only
and is not a proof of the C++ code.

## Timing

- `request_stop` never waits for the link or the disk. It may wait briefly for the runtime's mutex.
- A stop wakes a waiting transport or pacing wait through an `eventfd`, without polling.
- While draining, the acquisition thread looks at the capture's queue every millisecond, so a cancel
  still counts until the queue is empty.
- A capture on a disk that hangs holds the runtime in `finalizing`. `wait` reports that by timing out.
