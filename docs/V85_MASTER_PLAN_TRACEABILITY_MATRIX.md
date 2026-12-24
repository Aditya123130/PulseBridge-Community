# V8.5 master plan traceability matrix

Maps each workstream (M01–M16) and phase (P0–P7) of the V8.5 master plan to source, tests,
commits and evidence. Kept current with the [implementation register](V85_IMPLEMENTATION_REGISTER.md);
where the two disagree, this matrix is newer.

Classifications:

- **Hosted-verified**: implemented, and the exact commit passed on GitHub-hosted runners.
- **Locally verified, provisional**: implemented and passing locally (WSL2 laptop) only.
- **Partially implemented** or **Not implemented**.
- **Rejected with evidence**: an optional optimization measured and not adopted.
- **Blocked**, or **Explicitly deferred**: deferred items need hardware or a dedicated host, and are never reported as passed.

Commits on `development/v8.5-low-latency-architecture`:

- b30ee26: native data plane, host-path fixes and Node 24 pins.
- 0cdd01f: test sequence wrap and deterministic worker differential. Hosted-verified, runs 50599804679 and 50599804720.
- Later commits are listed in the rows they change.

## Workstreams

| Req. | Requirement (plan) | Status | Source | Tests | Commit | Evidence | Remaining work |
|---|---|---|---|---|---|---|---|
| M01 | Baseline, inventory, stage profiles | Locally verified, provisional | `tools/hostpath_bench.py`, `tools/capture_benchmark.py` | V8.4 suite at base | b30ee26 | WSL2 baseline and stage profiles; formal host baseline deferred | Dedicated-host baseline (deferred, section 13 of the campaign) |
| M02 | Native ingress | Implemented in the standalone runtime; tested over pseudo-terminals only | `native/dataplane.cpp` (bounded native buffer ingestion per chunk); Python transport retained | `tests/test_dataplane_native.py` (split points, chunking, reconnect) | b30ee26 | Differential at 10,000 seeds | Native Linux transport: approved in the [native runtime ADR](V85_A0_NATIVE_RUNTIME_ADR.md). Stage A1 built the transport interface and a synthetic device, stage A2 the [serial transport](V85_A2_NATIVE_TRANSPORT_ARCHITECTURE.md). Physical devices: deferred |
| M03 | Incremental Protocol 3 parser | Hosted-verified | `native/dataplane.cpp`, `native/pb_dataplane.h` | Exhaustive split points, malformed corpus, resync, differential | b30ee26, 0cdd01f | Hosted g++/clang++ jobs at 0cdd01f | Coverage-guided fuzz harness (M14) |
| M04 | Endian-safe decoding, exact CRC | Hosted-verified | `native/dataplane.cpp` (scalar table CRC-16/CCITT-FALSE) | Known vectors, randomized CRC differential, truncated input | b30ee26 | Hosted; SIMD not attempted (CRC is not a measured cost) | ARM64 parity on hosted ARM64 (M14 matrix) |
| M05 | Allocation control | Locally verified, provisional | Reusable frame buffer, no per-event heap allocation in the data plane | ASan/UBSan with planted control | b30ee26 | Sanitizer logs | Allocations/event and bytes copied/event in the performance report |
| M06 | Bounded queues, topology | Hosted-verified (single owner thread; existing bounded queues) | `pi/dataplane_selection.py`, `pi/session.py` | Selection, fallback, worker differential | b30ee26, 0cdd01f | No thread added to the data plane, so no SPSC ring | Capture queue semantics: M08 |
| M07 | Native analysis | Hosted-verified | `native/dataplane.cpp` (windows, half-even 128-bit ratio) | Python/C++ replay differential, exact integers | b30ee26 | Hosted | — |
| M08 | Capture wake scheduling: per-event, batch, timeout, adaptive | Locally verified, provisional | `native/capture_engine.cpp`, `native/pb_capture.h` (additive `pb_engine_set_wake`, `pb_engine_wake_stats`; ABI 2 unchanged), `pi/capture.py`, `pi/capture_models.py`, `pi/_capture_native.py` | `tests/test_capture_wake_policy.py` (both engines, real clock); C++ fault program scenarios `wake_policies` and `concurrent_use_with_wake_policies`; 8 planted wake controls | b2e873e | [Bottleneck analysis](V85_CAPTURE_BOTTLENECK_ANALYSIS.md): native loss 9.2 % → 4.9–6.5 %, wakes per record 1.0 → 0.13–0.53; hosted native-capture and sanitizer jobs pass at b2e873e | Owner chose option B in stage A0 (0c4dcbf): Python defaults to `batch` (64 records, 10 ms), native stays `immediate`; on 2026-12-24 the owner made `batch:16` the default of both ([A4 closure](V85_A4_CLOSURE_REPORT.md)). V85-D21, a test race, is closed |
| M09 | Capture writer: coalescing, buffer reuse, notification reduction | Locally verified, provisional (notification reduction); coalescing and buffer reuse already present | as M08 | as M08 | b2e873e | Producer native call 53.3 → 5.7 µs under batching; Python fallback still 15.3 % (upper bound 17.6 %) under its best policy | Stage A0 confirmatory run at 67c455f: Python loss bound 14.79 % (limit 15 %), a provisional exploratory pass; three earlier runs failed and one was invalid ([findings](V85_A0_O2_D18_FINDINGS.md)). The 10 % preferred target is not met. Formal result deferred |
| M10 | ABI, Python integration, bulk boundary | Implemented | `pi/_dataplane_native.py` (one fused call per chunk); capture ABI 2 with additive, size-checked functions (wake, stage timing); library checked for truncation, ABI version and struct sizes before use, with a reported fallback reason. GIL held only for short locked calls, released for start/join/destroy; the writer never needs the GIL (`docs/CAPTURE.md`, Threads and states). Bulk capture offer rejected after measurement (`docs/V85_CAPTURE_BOTTLENECK_ANALYSIS.md` §7) | ABI layout and symbol tests; fallback tests; concurrent producers/status/stop, dropped handle, fork, interpreter exit under all wake policies | b30ee26, e824578 | `m10/call_floor.txt`, `m10/marshal_bench.txt`: ctypes call 0.15–0.52 µs, re-packing saves about 1 µs of 117.5 µs per event | None for V8.5. No ABI version change was needed |
| M11 | Stage timestamps T0–T5, instrumentation overhead | Implemented in stage A5 ([contract](V85_A5_RUNTIME_CONTRACT.md)); the rest of this row describes the state before it | Capture stage timing on both engines: admission → taken (queue wait), → written, → flushed, and fsync time, as log2 histograms with bounded percentiles; unavailable is `None`, never zero (`docs/CAPTURE.md`). Additive native exports `pb_engine_set_timing`, `pb_engine_stage_stats` (ABI 2 unchanged) | `test_capture_stage_timing.py`; 5 planted controls; ASan/UBSan and TSan contract | e824578 | Overhead on vs off (loopback, 16 runs each): native CPU/event −0.0%, Python +1.6%, both within run-to-run range (`m11/overhead`). Interleaved host-path ablation at b9a3b6f: Python-capture p99 about +7 % with timing on, native no effect (`perf-final/stage-timing`; V85-D18) | Transport T0–T5 (request written, received, classified, admitted) already exist per exchange as `write_us`/`wait_us`/`host_us`/`analysis_us`; joining them to capture stages per record is not done |
| M12 | Overload and recovery policy | Implemented | Policy per queue: SDK handoff drops newest and counts; capture rejects and ends; replay blocks. Per-workload capacities, ownership and resource budget in `docs/V85_OVERLOAD_AND_RESOURCE_POLICY.md` | `test_overload_policy.py` (both engines × three wake policies, handoff and capture saturated together); capture contract (ENOSPC, slow and stalled writer, cancel, allocation failure, interpreter exit) under all three wake policies | 40e2a05 | Local full suite 1,305 OK at 40e2a05 | Power loss deferred (hardware); Python engine heap is not bounded by `max_pending_bytes` (documented) |
| M13 | Performance workspace, Studio label | Implemented | `pi/static/studio.{html,js,css}`, `pi/studio_broker.py` | `tests/browser/studio.py`, `test_studio_broker` | 2b8bbef | [Frontend evidence](V85_FRONTEND_EVIDENCE_REPORT.md) | Version identity is 8.5.0.dev1 since aad66d9. No recorded benchmark results in Studio |
| M14 | Verification engineering | Hosted-qualified at candidate 13ec681 | `tools/dataplane_checks.py`, `tools/capture_engine_checks.py`, `tools/capture_queue_model.py`, `native/fuzz/dataplane_fuzz.cpp`, `tools/capture_compatibility.py`, `tests/capture_native_fixture.py` | 1,315-test suite on 3.10–3.14; ASan/UBSan and TSan with planted controls; 71 capture and 11 data plane planted defects; differential (3,000 seeds per push, 10,000 in qualification); libFuzzer against an independent reference; queue invariant model with 5 mutations; V8.4 ↔ V8.5 capture compatibility | b30ee26, 0cdd01f, ddf9d39, 2b95e38, b9a3b6f, 13ec681 | Hosted b9a3b6f (runs 50626053592, 50626053671): every job passed, 71/71 and 11/11 defects detected, 15 min fuzzing (5,932,772 executions), 98 % Python coverage, 653/665 native lines. [Verification report](V85_VERIFICATION_REPORT.md), [hosted CI report](V85_HOSTED_CI_REPORT.md) | None for V8.5 beyond deferred items: independent external review, E2/E3. Qualification of 13ec681 (runs 50637486961, 50637490188, 50637485125) passed: 10,000 seeds, 8.3.0 compatibility, E1 on both engines, ARM64, five firmware profiles ([hosted CI report](V85_HOSTED_CI_REPORT.md#qualification-of-candidate-13ec681)) |
| M15 | Research, workloads, hypothesis | Implemented (provisional host) | `tools/workload_study.py`, `docs/V85_RESEARCH_REPORT.md`, `docs/V85_ABLATION_STUDY.md` | 7 workloads incl. overload and labelled synthetic market; pre-registered H1–H4; Williams order; paired bootstrap CIs; `tests/test_workload_study.py` | ca6ee95 (registration) | 448 runs on WSL2: native H1–H4 hold; Python H1 fails (burst, D13); default unchanged | Dedicated-host repetition (deferred) |
| M16 | Delivery, docs, distribution | Implemented; provenance not run | Node 24 action pins; `setup.py` builds both native libraries; `software-qualification.yml` builds, inspects and installs wheels and the sdist | Wheel inspection and installed-capture checks on x86_64 and aarch64 | b30ee26, 2b2ea5c, 13ec681 | [Distribution manifest](V85_DISTRIBUTION_MANIFEST.md): six files with SHA-256 from run 50637486961; 0 Node 20 annotations at 13ec681; Apache-2.0 detected by the GitHub API and in the wheel metadata. [Wiki proposals](V85_WIKI_PROPOSALS.md), not published | The recorded files come from 13ec681 and are named 8.4.0. The version is 8.5.0.dev1 since aad66d9, so files and provenance must be rebuilt for a release candidate. No PyPI upload |

## Phases

| Phase | Scope | Status |
|---|---|---|
| P0 | M01 audit, profiles, budgets | Locally verified; superseded by the implementation authorization |
| P1 | M02–M05 | M03–M05 hosted-verified; M02: native serial transport added in stage A2 |
| P2 | M06–M07 | Hosted-verified |
| P3 | M08–M09 | Hosted CI pass at c00667c (runs 50614831634, 50614831588). Performance figures are this-host screens; formal performance on a dedicated host is deferred |
| P4 | M10–M12 | M10, M12 implemented; M11 partial (per-record join of transport and capture timestamps) |
| P5 | M13, workloads, docs | M13 implemented (2b8bbef); M15 study run and reported |
| P6 | M14–M15 | M14 hosted-qualified at 13ec681; M15 implemented. Open: V85-D13 (Low, research harness) and V85-D22 (Python-capture p50, accepted by the owner, finally on 2026-12-24). V85-D18 (p99) showed no regression when re-measured in A0 |
| P7 | M16, hosted qualification, release decision | Hosted qualification passed at 13ec681. Superseded by the revised plan: 13ec681 is a checkpoint, not the release candidate ([go/no-go report](V85_FINAL_GO_NO_GO_REPORT.md)) |

## Revised campaign: stages A0 to A9

The owner expanded V8.5 into a native-first campaign. M01 to M16 remain accounted for in the table
above, and each stage builds on them.

| Stage | Scope | Builds on | Status |
|---|---|---|---|
| A0 | Baseline, regressions, architecture | M01 to M16 | Closed: PASS, provisional performance ([reconciliation](V85_A0_FINAL_GATE_RECONCILIATION.md)) |
| A1 | Standalone C++20 runtime and CLI | M03, M04, M07, M08, M12 | Closed: accepted by the owner ([decision](V85_A1_FINAL_GATE_DECISION.md), [traceability](V85_A1_MASTER_PLAN_TRACEABILITY.md)) |
| A2 | Native serial ingress | M02 | Implemented; at its acceptance gate ([decision](V85_A2_FINAL_GATE_DECISION.md), [traceability](V85_A2_MASTER_PLAN_TRACEABILITY.md)) |
| A3 | Buffers, pools, queues | M05, M06 | Not started |
| A4 | Capture performance | M08, M09 | Work complete; limitations accepted by the owner; GO if hosted CI is green ([closure report](V85_A4_CLOSURE_REPORT.md)). Plan amendment of 2026-12-24: the 30 % CPU limit covers `batch:16`, `batch:64` and `colocated`; `immediate` is a documented exception |
| A5 | T0 to T5 timing, overload, E1 | M11, M12 | Implemented and verified locally; hosted CI and owner decision pending ([closure](V85_A5_CLOSURE_REPORT.md), [traceability](V85_A5_REQUIREMENTS_TRACEABILITY.csv)) |
| A6 | SDK, CLI, distribution | M10, M16 | Not started |
| A7 | Studio | M13 | Not started |
| A8 | Full qualification | M14, M15 | Not started |
| A9 | Release decision | M16 | Not started |

## Deferred (never reported as passed)

Physical ESP32 and Raspberry Pi tests, dedicated-host formal performance, E2 (6 h) and E3 (24 h)
endurance for both capture engines, physical power-loss tests and independent review. Hosted ARM64
is not a Raspberry Pi, a hosted firmware compile is not an ESP32 test, and WSL2 measurements are
not formal results.
