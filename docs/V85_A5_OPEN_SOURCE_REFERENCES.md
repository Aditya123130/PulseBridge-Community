# V8.5 A5: open-source references

Eight pinned projects were read before the design was fixed. **No source code was copied and no dependency was added**,
so no new licence obligation arises. Reading a project does not qualify PulseBridge; the evidence for A5 is its own
tests and measurements. The files that were read are kept in the A5 evidence store with their addresses.

| Project, release, commit | Licence | What was read | Mechanism | Strength and limit | Decision |
|---|---|---|---|---|---|
| [HdrHistogram_c](https://github.com/HdrHistogram/HdrHistogram_c) 0.11.8 `8dcce8f6` | BSD-2-Clause or CC0-1.0 | `src/hdr_histogram.c`, `include/hdr/hdr_histogram.h`, `test/hdr_histogram_test.c` | Fixed memory and relative precision; refuses values outside its range; a separate call corrects for coordinated omission | Precise percentiles; tens of KiB for each histogram and a dependency | **Adapt** two ideas: refuse and count a bad duration, and keep raw and corrected results apart. Keep the power-of-two histogram |
| [google/benchmark](https://github.com/google/benchmark) v1.9.4 `eddb0241` | Apache-2.0 | `src/cycleclock.h`, `src/timers.cc`, `src/statistics.cc` | Repeated rounds; cycle counters for each architecture | Good method; a cycle counter needs a frequency and an invariant counter | **Adapt** calibration in rounds. **Reject** cycle counters for product times |
| [opentelemetry-cpp](https://github.com/open-telemetry/opentelemetry-cpp) v1.21.0 `b9cf499f` | Apache-2.0 | `batch_span_processor.cc` and its test, `histogram_aggregation.cc` | A bounded queue between producers and an exporter | The producer never waits; a full queue drops spans | **Reject** for records: a drop without a count breaks A5's first rule |
| [Aeron](https://github.com/aeron-io/aeron) 1.48.0 `d800d604` | Apache-2.0 | `aeron_loss_reporter.c`, `aeron_distinct_error_log.c`, `aeron_mpsc_rb.c` | Loss is recorded for each stream and session | Clear separation of inferred gaps and own drops; a different transport | **Adapt** accounting for each epoch; inferred gaps stay apart from host losses |
| [iceoryx](https://github.com/eclipse-iceoryx/iceoryx) v2.0.6 `69ec9781` | Apache-2.0 | `port_queue_policies.hpp`, `chunk_distributor.inl`, `chunk_queue_pusher.inl` | The policy is explicit: discard the oldest, or block the producer by waiting actively | The user can see what happens; both choices are wrong for this capture | **Adapt** the explicit policy table. **Reject** both policies |
| [libuv](https://github.com/libuv/libuv) v1.51.0 `5152db2c` | MIT | `src/unix/core.c`, `src/threadpool.c`, `test-threadpool-cancel.c` | Closing has two phases; the owner is freed after the callback | Prevents use after free; the engine's `join` before `destroy` gives the same | Learning only |
| [Perfetto](https://github.com/google/perfetto) v50.1 `2c4d2ffa` | Apache-2.0 | `trace_stats.proto`, `trace_buffer.cc` | A separate counter for each kind of loss | A reader can see why data is missing; large for this purpose | **Adapt** separate loss categories |
| [SQLite](https://sqlite.org) 3.50.1 `979a07af` | Public domain | `src/pager.c`, `src/os_unix.c` | The first error stays until the transaction ends | A later success cannot hide an error; the capture engines already do this | Learning only |

The full commit identifiers are in `references/PINS.tsv` of the evidence store.
