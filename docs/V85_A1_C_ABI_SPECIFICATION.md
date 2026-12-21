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

| Capability | A1 | A2 |
|---|---|---|
| `CAPTURE`, `SYNTHETIC`, `SCHEDULE` | Present | Present |
| `SERIAL` | Absent | Present ([configuration](V85_A2_SERIAL_CONFIGURATION_SPEC.md)) |
| `REPLAY` | Absent | Absent |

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
- The host must not use a runtime during or after a successful `destroy`.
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
