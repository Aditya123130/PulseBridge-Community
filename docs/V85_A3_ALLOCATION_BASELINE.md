# V8.5 stage A3: allocation baseline (A1-04)

## Method

`tests/native/allocation_check.cpp` links the runtime with the allocator of the native checks
(`tests/native/check_support.h`, `operator new` and `delete` wrapped at link time). Each allocation is counted by
**thread kind** and **session phase**:

| Thread kind | How it is recognised |
|---|---|
| host | The thread that runs the check (role set by the check) |
| acquisition | Thread named `pb-acquire` (named by the runtime) |
| capture writer | Thread named `pb-capture` (named by the capture engine) |
| device | Thread named `pb-pty-device`, the software device of the tests |
| other | Any other thread, for example a sanitizer's |

| Phase | From | To |
|---|---|---|
| create | before `pb_rt_create` | its return |
| start | before `pb_rt_start` | its return, including session start and the capture's start |
| steady | return of start | the last sample read, or the terminal state |
| stop | `pb_rt_request_stop` | return of `pb_rt_wait` |
| destroy | `pb_rt_destroy` | its return |

In the steady phase each allocation of the acquisition or writer thread records its call stack (`backtrace`,
symbolised afterwards with `addr2line`). The check also reads the in-use bytes of `mallinfo2` around the steady phase,
`VmHWM` and `VmRSS`.

**C allocation functions:** the runtime, the capture engine, the JSON encoder and the data plane contain no call of
`malloc`, `calloc`, `realloc` or `strdup` (source search); their containers and strings go through `operator new`.
The `mallinfo2` in-use difference covers C allocation of the whole process, but it includes the host and the device
threads: it was between −2,288 and +512 bytes over the steady phase, and it is not attributed to a thread. The runtime
threads' own counts are 0 in the same window, so these small differences are not runtime growth; their owner (the
device, the C library) was not identified further.

**What is not counted per thread:** allocations inside the C library itself (for example `stdio` buffers, thread stacks made by
`pthread_create` with `mmap`), and the kernel. The finding is therefore about application-controlled allocation on
the named threads, not about the whole process.

**Positive control** (every run): a thread named `pb-acquire` makes 3 allocations (`unique_ptr`, a 100-character
string, a vector) and a thread named `pb-capture` makes 1. The check requires exactly 3 and 1, and 4 recorded call
sites, or it fails. Instrumented runs are never used as performance figures.

## Scenarios

Synthetic device at 100 µs per event; software pseudo-terminal device for `serial_*`. Each scenario also checks that
live memory and the descriptor count are unchanged when it ends.

| Scenario | What it covers |
|---|---|
| `synthetic_no_capture` | Acquisition alone, 5,000 events |
| `synthetic_{immediate,batch,adaptive}_6000`, `synthetic_immediate_1500` | Capture under each wake policy |
| `synthetic_immediate_cancel` | Cancel while capturing |
| `synthetic_immediate_file_limit` | The capture stops at its file limit (error path) |
| `serial_no_capture`, `serial_immediate`, `serial_batch` | Native serial transport, Protocol 3 |
| `serial_immediate_faults` | Fragmented, noisy, damaged and repeated responses |
| `serial_immediate_rehandshake` | A request every 2.4 s, longer than the device's idle limit: the session expires and is renewed by a new handshake on the same link |
| `a1_window_1500`, `a1_window_6000` | The window of the stage A1 test: event limit, host reads nothing until terminal |

## Before A3 (A2 source, `9e5db91`)

Raw: `a3/alloc-before/` (report, 96 call stacks, binary). Count and bytes per phase:

| Scenario | Acquisition, start | **Acquisition, steady** | Writer, steady | Host, create |
|---|---|---|---|---|
| synthetic_no_capture | 0 | **0** | 0 | 5 (509 kB) |
| synthetic_immediate_1500 | 23 (204 kB) | **7 (4.9 kB)** | 0 | 7 |
| synthetic_immediate_6000 | 26 (205 kB) | **5 (7.8 kB)** | 0 | 7 |
| synthetic_batch_6000 | 23 (204 kB) | **13 (50.6 kB)** | 0 | 7 |
| synthetic_adaptive_6000 | 23 (204 kB) | **11 (24.4 kB)** | 0 | 7 |
| synthetic_immediate_cancel | 26 | **5 (7.8 kB)** | 0 | 7 |
| synthetic_immediate_file_limit | 23 | **6 (3.2 kB)** | 0 | 7 |
| serial_no_capture | 0 | **0** | 0 | 5 |
| serial_immediate | 21 (203 kB) | **7 (2.8 kB)** | 0 | 7 |
| serial_batch | 21 | **13 (25.7 kB)** | 0 | 7 |
| serial_immediate_faults | 21 | **7 (2.8 kB)** | 0 | 7 |
| serial_immediate_rehandshake | 21 | **7 (2.8 kB)** | 0 | 7 |
| a1_window_1500 | 23 | **7 (4.9 kB)** | 0 | 7 |
| a1_window_6000 | 23 | **8 (8.1 kB)** | 0 | 7 |

Stop and destroy phases: 0 on every runtime thread. The device thread allocates in its own start (not runtime code).

### Where they come from

All 96 recorded call stacks end in the capture engine's encoder appending to its queue buffer
(`incoming_.bytes`, a `std::string`): `encode_prefix`, `encode_sample`, `encode_suffix` and `append_string` in
`native/capture_engine.cpp` and `native/json.h`, called from `pb_engine_offer` on the acquisition thread. No
allocation came from the transport, the protocol decoder, the analytics, the sample ring, error reporting or thread
start after the session began. Without a capture the steady phase has none.

### Why A1 saw 14–32

A growing `std::string` doubles its capacity, so the number of allocations follows the deepest backlog the queue
reached, about one per doubling, up to 19 per buffer between an empty buffer and the 8 MiB default limit. The writer
swaps the two buffers, so both grow. The count therefore depends on how far the writer falls behind, which depends on
load and scheduling: `batch` lets the backlog grow by design (13 here). A1 counted in the same window on a more loaded
machine and in hosted runs, which gives deeper backlogs: 14–32 is consistent with this mechanism (two buffers, at most
about 19 doublings each), and the window of the A1 test, measured here, shows 7 and 8 at low load. The exact A1 counts
were not reproduced; the mechanism that produces them was.

## After A3

Raw: `a3/alloc-after/`. **0 allocations in the steady phase on the acquisition and writer threads, in every
scenario**, and 0 recorded call stacks. The start phase makes 20 allocations instead of 21–26: the queue buffers are
reserved there, once (17.1 MB of address space at the defaults; see
[memory bounds](V85_A3_MEMORY_BOUND_ANALYSIS.md)). Peak resident memory of the check process is unchanged within
0.1 MB (3.3–4.3 MB before and after), because reserved pages are not touched until records reach them.

**Claim, exactly:** after `pb_rt_start` returns and until stop, the runtime's acquisition and capture writer threads
make no `operator new` allocation, for the scenarios above. This is not a claim that the process allocates nothing:
the host, the C library and the kernel are outside it, and the host API (`pb_rt_create`, start) allocates.
