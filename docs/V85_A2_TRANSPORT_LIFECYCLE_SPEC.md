# V8.5 stage A2: transport lifecycle

The runtime's states are those of [stage A1](V85_A1_RUNTIME_LIFECYCLE_SPEC.md). This file adds what
happens on the port.

## Session

| Step | Transport | Limit |
|---|---|---|
| 1. Open | Check the path, open, lock, try the session rate, set 115200, DTR and RTS low | No wait |
| 2. Wait | 2.2 s without a request, so that the device has ended any earlier session | 2.2 s |
| 3. Handshake | Send `H,3,…`, wait for `A,3,…` with this nonce, rate and a correct CRC | `--timeout-ms`, at least 1 s |
| 4. Change rate | Set the session rate, wait 80 ms, discard received bytes | 80 ms |
| 5. Run | One request at a time; read until its reply or its deadline | `--timeout-ms` per request |
| 6. Close | Discard unsent bytes, close | No wait |

A start therefore takes about 2.3 s. The wait is a rule of the firmware: a device ignores a
handshake while it still has a session, and ends that session after 2 s without a request.

## Renewing an idle session

With requests far apart the device ends the session between them. The runtime shakes hands again,
250 ms before the next request is due, if more than 1.85 s will have passed since the last reply. The
new session has a new nonce, so a late reply to the old one is never accepted. Request and sequence
numbers start again, and no gap is counted.

**Requests 1.85 to 2.5 s apart are late**, by up to about 0.45 s. The runtime must first be silent for
2.2 s, then the handshake and the change of rate take another 0.1 s. `lateness` reports it. Use a
shorter or a longer interval.

## When a session ends

| Cause | Reason | Outcome |
|---|---|---|
| Event, time or schedule limit | `event_limit`, `duration_limit`, `workload_end` | `complete` |
| Stop while running | `stop` | `complete` |
| Stop during the start | `stop` | `cancelled`: no session ran, no capture file is made |
| Cancel | `cancel` | `cancelled` |
| Port cannot be opened or set | `open_failed` | `failed` |
| No valid acknowledgement, wrong board | `handshake_failed` | `failed` |
| Hangup, input or output error, three silent requests in a row | `link_lost` | `failed` |

A device that goes away while the runtime waits for the next due time is noticed at the next request.

After a lost link the runtime is terminal. The capture is closed in order: records already accepted
are written. **The runtime never opens a port again by itself.** To recover, destroy the runtime and
create a new one. Automatic recovery and device discovery belong to V8.6.

## Ownership

| Resource | Owner | Released |
|---|---|---|
| Port descriptor and its lock | `SerialTransport` (`Descriptor`) | `close`, or the destructor |
| Stop `eventfd` | `StopToken` | With the runtime |
| Copy of the path, configuration | `Config`, in the runtime | With the runtime |
| Read buffer, 4,096 bytes | `Session` | With the session |
| Handshake buffers, under 600 bytes | Stack of the handshake | At its end |
| Acquisition thread | `Runtime` | Joined before the terminal state |

- Only the acquisition thread calls the transport, and only it closes the port. Another thread can
  only signal the `eventfd`, so no descriptor is closed while it is in use.
- The port is closed on every path, also when only a part of the start succeeded.
- After the terminal state no sample is accepted and no byte is written.

## Evidence

`tests/native/serial_check.cpp`: each step of a start made to fail, 60 rounds of sessions with a
constant number of descriptors and threads, and stops in every phase. Planted defects:
`descriptor_leaked`, `port_not_locked`, `no_wait_for_old_session`, `session_never_renewed`,
`renewed_with_old_nonce`.
