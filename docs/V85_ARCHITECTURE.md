# V8.5 native data plane: architecture decision record

Status: development, not released. Branch `development/v8.5-low-latency-architecture`
from `main` at 4898118. Evidence produced on the development laptop under WSL is
**provisional**; evidence from GitHub-hosted runners is **hosted-verified**; dedicated-host
performance, physical ESP32/Raspberry Pi runs, E2/E3 endurance and physical power loss are
**deferred** and are not claimed here.

## ADR-1: a second native library, not a change to the capture ABI

The data plane is `libpulsebridge_dataplane.so` with its own C ABI (`native/pb_dataplane.h`,
`PB_DP_ABI_VERSION 1`). The capture engine (`pb_capture.h`, ABI 2) and its build command are
unchanged, so V8.4 capture files, readers and the capture qualification evidence are unaffected.
`native/exports.map` already exports `pb_*`. Both libraries are C++20, built by `native/build.py`
with the V8.4 warning set (`-Werror`); the data plane adds `-ffp-contract=off -fno-fast-math` so
that no multiply-add is fused and results stay bit-identical to Python.

## ADR-2: Python stays the oracle and the fallback

The Python path (`protocol.BinaryFrames`, the identity checks in `SerialWorker.exchange`,
`engine.Analyzer`) is not modified. The native path reproduces it exactly, and the
differential tests hold it to that:

| Python reference | Native equivalent | Equality checked |
|---|---|---|
| `BinaryFrames.feed` | `pb_dp_feed_binary` scan loop | frames, error kinds, counts and first-occurrence order, residual tail |
| `binascii.crc_hqx(x, 0xFFFF)` | `crc16` (table, `constexpr` vectors) | vectors and 2,000 random inputs |
| identity loop in `exchange()` | event codes 1–4 replayed in order | every `State.error`, observation counter, gap, reset, boot and sequence |
| `RingWindow` / `Analyzer.process` | `Window` / `analyze` | every field bit for bit, including `-0.0`; analysis after scoring |
| `int / int` (correctly rounded) | `ratio()` (128-bit, half-even, sticky bit) | 20,000+ random and edge cases |

Rejected frames still produce exactly the Python messages because the host replays them from
event codes; the native side never formats text.

## ADR-3: one fused call per chunk, Python owns the identity state

`exchange()` passes the chunk and the expected nonce, request id, handshake boot, current
boot and sequence. One `PyDLL` call (GIL kept: the work is a few microseconds) reassembles
frames, checks CRC and fields, applies the identity rules, scores the first accepted frame,
appends it to its window and returns one fixed `pb_dp_result`. Python reads it with a single
`struct.unpack_from`, replays side effects in Python order and builds the same row
(key order included). The native buffer is reset at the three places the Python parser is
recreated (negotiation, timeout recovery, reconnect).

Stage timestamps (`parse_end`, `analysis_start`, `analysis_end`) are taken natively with
`CLOCK_MONOTONIC`, the clock behind `time.perf_counter_ns` on Linux.

## ADR-4: selection before start, never during a session

`--data-plane auto|python|native` (SDK/`RunConfig.data_plane`, default `auto`). The choice
is made once when the worker is constructed (`pi/dataplane_selection.py`). `native` fails
with a configuration error if the library is unavailable; `auto` falls back to Python and
records a finite reason in `State.data_plane_fallback`:

| Reason | When |
|---|---|
| `unsupported_platform`, `not_installed`, `load_failed`, `incompatible` | the library cannot be used (as for the capture engine) |
| `unsupported_protocol` | legacy protocols 1 and 2 |
| `ascii_profile` | the `compat` profile (ASCII lines) |
| `supplied_analyzer` | the caller passed its own `Analyzer` object to `SerialWorker`; it is used as is |
| `custom_analyzer` | an `Analyzer` subclass, or `Analyzer.process` replaced (fault injection, tests) |

The CLI builds and validates its `Analyzer` first (history errors keep their V8.4 message) and
lets the worker adopt it by setting `args.adopt_analyzer = True`; the four-argument
`SerialWorker(state, args, stop, analyzer)` constructor is unchanged. The SDK client lets the
worker build its own. A running session never switches.

## ADR-5: analysis windows live natively

`NativeAnalyzer` keeps the six 128-value windows in the library and exposes the attributes
the rest of the program uses: `windows` (views with cached lengths offering the `RingWindow`
interface: `len`, iteration, indexing, `values`, `append`, `statistics`), `source`,
`threshold`, `process()` and `save()` (Python CSV format, byte-identical). History is imported
by the Python `Analyzer` and copied in, so validation and messages are unchanged.

## Verification so far (provisional, local WSL2)

* `tests/test_dataplane_native.py`: 22 tests. Chunk-level differential over random streams
  covering stale requests, other boots, duplicates, out-of-order and wrap-boundary sequences
  (2^31 - 1, 2^31, 2^31 + 7), CRC/field rejections, oversized chunks, trailing `P`, prefilled
  windows at every readiness boundary; worker-level differential running the real
  `exchange()` for both data planes; exact `|z| == threshold` and `std == 0.0001` boundaries;
  every refusal path (load failure, incompatible library, unsupported platform, create,
  analyze and feed errors, out-of-range windows, non-canonical boot ids). Passed at 3,000 seeds.
  Without a library in `pi/` the module builds one (as the capture tests do), so CI that
  requires native code cannot skip it.
* `tools/dataplane_checks.py --only sanitizers`: ASan+UBSan build, a positive control that must
  report a planted heap overflow (it does, at `pb_dp_window_values`), then the tests at 300
  seeds with the runtimes preloaded: clean.
* `tools/dataplane_checks.py --only defects`: 11 planted defects in `dataplane.cpp`; all 11
  detected. Survivors of the first campaign (5) exposed test gaps that were then closed.
  TSan is not applied: a plane is owned by one worker thread and shares no state.
* Full suite with the native data plane selected by `auto`: 1,076 tests OK (coverage run at 1,072 tests:
  lines 98.14 %, branches 95.04 %, protocol 100 %; gates 98 / 95 / 95).
* Wheels: a platform wheel must carry both libraries; `tools/wheel_check.py` applies the
  glibc-floor, needed-library, export and ABI checks to each.

Hosted results are recorded separately as hosted-verified; dedicated-host performance,
physical ESP32/Pi runs and endurance remain deferred.
