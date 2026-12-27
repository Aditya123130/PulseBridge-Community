# V8.5 stage A2: differential verification report

**The native session and the existing Python client agree in every one of 10,000 random sessions.**
The Python client, unchanged, is the reference.

## Method

1. A software device behind a pseudo-terminal answers a native session and injects faults from a seed.
2. The test records what the native session read, and where each read ended.
3. The Python client runs its own `exchange` on the same bytes at the same boundaries.
4. Every exchange is compared. The first difference fails the test and names the session.

| Compared | How |
|---|---|
| Requests | Byte for byte |
| Accepted, refused, timed out, abandoned | Per exchange |
| Format, CRC, stale, duplicate counts, gaps, boot changes | Per exchange |
| Samples: values, symbol, decision, history, sequence, nonce, boot, device time | Per sample; the three statistics bit for bit |
| Order and session accounting | Request numbers, number of exchanges, reason of the end and system error |
| Bytes | What the session received is the start of what the device wrote, in that order |

## Results

Reproduce with `PB_TEST_SERIAL_SEEDS=10000 python -m unittest tests.test_serial_native.DifferentialTests`.

| | Local, 10,000 seeds |
|---|---|
| Sessions that differ | **0** |
| Samples accepted | 309,223 |
| CRC errors, format errors | 38,166 and 191,652 |
| Duplicate or older sequence numbers | 13,323, of them 9,923 older |
| Stale replies | 26,349 |
| Sequence numbers missing | 18,104 |
| Timeouts, abandoned by a hangup | 10,966 and 928 |
| Replies that arrived in several reads | 53,252 |
| Sessions across the wrap of the sequence number | 1,487 |
| Sessions that ended complete, by a lost link | 8,704 and 1,296 |

The test requires that every kind of fault occurs at least once.

Exhaustive parts, all equal to Python:

| Part | Cases |
|---|---|
| Split position of a reply | All 33 |
| Single-bit error of a reply | All 272, all refused |
| Acknowledgement lines, valid and malformed | About 540 |

Hosted runs repeated this with 3,400 seeds on each of three targets, g++ x86-64, clang++ x86-64 and g++
ARM64, without a difference: run 50958273641 on `0101ee1` ([hosted CI](V85_A2_HOSTED_CI_REPORT.md)).

## Capture contents

A native session writes a capture and prints its samples. The Python `CaptureReader` verifies the
file, and its records equal the printed samples. The program also runs against `pi/simulator.py`,
which was written independently of the new device.

## What the comparison does not cover

| Item | Reason |
|---|---|
| Time | The replay has no real clock. Deadlines are tested in `serial_check` |
| Python counters for older and repeated numbers separately | Python has one counter; their sum is compared |
| Parser overflow | Cannot occur natively: a read is never larger than the parser's buffer |
| Errors common to both | A mistake in the shared rules would not show. The firmware's own tests and the protocol specification are separate checks |
| The native parser against Python on random bytes | Covered since the V8.5 campaign by `tests/test_dataplane_native.py` |
