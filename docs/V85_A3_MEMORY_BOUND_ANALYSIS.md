# V8.5 stage A3: memory bounds

Symbols: `R` = `max_pending_records`, `B` = `max_pending_bytes`, `M` = `max_record_bytes` (capture configuration,
unchanged ranges: R 1..65,536, B 1..2^28, M 256..65,536). `Q = min(B, R × M)`.

## Capture engine

| Item | Bound | Defaults (R 1,024, B 8 MiB, M 64 KiB) | Largest configuration |
|---|---|---|---|
| Queue buffers (2) | 2 × (Q + M) | 16.13 MiB | 2 × (256 MiB + 64 KiB) = 512.1 MiB |
| Size and index vectors (2 each) | 2 × R × (4 + 8) bytes | 24 KiB | 1.5 MiB |
| Writer line, output and footer buffers | about 2 × M plus constants (A1) | about 130 KiB | about 130 KiB |
| Text fields of one sample | 4,096 bytes each (`kMaxString`), larger samples are invalid | — | — |
| One record | M, envelope included | 64 KiB | 64 KiB |
| Queued records | R and B, whichever is reached first | — | — |

Reserved at start, never grown. Measured at the defaults: 17,110,896 bytes in the start phase of the acquisition
thread, of which 2 × 8,454,144 are the queue buffers ([baseline](V85_A3_ALLOCATION_BASELINE.md)).

**Resident memory** grows only with pages that records reach, so it follows the deepest backlog, as before, but can no
longer exceed the bound. The check `largest_configuration_stays_virtual` starts the largest configuration and requires
that resident memory grows by less than 16 MiB (not checked under ASan, which writes shadow memory for each
allocation), then captures 2,000 records.

## Why a record that fits can never be refused by the reservation

Before a record is encoded, the incoming buffer holds the bodies of the queued records. Admission keeps their total
at or below B (each size counts its body plus the envelope), and each body is at most M, so the total is at most Q.
The capacity is Q + M, so a body of at most M always fits; a body that does not fit is longer than M and is refused as
`RECORD_LIMIT` by its counted length, which the limit check does anyway. `admit` checks `over()` as well, so a wrong
reservation could only refuse a record, never store a truncated one. The planted defect *no room for the record being
encoded* (reservation without the `+ M`) is detected.

## Overflow behaviour

| Condition | Result |
|---|---|
| Record longer than M | `RECORD_LIMIT`, capture fails, record counted as rejected, nothing written of it |
| R records queued | `QUEUE_LIMIT`, same |
| B bytes queued | `BYTE_LIMIT`, same |
| File budget reached | `FILE_LIMIT`, same |
| Invalid sample (text over 4,096, bad kind) | `INVALID_RECORD`, same |
| Reservation fails at start | Start fails (out of memory), descriptor stays with the caller |

The acquisition continues in every case; the session's own sample ring is fixed at create (`sample_capacity`, A1) and
reports overflow as dropped samples, as before.

## Runtime (unchanged in A3)

The acquisition path allocated nothing in the steady phase before A3 either (`*_no_capture` scenarios): the sample
ring, the serial read buffer and the frame reassembly buffer are fixed at create or start (A1, A2).
