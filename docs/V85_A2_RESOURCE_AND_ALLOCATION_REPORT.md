# V8.5 stage A2: resource and allocation report

## Allocations

| | On the acquisition thread, after start |
|---|---|
| Serial port, no capture, 5,000 samples | **0** |
| Synthetic device, no capture | 0, as in A1 |
| With a capture | 14 to 32 with the synthetic device, measured in A1 (finding A1-04, stage A3). Not measured again with a serial port; the transport itself makes none |

`serial_check` counts them and fails if the first number is not 0. The transport allocates one
object and copies the path of the port before the start, nothing afterwards.

## Memory, threads, descriptors

Measured from `/proc` during five serial sessions without a capture.

| | Serial | Limit |
|---|---|---|
| Peak memory of the process | 2.7–2.8 MiB | 16 MiB over an idle process |
| Threads | 3: main, signals, acquisition | — |
| Descriptors | 5: three standard, the port, the stop `eventfd` | — |

The runtime itself still has two threads without a capture and three with one. The signal thread
belongs to the program, not to the library.

## Bounds

| Item | Bound |
|---|---|
| Read buffer | 4,096 bytes, once per session |
| Host queue | `--queue`, default 256 samples |
| Capture queue | Default 1,024 records, at most 65,536 |
| Failed reads in a row without data | Limited; then the link counts as lost |

A full host queue follows the declared overload rule; nothing grows.

## Cleanup

| Situation | Check | Result |
|---|---|---|
| 60 sessions on one port | Descriptors and threads as before | PASS |
| Each failing system call during open | Descriptor closed, lock released, port usable again | PASS |
| Hangup, timeout, stop, abort | Same | PASS |
| Leaks | Address and leak sanitizer, 60 rounds | PASS |

The planted defect `descriptor_leaked` proves that the check works.

Endurance over hours was not tested. It belongs to stage A5.
