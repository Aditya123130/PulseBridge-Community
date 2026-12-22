# V8.5 stage A3: resource exhaustion and backpressure

Each condition of the A3 prompt (§7) with the check that covers it. "A3" marks checks added in this stage; the others
existed and were rerun on the A3 source. Results: all pass on the A3 source (see
[sanitizers](V85_A3_SANITIZER_RESULTS.md) for the builds) and each listed planted defect is detected
([negative controls](V85_A3_NEGATIVE_CONTROLS.md)).

| Condition | Check | Expected behaviour | Result |
|---|---|---|---|
| Full queue | `offers_never_allocate` (A3), `exact_limits` | `QUEUE_LIMIT`, one record rejected, capture fails explicitly, no allocation even with every allocation failing | Pass |
| Maximum record size | `oversized_record_never_allocates` (A3), `exact_limits` | `RECORD_LIMIT`, nothing of the record written, no allocation | Pass |
| Byte limit | `queue_fills_to_its_byte_limit` (A3) | `BYTE_LIMIT` after at least three records of 3,000 bytes in 16 KiB | Pass |
| Largest configuration | `largest_configuration_stays_virtual` (A3) | Starts; resident memory grows by under 16 MiB; 2,000 records complete | Pass |
| Bursts, slow consumer | `queue_fills_to_its_byte_limit`, `offers_never_allocate` (writer held), runtime `blocked_disk`, serial `a_device_that_does_not_read` | Limits refuse, acquisition continues, memory bounded | Pass |
| Serial fragmentation | Serial differential (`--differential`), `allocation_check serial_immediate_faults` (A3) | Same results as the Python transport; no allocation | Pass |
| Sustained input | `steady_state_allocations` (25,000 records, A3: zero extra allocations), `many_lifecycles` | No growth | Pass |
| Memory exhaustion | Engine `start_failures` (every allocation of start failed in turn), runtime `allocation_failures` | Start fails with `ENOMEM`, nothing leaks; acquisition unaffected | Pass |
| Writer start failure | `start_failures` (`pthread_create` fails), runtime `capture_failure_is_not_fatal` | Start error; descriptor stays with the caller | Pass |
| Writer termination | `writer_exception`, `failed_thread_join`, `write_faults` | Reported as write failure; join failure reported | Pass |
| Stop during backlog | Runtime `stop_closes_admission`; `offers_never_allocate` and `queue_fills_to_its_byte_limit` stop with a full queue; `late_cancel_after_a_timed_out_stop` | Queued records written, then the footer; no admission after stop | Pass |
| Cancel during I/O | `cancel_during_a_batch`, `stop_interrupts_waits`, serial cancellation | Stops between records; every wait ends on a stop | Pass |
| Repeated start/stop | `many_lifecycles`, runtime *repeated lifecycles*, serial `repeated_sessions` | No leak of memory, descriptors or threads (`balanced`) | Pass |
| Reconnection | `allocation_check serial_immediate_rehandshake` (A3), serial `renewals`, runtime `link_loss` | A device session that expires is renewed by a new handshake, without allocation. A lost link is not reconnected (as in A2): it ends the session explicitly (reason 8) | Pass; reconnection after a lost link is not a feature |

No condition drops data silently: every refusal is counted (`rejected`, `dropped`) and sets a primary error or a
terminal reason. No condition grows memory beyond the bounds in [memory bounds](V85_A3_MEMORY_BOUND_ANALYSIS.md).
