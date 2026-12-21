# V8.5 stage A2: negative control report

A planted defect is one wrong change in a copy of the source. The tests must find it. An unchanged
copy must pass, otherwise the results count for nothing.

## Result

| Set | Detected | Unchanged copy |
|---|---|---|
| Stage A1, unchanged | 31 of 31 | Passes |
| Stage A2, serial transport | 29 of 29 | Passes |
| Sanitizer controls: address, undefined, thread | 3 of 3 reported | — |

One of the 29, `write_not_woken_by_stop`, is found because the test does not end in time. That is what
the defect does.

Reproduce with `python tools/runtime_checks.py --only serial-defects`.

## Coverage of the owner's list

| Required | Planted defects |
|---|---|
| Partial reads | `partial_reads_forgotten`, `partial_write_lost` |
| Dropped bytes | `last_byte_dropped` |
| Duplicated bytes | `last_byte_doubled` |
| Frame boundaries | `one_read_is_one_frame` |
| CRC | `crc_not_checked`, `acknowledgement_crc_ignored` |
| Resynchronisation | `bad_frame_skipped_whole`, `frames_kept_after_timeout` |
| Descriptor leaks | `descriptor_leaked` |
| Cancellation wake-up | `read_not_woken_by_stop`, `write_not_woken_by_stop`, `recovery_not_woken_by_stop` |
| Terminal accounting | `hangup_ends_normally`, `old_sequence_accepted` |
| Error classification | `hangup_is_a_timeout`, `interrupted_read_is_fatal`, `read_error_retried`, `empty_reads_unbounded`, `busy_port_misnamed`, `refused_settings_ignored` |
| Session rules | `no_wait_for_old_session`, `session_never_renewed`, `renewed_with_old_nonce`, `any_board_accepted` |
| Port and labels | `port_not_locked`, `terminal_not_raw`, `session_rate_not_set`, `fixture_called_physical` |

## What the controls found

| Finding | Action |
|---|---|
| The first run was invalid: the unchanged copy exceeded a time limit on the busy machine | Kept as `tools-1`. The tests now run in four groups at once |
| `renewed_with_old_nonce` survived | The device now counts reused nonces, and the test requires none |
| `any_character_device` survived | It was no defect: `isatty` repeated what `tcgetattr` already checks. The redundant line was removed from the product, and with it this control |
| `hangup_ends_normally` did not apply, because its text occurred twice | The site is now unique |

Three planted defects therefore changed the tests or the code. None was dropped to get a full score.
