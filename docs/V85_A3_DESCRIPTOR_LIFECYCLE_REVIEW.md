# V8.5 stage A3: descriptor lifecycle review

Every descriptor the runtime and the capture engine create, from source review of `native/` at the A3 source.

| Descriptor | Created | Owner | Released | Failure paths |
|---|---|---|---|---|
| Stop token event (`eventfd`, `EFD_CLOEXEC`) | `StopToken` constructor, one per runtime session | `StopToken` (RAII `Descriptor`) | Destructor | Creation failure throws `system_error`, reported as a start or create error; nothing leaks |
| Serial port (`open`, `O_CLOEXEC`, `O_NONBLOCK`) | `SerialTransport::open` | Local `Descriptor`, then `port_fd_` after the advisory lock | `SerialTransport::close()` or destructor | Refused lock, failed settings, failed `TIOCMBIC`: the local `Descriptor` is destroyed or `close()` resets `port_fd_`. Checked by `open_failures` (exact count of descriptors that refer to the port, A3) and the planted defects `descriptor_leaked` (A2) and `refused_lock_keeps_descriptor` (A3) |
| Capture file (`open`, `O_EXCL`, `O_NOFOLLOW`, `O_CLOEXEC`) | `CaptureSink::start` | Local `Descriptor` until `pb_engine_start` succeeds, then the engine | The writer closes it at the end; `close` is never retried (Linux releases the descriptor on error) | Engine start failure: the descriptor stays with the caller, which closes it and removes the new file. Checked by `start_failures` (engine) and the planted defect *descriptor closed on failed start* |
| Synthetic transport | none | — | — | — |

## Checks that cover descriptors

- Every native check scenario runs inside `balanced()`, which requires the descriptor count of the process to be unchanged at the end.
- `allocation_check` checks the count after each of its 14 sessions.
- The Python capture tests read `/proc/self/fd` around native captures (`tests/test_capture_engines.py`).
- ASan (leaks), and `serial_check` under every sanitizer build.

## Findings

No descriptor leak was found in A3. The one irregularity, A2-T11, was a defect of the measurement, not of the
ownership ([A2-T11](V85_A3_A2_T11_INVESTIGATION.md)).
