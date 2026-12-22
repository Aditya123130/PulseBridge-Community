# V8.5 stage A3: A2-T11, descriptor count after a failed open

## The finding

Hosted run 50865583361 (commit `8a3d456`, clang++ with AddressSanitizer): the check that a failed serial open
keeps no descriptor found a different count once, and `serial_check` stopped. In A2 the check was given a wait of
up to 2 s for a difference to go, and a listing of the descriptors when it lasts. It did not recur in the hosted
runs of `6da1a19`, `0101ee1` and `9e5db91`. Cause not established at the end of A2.

## What was inspected

| Area | Result |
|---|---|
| Ownership in `SerialTransport::open` | One descriptor at most, held by the RAII `Descriptor` from `open(2)` on. Every early return (`flock` refused, `EINTR` with stop, `configure` failed, `TIOCMBIC` failed) either destroys the local `Descriptor` or calls `close()`, which resets `port_fd_`. No path duplicates or releases it. `O_CLOEXEC` is set. |
| Serial, event and cancel descriptors | The stop token's descriptor belongs to the `Link` of the check, created before the count is taken and destroyed after it; `open` creates none. |
| Capture file lifecycle | Not involved: the check opens no capture. |
| Test isolation | `open_failures` constructs a `PtyDevice` first. Its thread opens no descriptor after construction (master and slave are opened in the constructor), but it runs concurrently with the count. |
| Sanitizer behaviour | The ASan and LSan runtimes open files of their own from time to time (for example `/proc/self/maps` when a thread starts or when memory is mapped), briefly, from any thread. Those descriptors are counted by `/proc/self/fd`. |
| Measurement timing | **The check counted all descriptors of the process, twice.** A descriptor held for a moment by another thread changes one of the two samples. A2's wait handles one in the second sample. **One in the first sample makes the first count one too high, and no wait can bring the second down to it: the check then fails, after 2 s, with no descriptor of the port open.** |

## Root cause

The A2 measurement was not exact. It could fail without any leak whenever a transient descriptor of another thread
fell into the first count, and the only process in which other code opens descriptors unpredictably is a sanitized
one. This matches the single occurrence, under ASan, and the absence of any port descriptor in the code paths. The
hosted log of the failure has no descriptor listing (the listing was added afterwards), so the direction of the
difference cannot be read from it: the cause is **established as a defect of the measurement that explains the
observation, not proven to be the event of that run**.

## Correction (A3)

- A failed open is now checked exactly: the descriptors of the process that refer to the port (resolved with
  `canonical`, compared with each `/proc/self/fd` link) must be as many after as before, **at once, without a wait**.
  No other thread opens the port, so the number cannot change by accident.
- The count of all descriptors remains as a second check, for leaks of any other kind: only an increase that lasts
  2 s fails. A lower count is a transient descriptor in the first sample, not a leak.
- The timeout was not raised.

## Controls

| Control | Expected | Result |
|---|---|---|
| Planted defect `refused_lock_keeps_descriptor`: a refused `flock` releases the descriptor instead of closing it | `serial_check` fails | Detected ([negative controls](V85_A3_NEGATIVE_CONTROLS.md)) |
| Existing `descriptor_leaked` (A2): `close()` keeps the descriptor | Fails | Kept |
| Unchanged copy | Passes | Kept |

## Status

**Closed as a measurement defect, corrected and controlled.** If a lasting increase of the total recurs, the listing
shows the descriptor, and it is a new finding.
