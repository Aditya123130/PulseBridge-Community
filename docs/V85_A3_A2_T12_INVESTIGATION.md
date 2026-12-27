# V8.5 stage A3: A2-T12, capture writer not found by name

## The finding

Hosted run 50865603673 (commit `8a3d456`, Python 3.10 under coverage):
`test_client_keeps_a_blocked_native_writer_until_it_ends` (stage A1, unchanged) found no thread named `pb-capture`
once. The capture library was byte-identical to stage A1. Not reproduced in 48 local runs under load; the assertion
was given the start error so a repeat could be diagnosed. Cause not established at the end of A2.

## What was inspected

| Area | Result |
|---|---|
| Writer initialization | `pb_engine_start` creates the writer with `std::thread`, after the queue buffers and the file are ready. |
| Start synchronization and readiness | Start returns as soon as the thread is created. It does not wait for the thread to run, by design: a writer blocked on a slow file must not block start. |
| **Discovery** | The test finds the writer by its name in `/proc/self/task/*/comm`. **The name was set by the writer itself, as the first statement of `run()`**. Between the return of start and the first time the new thread is scheduled, the thread exists with the name of its creator. |
| Scheduling | Under coverage tracing (Python 3.10, `sys.settrace` on every line) the creating thread holds the GIL and runs on while the new native thread waits for a CPU. On a hosted runner with 2–4 vCPUs and parallel test shards a delay of milliseconds to the first instruction of a new thread is normal. The test's start thread creates the engine, finds the client closing and returns with an error; the test joins it and reads the thread names at once, so it can look within microseconds of `pthread_create`, inside the window this opens. |
| Timeouts | The test waits on events with timeouts of 2–8 s; none of them is the window. No timeout was changed. |
| Shutdown races | The writer is joined in every path; `writer_task_gone()` at the end passed in the failed run. |
| Cross-test interference | Other tests' writers are joined before they end (checked by `writer_task_gone`), so a stale writer could only have made the test pass, not fail. |

## Root cause

**A race in naming, now shown deterministically.** The writer had its name only once it ran; the test looked for it
by name as soon as start returned. A late first schedule of the new thread, which coverage and a busy runner make
likely, leaves a window in which the writer exists but is not yet called `pb-capture`.

The check `writer_named_before_it_runs` (C++, `tests/native/capture_engine_check.cpp`) holds the new writer back for
200 ms before its first instruction, through the existing `pthread_create` wrapper, and then looks for the name.
With the A2 code it fails every time; with the correction it passes. This is a reproduction of the mechanism under
control, not of the hosted event itself.

## Correction (A3)

`pb_engine_start` names the thread through its handle (`pthread_setname_np(writer_.native_handle(), "pb-capture")`)
before it returns. The writer still names itself as well. No timeout was changed, no wait was added, and behaviour
other than the name's timing is unchanged.

## Controls

| Control | Expected | Result |
|---|---|---|
| `writer_named_before_it_runs`, unchanged copy | Passes | See [negative controls](V85_A3_NEGATIVE_CONTROLS.md) |
| Planted defect `writer named only when it runs`: the naming in start removed | The check fails | See [negative controls](V85_A3_NEGATIVE_CONTROLS.md) |

## Status

**Closed: root cause shown by a deterministic reproduction, corrected and controlled.**
