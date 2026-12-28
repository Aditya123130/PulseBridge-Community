# V8.5 stage A1: runtime C ABI, version 1

The header `native/pb_runtime.h` is the interface. This file explains its rules. The ABIs of the
capture engine (`pb_engine_*`, version 2) and the data plane (`pb_dp_*`, version 1) did not change.

## Functions

| Function | Purpose | Errors |
|---|---|---|
| `pb_rt_abi_version` | Version of the library | — |
| `pb_rt_capabilities` | Capability bits of this build | — |
| `pb_rt_config_init` | Fill a config with defaults | `EINVAL` |
| `pb_rt_create` | Validate, reserve memory | `EINVAL`, `ENOTSUP`, `ENOMEM`, or the errno of a failed system call |
| `pb_rt_start` | Open, shake hands, run | `EPERM`, `EIO`, `ECANCELED` |
| `pb_rt_request_stop` | Stop, or cancel | `EINVAL` |
| `pb_rt_wait` | Wait until terminal | `EPERM`, `ETIMEDOUT` |
| `pb_rt_status`, `pb_rt_metrics` | Copy one coherent snapshot | `EINVAL` |
| `pb_rt_read` | Copy samples in bulk | `EPERM`, `ETIMEDOUT`, `ENODATA` |
| `pb_rt_read_batch` (A6) | Wait for a minimum number of samples, copy up to a maximum | `EPERM`, `ETIMEDOUT`, `ENODATA`, `EINVAL` |
| `pb_rt_observe` (A5) | Copy one coherent observation snapshot | `EINVAL` |
| `pb_rt_capture_start` (A6) | Start a capture in a running session | `EPERM`, `EBUSY`, `EINVAL`, or the errno of creating the file |
| `pb_rt_capture_stop` (A6) | Close the newest capture, or cancel it | `EPERM`, `EINVAL` |
| `pb_rt_capture_wait` (A6) | Wait until its writer ended | `EPERM`, `ETIMEDOUT`, `EINVAL` |
| `pb_rt_capture_status` (A6) | Copy its full status | `EINVAL` |
| `pb_rt_events` | Copy diagnostic events | `EINVAL` |
| `pb_rt_destroy` | Free | `EBUSY` |
| `pb_rt_name` | Public name of a code | Returns `NULL` |
| `pb_rt_software_version` | Version of the sources | — |

Every function that takes a pointer or a size returns `EINVAL` for a null pointer or a wrong size.

**Beyond the approved sketch:** `config_init`, `metrics`, `events`, `name` and `software_version` are
additions. The status and metrics structs end in `_data`, because C does not allow a type and a
function with one name.

## Versioning

1. A host compares `pb_rt_abi_version()` with `PB_RT_ABI_VERSION` before any other call.
2. The config repeats the version. `create` answers `ENOTSUP` to another one.
3. Within version 1, functions and capability bits may be added. A struct, a code or a meaning may
   not change. That needs a new version and the owner's approval.
4. Every struct is passed with its size. A size other than this version's returns `EINVAL`. There is
   no partial read of a shorter struct.
5. Reserved fields must be 0.
6. A host names the capabilities it needs in `required_capabilities`. A missing one is `ENOTSUP`,
   never a silent substitute.

| Capability | A1 | A2 | A6 |
|---|---|---|---|
| `CAPTURE`, `SYNTHETIC`, `SCHEDULE` | Present | Present | Present |
| `SERIAL` | Absent | Present ([configuration](V85_A2_SERIAL_CONFIGURATION_SPEC.md)) | Present |
| `REPLAY` | Absent | Absent | Absent |
| `LIVE_CAPTURE`, `BATCH_READ` | Absent | Absent | Present |

A6 adds five functions and two capability bits. No struct, code or meaning changed, so the version
stays 1. A host built for A5 runs unchanged; a host that needs the additions asks for their bits.

Struct sizes on LP64 (x86-64 and ARM64):

| Struct | Bytes | Struct | Bytes |
|---|---|---|---|
| `pb_rt_workload` | 48 | `pb_rt_sample` | 120 |
| `pb_rt_synthetic` | 64 | `pb_rt_status_data` | 216 |
| `pb_rt_serial` | 24 | `pb_rt_histogram` | 544 |
| `pb_rt_capture` | 104 | `pb_rt_metrics_data` | 1,784 |
| `pb_rt_config` | 320 | `pb_rt_event` | 32 |

## Ownership and lifetimes

- `pb_runtime` is opaque. The host owns it from a successful `create` to a successful `destroy`.
- On an error `create` sets `*out` to `NULL`.
- Pointers in arguments and inside a config are borrowed for the call. The runtime copies the
  schedule, identifiers and path. The host may free them when `create` returns.
- Samples, events and snapshots are copied into the host's memory.
- Text from `pb_rt_name` and `pb_rt_software_version` is static.
- There are no callbacks. The runtime never calls the host.

## Threads

- Every function except `destroy` may be called from any thread at any time, also concurrently.
- The host must not use a runtime during or after a successful `destroy`. A freed or foreign handle
  is undefined behaviour, as with `free`; the library cannot detect it. A host that shares a handle
  between threads needs its own rule that the last user frees it. The Python and C++ bindings have one.
- `destroy` on an active runtime returns `EBUSY` and changes nothing.
- A runtime does not survive `fork`. A child must not call into it.
- The runtime changes no signal handler and no signal mask of a host thread, beyond the moment in
  which it creates a thread.

## Exceptions and memory

- Every function is `noexcept`. `create` turns an allocation failure into `ENOMEM`; `start` reports
  one as `EIO` with reason `out_of_memory`.
- The tests make each allocation of `create` and `start` fail in turn.
- After `start` the acquisition thread allocates nothing without a capture. With one, the existing
  engine allocates 14 to 32 times in total while its buffers grow (finding A1-04, stage A3).

## Stop and cancel

See the [lifecycle](V85_A1_RUNTIME_LIFECYCLE_SPEC.md). In short: `request_stop(rt, 0)` drains,
`request_stop(rt, 1)` discards and counts, both return at once, and `wait` tells when it is over.

## Captures in a running session (A6)

- A capture may start at any time while the session is `running`, any number of times, one at a time.
  A second one while the writer of the last still runs is `EBUSY`. In any other state it is `EPERM`.
- The file is created by the calling thread, outside the runtime's lock. Acquisition does not wait.
- **Boundary.** The capture holds every sample accepted after it was installed and before its
  admission closed: a gapless run of sample indexes. A sample is in the file and in the queue, or
  in the queue only. `capture_start` returns after the first, `capture_stop` after the second.
- `capture_stop(rt, 0)` closes admission and lets the writer finish. `capture_stop(rt, 1)` also
  discards what the writer has not taken. Neither stops acquisition or waits for the disk.
- If the session stops while a capture starts, the stop wins: `EPERM`, and no file is left.
- A capture that fails, whether or not the host started it later, does not stop acquisition.
- `capture_*` in the status, the observation and `capture_status` describe the newest capture. Read
  the final status of one before starting the next.
- Only the newest capture decides the outcome of the session. One that the host itself cancelled
  is not a loss of the session.

## Batch reads (A6)

`pb_rt_read_batch(rt, out, size, capacity, wanted, timeout_ns, count)`:

| Case | Result |
|---|---|
| At least `wanted` samples queued | 0, up to `capacity` samples, without waiting |
| Fewer, and the timeout passes | 0 with what is there; `ETIMEDOUT` if nothing is |
| The session stops meanwhile | 0 with the rest; then `ENODATA` |
| `wanted` is 0, above `capacity` or above the queue's capacity | `EINVAL` |
| `timeout_ns` is 0 / negative | Never waits / waits without limit |

- `pb_rt_read` is the case `wanted == 1`.
- The host owns the output. The runtime allocates nothing for a read.
- Samples leave in order, each to exactly one reader. A waiting reader that needs more than there is
  does not hold up another that needs less.
- **Trade-off.** A larger `capacity` saves calls and costs nothing while the queue is short. A larger
  `wanted` saves wake-ups and costs latency: the first sample waits for the last one, `(wanted - 1)`
  intervals at a steady rate. A slow host loses samples by the queue's capacity, not by the batch.

## Locking (measured in A6)

One mutex protects a runtime. The A6 measurement covered 20 cases: one and four readers, batches of 1
to 1,024, with and without a capture, 22,000 to 850,000 samples/s in WSL2 on the synthetic device.

| | p50 | p99 | Worst case |
|---|---|---|---|
| Acquisition waits for the lock, one reader | 0.1 µs | At most 2.5 µs in most cases | 39 µs (capture, batch 8) |
| Acquisition waits, four readers, batch 1 | 0.1 µs | 115–126 µs | About 1 ms, when the holder is preempted |
| A reader holds the lock | | 0.3 µs at batch 1, 2 µs at 64, 18 µs at 1,024 | |

At 3,000 events/s one event has 333 µs. The lock was kept: the measurement gives no reason for a
lock-free queue or finer locks. Several threads that read one sample at a time are the bad case, and
batch reads avoid it.

## Counters

- `samples == queued + delivered + dropped + discarded` in every status snapshot.
- `capture_*` counts records of the file: every sample, and one lifecycle record that opens it.
- A full host queue drops the **new** sample and counts it, as the Python SDK does.
- Sample indexes start at 1, as in the Python SDK.
- A value that does not exist has no flag set. It is never reported as a measured zero.

## How compatibility is checked

- `tests/native/runtime_consumer.c` is a C11 program. It is compiled by a C compiler with
  `-Wpedantic -Werror` against the header and linked to the library. It covers every function, every
  state error, wrong sizes and versions, and use from two threads.
- `runtime_consumer --layout` prints sizes and offsets from C. The tests compare them with the
  binding used in Python.
- A test compares the exported symbols with the header.
- The same C program runs in a container without Python on x86-64 and ARM64.
