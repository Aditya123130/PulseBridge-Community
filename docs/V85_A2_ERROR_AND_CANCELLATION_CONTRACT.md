# V8.5 stage A2: errors and cancellation

Every failure has a reason and an errno value, in the status, in the event log and in the program's
summary. Nothing is retried without a limit.

## Errors that end the session

| Condition | Reason | Error |
|---|---|---|
| No such device | `open_failed` | `ENOENT`, `ENODEV`, `ENXIO` |
| No permission | `open_failed` | `EACCES` |
| Port in use | `open_failed` | `EBUSY` |
| Not a terminal | `open_failed` | `ENOTTY` |
| Driver refuses the settings | `open_failed` | `ENOTSUP` |
| No free descriptor | `open_failed` | `EMFILE`, `ENFILE` |
| No answer to the handshake | `handshake_failed` | `ETIMEDOUT` |
| Another board profile | `handshake_failed` | `EPROTO` |
| Hangup or end of stream | `link_lost`; during the start `handshake_failed` | `EIO` |
| Read or write error | `link_lost` | The errno of the call |
| Descriptor closed by other code | `link_lost` | `EBADF` |
| Three requests in a row without a reply | `link_lost` | `ETIMEDOUT` |

Invalid options never get this far: `pb_rt_create` returns `EINVAL` or `ENOTSUP`, and the program
ends with status 2.

## Conditions the session survives

| Condition | Action | Counted in |
|---|---|---|
| `EINTR` | Repeat; the deadline stays | — |
| `EAGAIN` | Wait for the port again | — |
| Port reported ready but empty | Wait again, at most 16 times per read, then `EIO` | — |
| Partial write | Write the rest | `bytes_tx` when the request is complete |
| Partial frame | Keep it, read more | `reads` |
| One or two silent requests | Drop the partial frame, send the next request | `timeouts` |
| Wrong CRC, wrong field, noise | Search for the next frame | `crc_errors`, `format_errors` |
| Reply to an older request | Refuse | `stale_replies` |
| Repeated or older sequence number | Refuse | `duplicate_replies`, `out_of_order_replies` |
| Missing sequence numbers | Accept the sample | `sequence_gaps` |

## Accounting

- `requests == responses + timeouts + abandoned` in every terminal state.
- `samples == queued + delivered + dropped + discarded` in every snapshot.
- **One limit is inherited from the Python transport:** when a read contains the accepted reply and
  more bytes after it, those bytes are consumed without being counted. They cannot contain an
  expected sample, because only one request is outstanding. A second copy of a reply is therefore
  counted only when it arrives in a later read, and then as `stale_replies`.

## Stop and cancel

| Moment | Stop | Cancel |
|---|---|---|
| Opening, waiting, handshake | Ends the start at once; `pb_rt_start` returns `ECANCELED` | Same |
| Waiting for the next due time | Ends the wait at once | Same |
| Waiting for a reply, also after a partial frame | Request counted as `abandoned` | Same |
| Blocked write | Same as waiting for a reply | Same |
| Samples and capture records already accepted | Delivered and written | Discarded and counted |

- A stop is a flag and one `eventfd`. Every wait of the acquisition thread includes it, so no wait
  has to time out first.
- Requests may be repeated and may come from any thread. The first result stands.
- If a stop and a link failure meet, exactly one reason is reported and the counts stay exact.
- The program collects SIGINT and SIGTERM in a thread of its own, so a signal now also ends a start.
  In stage A1 it had to wait for the end of the start.

## Not claimed

- A capture that was closed after a lost link is complete up to its last record. This says nothing
  about power loss.
- A driver that blocks inside a system call can delay a stop. Pseudo-terminals never do.
