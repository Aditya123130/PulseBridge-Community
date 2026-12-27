# V8.5 A0: native runtime architecture decision record

Status: **approved by the owner on 2026-12-21** ([record](V85_A0_OWNER_APPROVAL_RECORD.md)). The text
below is the approved design. What stage A1 built, and where it extends the sketch of the ABI, is in
the [A1 architecture](V85_A1_RUNTIME_ARCHITECTURE.md) and the [ABI specification](V85_A1_C_ABI_SPECIFICATION.md). The native data plane has its own record in
[V85_ARCHITECTURE.md](V85_ARCHITECTURE.md), and capture has one in
[V85_CAPTURE_ARCHITECTURE_DECISION.md](V85_CAPTURE_ARCHITECTURE_DECISION.md).

## Context

V8.5 has two native libraries that Python drives:

| Library | ABI | Owns | Cannot do |
|---|---|---|---|
| `libpulsebridge_dataplane.so` | `pb_dp_*`, version 1 | Frame reassembly, CRC, identity rules, analysis windows | Open a port, send a request, negotiate, keep time |
| `libpulsebridge_capture.so` | `pb_engine_*`, version 2 | Bounded queue, writer thread, capture file | Create the file or its header body |

Everything between them is Python: port selection, handshake, request loop, timeouts, recovery,
session state and lifecycle. So every event crosses the interpreter, and no native program exists.
Stage A1 needs a runtime that works without Python.

## Decisions

| # | Decision | Why | Rejected |
|---|---|---|---|
| N1 | Add a third library, `libpulsebridge_runtime.so`, with its own C ABI (`pb_rt_*`, version 1), and an executable linked to the same objects. It compiles the existing `dataplane.cpp` and `capture_engine.cpp`. | The two existing ABIs, their qualification evidence and V8.4 compatibility stay as they are. One implementation of parsing and capture serves both hosts. | Extending ABI 2: forces a version change on every capture host. Calling the two libraries through `dlopen`: adds failure modes for no gain. |
| N2 | C++20 inside, C at the boundary. Every exported function is `noexcept` and turns any exception into a status code. | An exception must not cross the C ABI (A1 criterion). | A C++ ABI: depends on compiler and library versions. |
| N3 | The runtime is chosen before start, explicitly. There is no switch while a session runs, and no silent fallback when `native` was requested. | Existing rule, unchanged (ADR-4, D5). | — |
| N4 | One acquisition thread owns the port, the reassembly buffer and the analysis windows (fused topology). The capture writer and the application each have their own thread behind a bounded queue. | See [Topology](#topology). | Separate ingress and processing threads; lock-free rings. |
| N5 | Queues between threads are bounded and use a mutex, as today. | Verified rules Q1–Q10 in the [queue contract](V85_QUEUE_AND_OWNERSHIP_CONTRACT.md) carry over. | SPSC ring, unless A3 measures the mutex as a real cost. |
| N6 | Linux only: termios, `poll` and an `eventfd` for cancel. | `eventfd` wakes a blocked `poll` at once, so cancel latency does not depend on a polling interval. The Python loop polls every 50 ms. | A portable serial library: a new dependency for one platform. |
| N7 | The Python worker stays as the reference engine and the fallback. | Oracle for the differential tests. | Replacing it. Full native transport migration needs separate approval. |

## Lifecycle

| From | Event | To | Effect |
|---|---|---|---|
| — | `create` | `created` | Limits validated, memory reserved. No thread, no port. |
| `created` | `start` succeeds | `running` | Port open, handshake done, threads started. |
| `created` | `start` fails | `terminal` (`failed`) | Everything opened is closed. The first error is kept. |
| `created` | `stop` or `cancel` | `terminal` (`cancelled`) | Nothing to drain. |
| `running` | `stop` | `stopping` | Admission closes. Queued records are drained. |
| `running` | `cancel` | `stopping` | Admission closes. Queued records are discarded and counted. |
| `running` | Fatal error or limit | `stopping` | The first error is kept. The cause cannot be overwritten. |
| `stopping` | `cancel` | `stopping` | Counts only while the footer is undecided (Q7). |
| `stopping` | Queues empty | `finalizing` | The outcome is decided here, once. |
| `finalizing` | `stop` or `cancel` | `finalizing` | Ignored (D09–D11 rule). |
| `finalizing` | Footer, flush, sync and close end | `terminal` | One of `complete`, `cancelled`, `failed`, `incomplete`. |
| `terminal` | Any | `terminal` | Nothing changes (Q8). |

`destroy` returns `EBUSY` unless the runtime is `created` or `terminal` with its threads joined.
A `wait` timeout reports the timeout. It does not free or abandon a running thread.

## Proposed C ABI

```c
typedef struct pb_runtime pb_runtime;                    /* opaque */
uint32_t pb_rt_abi_version(void);
uint64_t pb_rt_capabilities(void);                       /* bits: serial, capture, replay, ... */
int  pb_rt_create(const pb_rt_config *, size_t size, pb_runtime **out);
int  pb_rt_start(pb_runtime *);
int  pb_rt_request_stop(pb_runtime *, int cancel);       /* never blocks */
int  pb_rt_wait(pb_runtime *, int64_t timeout_ns);
int  pb_rt_status(pb_runtime *, pb_rt_status *out, size_t size);
int  pb_rt_read(pb_runtime *, pb_rt_sample *out, size_t size, uint32_t capacity,
                int64_t timeout_ns, uint32_t *count);    /* bulk copy */
int  pb_rt_destroy(pb_runtime *);
```

- **Return values:** 0, or a positive `errno` value for a misuse or a system failure. The reason a
  session ended is a code in `pb_rt_status`, not a return value.
- **Sizes:** every struct is passed with its size, and a wrong size returns `EINVAL`.
- **Compatibility:** new functions may be added within a version. Changing a struct, a code or a
  meaning needs a new version and the owner's approval.

### Error taxonomy

| Class | Examples | Session continues? |
|---|---|---|
| Rejected input | CRC, format, stale reply, duplicate | Yes. Counted. |
| Link timeout | No valid reply before the deadline | Yes, through the existing recovery rule. Counted. |
| Capture ended | `queue_limit`, `byte_limit`, `write_failed`, `sync_failed` | Acquisition continues. The capture is terminal. |
| Session fatal | Port lost beyond the retry limit, handshake refused, allocation failure at start | No. |
| Host misuse | Wrong state, wrong size, null pointer | No state change. |

The capture codes keep their existing public names.

## Ownership

| Object | Owner | Released by |
|---|---|---|
| `pb_runtime` | The host | `pb_rt_destroy` |
| Serial descriptor | The acquisition thread, through an RAII handle, from a successful open | Its handle, before `terminal` |
| Reassembly buffer, windows, identity state | The acquisition thread only | `destroy` |
| Capture descriptor | The runtime until `pb_engine_start` returns 0, then the capture engine | The engine |
| Sample in the application queue | The queue, until `pb_rt_read` copies it out | The copy belongs to the host |
| Pointers passed by the host | The host. Borrowed for the call | — |

The runtime never calls back into its host and never keeps a host pointer. It does not survive
`fork`.

## Control channel

`request_stop` sets the request under the state lock and writes to the `eventfd`. Only the first
stop and the first cancel have an effect, so the channel holds at most two pending requests and
cannot grow. Status is copied under the same lock. No control call waits for the port or the disk.

## Transport contract

The native transport must match `SerialWorker` for Protocol 3 binary sessions:

- raw mode, 8N1, exclusive open, DTR and RTS low before the port opens;
- negotiation, baud change, idle re-handshake and recovery with the same constants
  (`IDLE_SECONDS`, `RECOVERY_SECONDS`, `MAX_READ`);
- at most 4,096 bytes per read, any split of a frame accepted;
- partial writes completed within the deadline, or reported;
- end of file and disconnect reported as distinct errors.

ASCII, legacy protocols 1 and 2, and custom `Transport` objects stay on the Python engine. They are
reported as `unsupported`, not run differently.

## Topology

Protocol 3 allows one outstanding request. The next request leaves only after the previous reply is
processed, so ingress and processing cannot overlap, and a second thread adds a handoff.

A feasibility prototype checked this on a pseudo-terminal, with the device in its own process.
Medians of 8 interleaved blocks of 5,000 events (de2de73, 2026-12-21, WSL2):

| Loop | Events/s | CPU per event | Host path p50 / p99 | Exchange p50 / p99 |
|---|---|---|---|---|
| Python transport, Python data plane | 1,867 | 499 µs | 133 / 234 µs | 510 / 723 µs |
| Python transport, native data plane | 1,894 | 490 µs | 127 / 223 µs | 501 / 697 µs |
| Native, fused | 3,402 | 119 µs | 39 / 81 µs | 281 / 414 µs |
| Native, staged (ingress thread and queue) | 2,792 | 173 µs | 100 / 163 µs | 345 / 490 µs |

- **Native ingress is worth building.** With the Python transport, the native data plane alone
  changes little here. The native loop has 1.8 times the throughput and a quarter of the CPU.
- **Fused is better than staged** on every measure, so N4 uses it. This would need another look only
  for a protocol with several outstanding requests, which would be a protocol change.
- **Limits.** This is a software fixture, not hardware. The native prototype has no telemetry, state,
  recovery or capture, so a real runtime will be slower than these figures. A USB link adds delays
  that a pseudo-terminal does not have. The prototype is evidence, not product code.

## Resource budgets

Approved limits. They bound the design. First measurements are in the
[A1 baseline](V85_A1_RESOURCE_AND_PERFORMANCE_BASELINE.md).

| Resource | Limit | Basis |
|---|---|---|
| Threads | 2 without capture (acquisition, plus the host's own reader), 3 with capture | N4 |
| Allocation after start | None on the acquisition thread | The data plane and capture engine already do this |
| Application queue | 1 to 65,536 samples, default 256 | `sample_capacity` today |
| Capture queue | Existing limits: 1,024 records and 8 MiB by default | [Resource policy](V85_OVERLOAD_AND_RESOURCE_POLICY.md) |
| Reassembly and read buffer | 8 KiB in total | Data plane bound plus one 4,096-byte read |
| Resident memory over an idle native process, default limits | At most 16 MiB | 8 MiB of capture queue plus margin; to be measured in A3 |
| Cancel to `stopping` | Reported, not guaranteed | A general-purpose OS gives no bound |
| Capture throughput loss | At most 15 % (mandatory), 10 % preferred, 5 % stretch | Plan, unchanged |
| Capture CPU overhead | At most 30 % | Plan, unchanged |
| Studio overhead (A7) | At most 5 % CPU per event and 5 % p99 at matched load | Proposed by the plan, needs approval |
| RSS growth (E1) | One-sided 95 % upper slope below 1 MiB/h after 20 % warm-up | Plan, unchanged |

## Workloads

A1 to A8 use the seven workloads of `tools/workload_study.py`
([research report](V85_RESEARCH_REPORT.md)), the closed-loop host-path benchmark, and the paced
host-path comparison at 3,000 events/s. Comparisons between versions use the paced one, because the
closed-loop one gives each version a different load (V85-D18). The burst workload on the Python
engine cannot generate its registered arrivals (V85-D13), so a native producer is needed for it.

## What the approval covers

1. N1 to N7, the lifecycle table and the ownership table.
2. The new ABI `pb_rt_*` version 1. The existing ABIs do not change.
3. The resource budgets and workloads above.

It does not cover making the native runtime the default, replacing the Python transport, or any
release step.
