# V8.5 A4: upstream research, reuse decisions and licences

The V8.5 Revised Engineering Master Plan governs this work. This research supplements it and changes no requirement.

How to read a statement here:

- **[S]** seen in the pinned upstream source at the cited line.
- **[E]** measured by this project (see `V85_A4_MATCHED_BENCHMARK_EVIDENCE.md`).
- **[H]** a hypothesis, not proven.

No upstream project was built, run or benchmarked, so nothing here says that PulseBridge is faster or better than any of them.
No published upstream benchmark figure is relied on.

## Main finding

At a serial rate of a few thousand events per second the writer finishes a record long before the next one arrives. It is
therefore asleep at nearly every admission: `immediate` makes 0.99 to 1.00 notifications per record [E]. Disruptor, Folly,
libzmq and Zenoh all skip the notification when the consumer is awake [S]; PulseBridge has done the same since V8.4 through
`waiting_`. That technique cannot help when the consumer really is asleep. Only four things can:

1. put the consumer on the producer's CPU (approved as `immediate-colocated`);
2. notify once for several records (`batch`, `adaptive`; OpenTelemetry, FreeRTOS and Perfetto do this);
3. never notify and let the consumer poll (quill's default);
4. do the record's work on the producer and use the writer only for disk I/O (prototype, see the A2-F1 report).

## Significant findings in detail

### F1. Linux wake-up path

| Item | Record |
|---|---|
| Project, URL | Linux, https://github.com/torvalds/linux |
| Commit | `204d9a62039b78714199e4e77b03d07618af1f3e` |
| Paths, functions | `kernel/sched/core.c`: `call_function_single_prep_ipi`, `ttwu_queue_cond`, `ttwu_queue`; `kernel/sched/fair.c`: `wakeup_preempt_fair`, `__setparam_fair`; `kernel/futex/waitwake.c`: `futex_wake` |
| Purpose, flow | A futex wake selects a CPU for the sleeper, queues it there, and interrupts that CPU unless its idle loop polls [S] |
| Threads, ownership | Each run queue belongs to one CPU; a remote wake goes through that CPU's wake list [S] |
| Synchronization, ordering | Run-queue locks; the futex bucket lock is released before the wake [S] |
| Notification | An inter-processor interrupt is avoided only for a polling idle CPU or the same CPU [S] |
| Failure handling | Not applicable to this question |
| Resources | None beyond the threads |
| Platform | Linux only. WSL2 runs its own kernel (6.18.33.2), whose source was not compared |
| Performance evidence | Producer cost per cross-CPU wake here: 34 to 38 of the about 61 µs that `immediate` adds per event [E] |
| Limitations | A virtual machine pays more for an interrupt than bare metal does [H]; not separated on this host |
| Licence | GPL-2.0 with syscall note. Read only; nothing copied |
| Applicability | Explains A2-F1 and A4-R1 |
| Decision | Principle already ADAPTED (colocated). Custom 0.1 ms slice (`sched_attr.sched_runtime`): tried; shorter longest waits, slower ordinary offers; NOT ADOPTED |

### F2. LMAX Disruptor, `LiteBlockingWaitStrategy`

| Item | Record |
|---|---|
| Project, URL | Disruptor 4.0.0, https://github.com/LMAX-Exchange/disruptor |
| Commit | `95c705f60c1833b07f1fed6e08a08d7bee7f0971` |
| Path, functions | `src/main/java/com/lmax/disruptor/LiteBlockingWaitStrategy.java`: `waitFor`, `signalAllWhenBlocking` |
| Purpose, flow | The consumer sets `signalNeeded` before it re-checks and waits; the producer signals only if it swaps the flag from true [S] |
| Threads, ownership | One ring shared by sequence numbers; preallocated entries |
| Synchronization, ordering | Atomic get-and-set plus a mutex; the re-check after setting the flag prevents a lost wake [S] |
| Failure handling | `barrier.checkAlert()` ends a wait [S] |
| Resources, platform | Fixed ring; Java |
| Performance evidence | None used |
| Limitations | No gain when the consumer sleeps between events |
| Licence | Apache-2.0 |
| Decision | RETAIN our equivalent: `waiting_`, read and written under the queue's mutex |

### F3. Folly `EventCount` and libzmq `ypipe`

| Item | Record |
|---|---|
| Project, URL | Folly v2026.12.14.00, https://github.com/facebook/folly; libzmq v4.3.5, https://github.com/zeromq/libzmq |
| Commit | `0127718847eda61a25b73dcc8536a3aef26d8002`; `622fc6dde99ee172ebaa9c8628d85a7a1995a21d` |
| Paths, functions | `folly/synchronization/EventCount.h`: `notifyAtMost`, `prepareWait`, `wait`; `src/ypipe.hpp`: `flush`, `check_read` |
| Purpose, flow | Folly calls futex wake only if the waiter count is not zero. libzmq's `flush` compares and swaps one pointer, and a NULL there means that the reader sleeps [S] |
| Synchronization, ordering | Folly: one 64-bit word, `acq_rel` increments, epoch in the high half. libzmq: one writer and one reader [S] |
| Memory ownership | Folly none; libzmq passes ownership of queued items to the reader |
| Failure, resources | No failure path in these functions; libzmq allocates in chunks of 256 messages [S] |
| Platform | Futex, or an emulation elsewhere |
| Performance evidence | None used. Our own test of mutex, condition variable, futex and atomic wait found about 20 µs of signalling for each [E] |
| Limitations | Removes lock cost, not wake cost |
| Licence | Apache-2.0; MPL-2.0 (file-level copyleft) |
| Decision | REJECT a lock-free queue: the lock is not the bottleneck, and one would need new invariants and proofs |

### F4. OpenTelemetry C++ batch log processor

| Item | Record |
|---|---|
| Project, URL | opentelemetry-cpp v1.30.0, https://github.com/open-telemetry/opentelemetry-cpp |
| Commit | `c7b64ec660c1b6c65dff0932b3d1c3483bc6db64` |
| Path, functions | `sdk/src/logs/batch_log_record_processor.cc`: `OnEmit` (94-116), worker loop (196-232) |
| Purpose, flow | Emitters notify at half the queue or a full export batch; otherwise the worker runs on a schedule [S] |
| Synchronization | Notification is sent without the lock, and its comment accepts that one may be lost until the next schedule [S] |
| Failure handling | A full buffer drops the record [S] |
| Resources | Fixed queue size |
| Performance evidence | None used |
| Limitations | Loss and late wakes are acceptable for telemetry, not for a capture file |
| Licence | Apache-2.0 |
| Decision | RETAIN our stricter form: same half-full rule, no lost wake, a deadline from the oldest record, and overflow that ends the capture instead of dropping silently |

### F5. quill backend

| Item | Record |
|---|---|
| Project, URL | quill v14.1.0, https://github.com/odygrd/quill |
| Commit | `0c8aa0e4768e74c304cb5cb00da17560412cf416` |
| Paths | `include/quill/backend/BackendWorker.h` (713-750), `include/quill/backend/BackendOptions.h` (89-93) |
| Purpose, flow | Producers do not notify; the backend sleeps 500 µs when there is no work [S] |
| Threads, ownership | One queue per producing thread, one backend thread |
| Platform | Sleep length depends on timer slack and, on Windows, on the timer tick; the header documents both [S] |
| Performance evidence | Our equivalent with a 1 ms poll: 32 instead of 80 µs per event at 3,000/s, but about 21 ms of CPU per second when idle, against 0.02 ms [E, five blocks] |
| Limitations | Permanent idle cost; the master plan forbids polling unless measured and approved |
| Licence | MIT |
| Decision | REJECT as a default. Measured only |

### F6. Zenoh and Perfetto: commit in bulk

| Item | Record |
|---|---|
| Project, URL | Zenoh 1.10.2, https://github.com/eclipse-zenoh/zenoh; Perfetto v60.0, https://github.com/google/perfetto |
| Commit | `cc839802639e3b7ebea50990f7a819fe8990b0fe`; `94182a3dcb832f85f16f14f5788e9e93e4b5425e` |
| Paths, functions | `io/zenoh-transport/src/common/pipeline.rs`: `StageInOut::notify` (121-127); `src/tracing/core/shared_memory_arbiter_impl.cc` (172, 300-315, 409) |
| Purpose, flow | Zenoh's producer serializes into the current batch and skips the notification while the sender backs off. Perfetto's producer writes into shared memory itself and commits after a delay or at half the buffer [S] |
| Threads, ownership | In both the *producer* writes the serialized bytes; the other thread only moves finished batches [S] |
| Failure, resources | Fixed number of batches or chunks |
| Performance evidence | None used |
| Licence | EPL-2.0 or Apache-2.0; Apache-2.0 |
| Decision | ADAPT AS A PROTOTYPE: producer-side commit. An independent implementation; adoption needs owner approval |

### F7. CPython 3.14 interpreter lock

| Item | Record |
|---|---|
| Project, URL | CPython v3.14.0, https://github.com/python/cpython |
| Commit | `ebf955df7a89ed0c7968f79faec1de49f61ed7cb` |
| Paths | `Python/ceval_gil.c` (147, 327-332), `Modules/hashlib.h` (77), `Lib/threading.py` (362) |
| Purpose, flow | A thread that wants the interpreter waits up to 5 ms before it asks the holder to release it. Hashing releases the lock only from 2,048 bytes, and a capture line is about 520 [S] |
| Consequence | Producer, consumer and writer take turns; a writer that drains a long run delays the producer [E, A4-F2] |
| Licence | PSF-2.0 |
| Decision | RETAIN the interpreter's default settings. Batch sizes and a writer that yields every 8 records were measured |

### F8. SHA-256 instructions

| Item | Record |
|---|---|
| Source | The instruction set itself (Intel SHA extensions) and FIPS 180-4. No upstream implementation was opened or copied |
| Purpose | The capture format chains every record by SHA-256. V8.5 computed it in portable C++ |
| Performance evidence | 520 bytes: 4,017 ns portable, 972 ns with the instructions, same digests [E] |
| Platform | x86-64 CPUs with SHA, SSSE3 and SSE4.1, checked at run time. All others, including ARM64, keep the portable code |
| Licence | Written for this project, Apache-2.0 |
| Decision | INDEPENDENT IMPLEMENTATION, implemented in this campaign |

## Other projects

| Project and pin | Observation | Decision |
|---|---|---|
| DPDK `ddb3b0c4` | `rte_ring.h` offers bulk and burst operations and per-side sync types; consumers poll | REJECT polling; bulk take already present |
| liburing 2.15 `d41bf922` | `queue.c` enters the kernel only if `IORING_SQ_NEED_WAKEUP` is set (17-34) | REJECT for A4: writes are already one per 8 KiB or flush, about 0.08 per record |
| Aeron 1.54.4 `ae882895` | `BackOffIdleStrategy.h` (79-108): spin, yield, then sleep with doubling periods | REJECT: a 50 µs spin was worse in A4, and idle polling costs CPU |
| Boost.Lockfree `5366341c`, moodycamel v1.0.5 `9afb9974` | Lock-free queues; moodycamel's semaphore spins before it blocks (290-331) | REJECT: see F3 |
| Boost.Asio `eed19616`, Tokio `5215cd56` | Both limit how many threads they wake for new work | DEFER: relevant to several devices in A5 or later |
| FreeRTOS V11.3.3 `89592801` | A stream buffer wakes its reader at a trigger level (`stream_buffer.c` 237) | RETAIN: same idea as `batch` |
| Zephyr `dfd17f26`, ESP-IDF `30aaf645` | Local trees, read only | DEFER to the firmware stage |
| NNG `a19fd178` | `lmq.c`: bounded ring, `NNG_EAGAIN` when full | RETAIN our bounded queue |
| Cyclone DDS 11.1.1 `d8591faa`, iceoryx `9f9fb0d3` | Shared memory and event threads between processes | REJECT: capture has one process |
| pySerial v3.5 `0e763474`, PlatformIO v6.2.0 `9999a438`, LiteX `06029811` | pySerial interrupts a read through a pipe; LiteX and PlatformIO show UART FIFO and monitor design | DEFER to transport and device stages |
| Arrow `a006c590` | Columnar batches in `ipc/writer.cc` | DEFER: a new export format needs approval |
| Tracy v0.15.1 `460c346d` | Client-side profiler queue | DEFER as an optional developer tool |
| Hypothesis `4003edf2`, GenMC `fab5bba7`, Relacy `8fa4178d`, nanobind `af676a38` | Test and binding tools | DEFER: no new dependency without approval |
| spdlog v1.17.0 `79524ddd` | Notifies once per queued message | RETAIN ours, which notifies only a sleeping writer |

## Decision matrix

`+` better than today, `0` same, `-` worse, for the capture path.

| Option | Correctness | CPU | Throughput | Latency | Memory | Durability | Portability | Compatibility | New dependency | Upkeep | Class |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Keep mutex, condition variable and `waiting_` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | no | 0 | RETAIN |
| SHA-256 instructions | 0 | + | 0 | 0 | 0 | 0 | 0 (run-time check) | 0 | no | - (two paths) | INDEPENDENT IMPLEMENTATION |
| Producer-side commit | 0 | + | + | mixed | 0 | 0 | 0 | needs a new policy value | no | - | ADAPT (prototype) |
| Short scheduler slice | 0 | 0 | - | mixed | 0 | 0 | - (Linux 6.12+) | 0 | no | - | REJECT |
| Polling writer | 0 | mixed | + | - | 0 | 0 | 0 | 0 | no | 0 | REJECT |
| Lock-free queue | - (new proofs) | 0 | 0 | 0 | 0 | 0 | 0 | 0 | maybe | - | REJECT |
| io_uring writes | 0 | - (measured, see below) | 0 | 0 | - | needs new failure tests | - (refused by the default container filter) | 0 | yes | - | REJECT |
| Smaller Python batch | 0 | see report | 0 | see report | 0 | 0 | 0 | default needs approval | no | 0 | owner decision |

## Provenance and licences

No third-party source was copied into PulseBridge, and no dependency was added. The product licence stays Apache-2.0.

| Licence (read from the pinned tree) | Projects | If code were ever reused |
|---|---|---|
| Apache-2.0 | Aeron, Arrow, Disruptor, Folly, iceoryx, OpenTelemetry C++, Perfetto, PlatformIO, Zenoh (also EPL-2.0), GenMC (also MIT) | Keep notices, state changes; includes a patent grant |
| MIT | FreeRTOS, NNG, quill, spdlog, Tokio, liburing (also LGPL-2.1) | Keep the notice |
| BSD | LiteX, nanobind, pySerial, Relacy, Tracy, DPDK libraries | Keep the notice; DPDK marks files individually |
| Boost 1.0 | Boost.Lockfree, Boost.Asio | Keep the notice in source |
| Boost 1.0 or simplified BSD | moodycamel | Keep the notice; the semaphore is under zlib |
| PSF-2.0 | CPython | Keep the notice |
| MPL-2.0 | libzmq, Hypothesis | Changed files stay MPL; not suitable for copying into our files |
| EPL-2.0 or EDL-1.0 | Cyclone DDS | Choose EDL (BSD style) |
| GPL-2.0 | Linux | Not compatible with copying; read only |

Uncertain: patents were not searched for any project. File-level headers were not audited beyond the files cited above; that is needed
before any future reuse. The Boost.Asio checkout holds no licence file at its root, so its licence is taken from its file headers.

## Architecture campaign: execution models read

Read at pinned commits, not built, run or copied. No licence or dependency change.

| Project | Commit | Licence | What it shows [S] | Decision |
|---|---|---|---|---|
| Seastar | `4aa96b3c` | Apache-2.0 | Messages between cores are queued in groups, and a core is woken only after it has marked itself asleep | Not adopted: polling needs a dedicated CPU |
| SPDK v25.09 | `a2f2a0b2` | BSD-3-Clause | An event for another reactor needs a notification only if that reactor is in interrupt mode; the others poll | Not adopted: permanent busy waiting |
| libuv v1.51.0 | `5152db2c` | MIT | File work waits in a thread pool on one condition variable; io_uring with a kernel polling thread is off unless requested | Supports rejecting the polling form of BCNA |
| Linux | `204d9a62` | GPL-2.0, read only | Ext4 refuses non-blocking buffered writes; io_uring then hands them to a kernel worker | Reason for the BCNA result |
| glibc 2.43 | `f762ccf8` | LGPL-2.1-or-later | The mapping threshold rises when a large mapped block is freed | Cause of A4-F6 |

**Measured by this project [E]:** a submission probe on ext4 (232 runs). One io_uring submission per record cost 62.6 to 355.6 µs against 60.1 µs for
today's writer wake ([BCNA](V85_A4_EXECUTION_TOPOLOGY_DECISION.md)).
