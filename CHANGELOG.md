# Changelog

Published releases are marked **published**, with their tag. Other entries are
unpublished candidates or corrective work folded into a later release. See
[release history](docs/RELEASES.md) for each version's qualification level.

## 8.5.0.dev1 — Unpublished V8.5 development campaign

- Fix a client that could hang after Ctrl-C, with both engines. Python can deliver Ctrl-C between
  taking a lock and the code that releases it; the lock then stayed taken and a later call or `close()`
  waited forever. A session's locks, events and threads now close those moments. What remains is in
  [the engine's document](docs/V85_A6_PYTHON_NATIVE_ENGINE.md#threads-ctrl-c-and-processes).
- Add `Session::close(timeout)` to the C++ SDK: cancel and wait, from any thread and at any moment,
  so that a session used by several threads has a safe way to end. No change of the C ABI.
- Add timing, loss and progress reports (stage A5). A capture handle has `progress()`: records
  refused, written, flushed and durable, the queue's high water, the age of the oldest record and
  the time under pressure. A `Client` diagnosis has stage latencies, connection epochs and the
  count of samples refused after close. In C: `pb_engine_progress` and `pb_rt_observe`; the
  runtime's summary has the key `observation`. Every Ctrl-C during a recording command now asks for
  a stop instead of interrupting the SDK, which could leave a lock taken and hang; SIGTERM still ends
  the process at once and leaves a recoverable file. Otherwise all additions; no default, overload policy, file
  format, protocol, structure or ABI version changes. See the
  [runtime contract](docs/V85_A5_RUNTIME_CONTRACT.md).
- **Default changed:** both capture engines, the C interface and `pulsebridge-runtime` now wake the
  writer for batches of 16 records (budget 2 ms native, 10 ms Python). V8.4 did so for every
  record; `wake_policy='immediate'`, `--wake immediate` or `PB_WAKE_IMMEDIATE` keeps that. Explicit
  policies, file format, structures and symbols are unchanged. This replaces the per-engine defaults
  described further down. See [CAPTURE.md](docs/CAPTURE.md#writer-wake-policy-and-stage-timing-v85).
- Fix recovery and replay on Windows, which refused almost every unchanged capture that had been
  open for a tenth of a second or more with "source changed during validation". No data was altered.
- Fix flushing under the `batch` and `adaptive` capture policies in both engines: a flush
  deadline that passed while a batch was waiting flushed only its first record. It now
  flushes the whole batch. No API, default or format change.
- Fix memory growth in a process that opens and closes clients: the native data plane of a
  closed client was kept until Python's garbage collector ran, which is rare. It is now
  freed when the client is released. No API, default or format change.
- Fix two causes of memory growth in a process that repeats captures or connections: the
  native engine returns its capture buffers to the system when a capture ends, and an
  opened client no longer leaves a named logger behind. No API, default or format change.
- The native capture engine computes its SHA-256 chain with the x86 SHA instructions
  when the CPU has them, checked at run time. Digests, capture format and API are
  unchanged; other CPUs, including ARM64, keep the portable code.
- Development identity for the revised V8.5 native-first campaign (stages A0–A9).
  Not published. Commit `13ec681` remains the qualified checkpoint of the original
  M01–M16 campaign; `8.5.0rc1` is reserved for the completed revised candidate.
- Capture writer wake defaults are per engine (owner decision O2, option B). The Python
  engine now batches by default (`batch`, 64 records, 10 ms budget capped at the flush
  interval); the native engine keeps `immediate`. Unset `CaptureConfig` wake fields are
  `None` until a handle resolves them; explicit values are unchanged. File format,
  ordering and accounting are unchanged. `tools/capture_benchmark.py --wake` defaults to
  `default` (each engine's default).
- Add a standalone native runtime (stage A1): a C++20 library and program that run one
  acquisition session without Python, behind a new C ABI (`pb_rt_*`, version 1). Built with
  `python native/build.py --runtime --out DIR`. No package contains it, and no existing API,
  default, format or ABI changes. See the [guide](docs/V85_A1_STANDALONE_RUNTIME_GUIDE.md).
- Add a serial port to the standalone runtime (stage A2): `pulsebridge-runtime --port`, or
  `PB_RT_TRANSPORT_SERIAL` in C. Linux only, Protocol 3 in binary at 460800 or 921600 baud,
  tested over pseudo-terminals and not on hardware. It does not reconnect. The Python
  transport stays the default and is unchanged. `native/build.py --device` builds a software
  device for trials. See the [serial guide](docs/V85_A2_NATIVE_SERIAL_USER_GUIDE.md).
- `pulsebridge-runtime`: a signal now ends a session that is still starting, and `--samples`
  prints the samples of a slow session at once instead of in blocks.

## 8.4.0 — published 2026-12-18 (`v8.4.0-community`): hosted-qualified software release

- Hosted-qualified software release. Software qualification passed on GitHub-hosted
  runners: Python 3.10-3.14 suites, g++ and clang++ builds, ASan/UBSan/TSan, 58 planted
  defects, 10,000 differential seeds, V8.3/V8.4 file compatibility, x86-64 and ARM64
  wheels, browser tests, ESP32 compilation and the one-hour endurance run (E1).
  Dedicated-host performance acceptance (throughput loss <= 15%, CPU overhead <= 30%), 6-hour and 24-hour endurance, physical ESP32/Raspberry Pi and power-loss qualification, and independent review are deferred to the consolidated campaign after V8.6; they have not passed. It is not production-qualified, hardware-certified or formally
  performance-qualified. See [status](docs/V84_STATUS.md).
- Stage release artifacts per architecture before attesting them, with checks for
  duplicates, missing files, platform tags, versions, checksums and attestation subjects,
  and verify every attestation on the hosted runner.
- Fix an exported `PULSEBRIDGE_BUILD_NATIVE` build switch making every command fail with
  `invalid_configuration`.
- Pin every GitHub Action to a full commit SHA and stop persisting the checkout token.
- Add a manual software qualification workflow that checks the commit it runs, records
  its environment and keeps its evidence with checksums.
- Configure portable manylinux_2_28 native wheels for x86-64 and ARM64, checked by
  `tools/wheel_check.py`. Built and checked on hosted x86-64 and ARM64 runners.
- Add `tools/endurance_criteria.py` for the endurance RSS criteria.
- Add an optional native capture engine (C++20, Linux) behind the existing capture API,
  with `engine="auto" | "python" | "native"`, `capture_engines()`, `capture record --engine`
  and `capture engines`. The Python engine remains the reference and the fallback.
  Provisional: see [status](docs/V84_STATUS.md).
- Build the native engine with Clang-based toolchains, including for ARM64 and for older
  C libraries. ARM64 is tested on hosted ARM64 runners, not on a Raspberry Pi.
- Reduce the Python work for each captured sample.
- Fix `capture record` without `--samples` reporting its planned end as `capture_incomplete`.
- Fix `capture record` reporting a slow but successful writer finish as a failure.
- Fix the status of a capture cancelled after its footer was written, usually during a disk
  sync. It said `cancelled` although the file was complete and nothing was discarded; it now
  says `complete`. V8.3 has the same fault.
- Fix a cancel after a stop that timed out relabelling a capture whose footer was already
  decided. It said `cancelled` although nothing was discarded; it now says `incomplete`, as
  the footer does. A cancel before the footer still discards queued records, and an error
  after it still fails the capture. Both engines.
- Fix the Python engine reporting a timeout when a wait ended just after the writer had
  finished, while its thread was still returning. A complete capture could carry
  `shutdown_error="cleanup_timeout"`. V8.3 has the same fault.
- The capture benchmark runs the arms in a balanced order with a warm-up run per arm, and
  reports each arm's loss by its position. The acceptance statistic and limits are unchanged.
- Keep the capture file buffer at 8 KiB on Python 3.14, whose larger default delayed
  writes and changed which step reported an error.
- Remove the unused output file when a capture writer thread cannot start, so a retry can succeed.
- Preserve Protocol 3, public SDK/CLI contracts, capture format and strict readers.
- Reduce selected repeated sizing, validation and immutable diagnostic projection work.
- Integrate the immutable sample snapshot handoff (E1) between application handoff and capture.
- Controlled performance acceptance and extended endurance remain deferred; see
  [version-specific status](docs/V84_STATUS.md).

## 8.4.0.dev1 — unpublished integration candidate (superseded by 8.4.0)

- Integrates the locally correctness-qualified immutable-snapshot experiment in an isolated candidate.
- Synchronizes documentation and package identity; controlled performance and fresh hosted qualification remain pending.
- No publication, production promotion or physical hardware qualification is claimed.

## 8.3.0 — published 2026-12-03 (`v8.3.0-community`)

- Add immutable observability and bounded structured events.
- Add decoded capture validation/recovery, logical replay, seeded supported faults and diagnostics.
- Add population-aware comparison, integrity-verifiable JSON evidence and explicit selected export.
- Extend the existing CLI and authenticated loopback Studio.
- Correct cleanup ownership, raw descriptor retirement and source-fixture packaging.
- Hosted ARM64 (Python 3.12) and five-profile firmware compilation evidence applies to its exact source tree only. Physical hardware remains separately scoped.
- No physical latency improvement, power-loss durability, LTS or Community 2.0 qualification is claimed.

## 8.2.0 — published 2026-12-03 (`v8.2.0-community`)

- Add a synchronous public Python SDK over the existing acquisition engine.
- Support serial, explicit PTY simulation and trusted custom byte transports.
- Add immutable models, bounded sample handoff and observable overflow.
- Add typed configuration precedence, JSON CLI discovery/configuration and installed examples.
- Correct resolved local-link containment in the maintained repository checker.
- Hosted ARM64 CPython 3.12 is software-qualified; physical hardware and other ARM64 Python minors remain deferred.

## 8.1.0 — published 2026-11-28 (`v8.1.0-community`)

- Restore standalone Community benchmark tools and bounded raw trace recording.
- Add installable package and explicit hardware/simulator CLI.
- Correct resource cleanup, simulator contract and snapshot isolation.
- Label rolling versus full-run statistics; preserve Protocol 3 wire compatibility.

## 8.0.1 — unpublished; corrective changes included in 8.1.0

- Preserve the incomplete original tag and prepare complete source artifacts.
- Correct software version/banner metadata and historical validation wording.
- Corrective scope is not a separately published or independently built release.

## Unreleased notes between 8.0.0 and 8.1.0 (historical)

- Documentation and source tree are aligned with the focused Community Edition.
- Added the complete public ESP32 firmware, Linux/Raspberry Pi host code, tests, tools, USB setup guidance, and GitHub Actions verification.
- Historical Community verification results are retained with their source identities; this note is not a live `main` CI assertion.
- The archived 2026-11-05 run supports functional physical validation; power-qualified performance and validation of this new candidate remain pending.

## 8.0.0 — published 2026-11-05 (`v8.0.0-community`)

- Initial public Community Edition release record.
- Curated a focused USB-serial research toolkit from PulseBridge V8.
- Excluded trading, hosted AI, rollback, historical and generated materials from the focused public scope.
- Added public-facing review documentation and release audit.
- No functional improvements or performance gains were claimed.

> **Release-history note:** the `v8.0.0-community` tag was created before the complete public source tree and subsequent documentation-alignment commits were added to the repository. The tag is intentionally left unchanged to preserve immutable release history. Use an explicitly identified published release or reviewed source revision; later releases do not move that historical tag.
