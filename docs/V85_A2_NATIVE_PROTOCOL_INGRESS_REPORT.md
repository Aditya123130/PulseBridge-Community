# V8.5 stage A2: native protocol ingress report

Bytes from a serial port reach the qualified frame parser of the existing data plane without a
second parser. How the operating system splits them changes nothing.

## Path of a reply

1. `ppoll` reports data. One `read` takes what is there, up to 4,096 bytes.
2. `pb_dp_feed_binary` adds it to the frame buffer, finds frames of 34 bytes and checks the CRC.
3. It checks version, type, fields, nonce, request number, boot identity and sequence.
4. The first frame that passes everything is the sample. Other frames are counted and refused.
5. With no such frame the session reads again, until the deadline of the request.

After a timeout the partial frame is dropped, so an old half can never join a new one.

## Requirements

| Case | Result | Evidence |
|---|---|---|
| Valid sustained traffic | PASS | 3,000 samples in one session of the whole runtime; 60 rounds of repeated sessions |
| Every split position of a reply | PASS, all 33 | `serial_check --splits`, compared with Python |
| Random fragments of 1 to N bytes | PASS | Differential seeds |
| Several frames in one read | PASS | Stale, repeated and foreign replies sent before the valid one |
| Every single-bit error of a reply | PASS, all 272 refused | `serial_check --flips`, compared with Python |
| Wrong CRC, unknown symbol, unexpected type | Refused and counted | Differential seeds |
| Truncated reply | Counted as a timeout; the next one is accepted | Differential seeds; "stop in a partial frame" |
| Random bytes before a reply | Skipped; resynchronises at the next frame | Differential seeds |
| Sequence number wraps from 2^32 − 1 | PASS, no gap counted | Runtime session "wrap"; differential seeds |
| Duplicate, older, stale, foreign boot | Refused and counted | Differential seeds |
| Missing sequence numbers | Accepted; gap counted | Differential seeds |
| Largest frame | Every binary frame has a fixed size, 14 or 34 bytes. Handshake lines: up to 191 characters; a longer one is discarded to its newline | Handshake test with a line that is too long |

## Bounds

| Item | Bound |
|---|---|
| Read buffer | 4,096 bytes |
| Handshake line, read piece | 191 and 256 bytes |
| Bytes examined for one request | Limited by the deadline: a link that sends endless other bytes ends as a timeout |
| Allocations on the acquisition thread | 0 in a session of 5,000 samples, start and end included, without a capture |

`parser_overflows` stays 0 with the native transport, because a read is never larger than the
parser's buffer. The tests require that.

## Not counted

Bytes that follow the accepted reply in the same read are consumed without a counter. This rule comes
from the Python transport and was kept, so that both report the same numbers. See the
[error contract](V85_A2_ERROR_AND_CANCELLATION_CONTRACT.md#accounting).
