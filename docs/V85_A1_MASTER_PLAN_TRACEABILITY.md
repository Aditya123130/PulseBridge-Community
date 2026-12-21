# V8.5 stage A1: master plan traceability

Maps the plan's text for stage A1 and the owner's instruction to evidence. The whole campaign is in
the [traceability matrix](V85_MASTER_PLAN_TRACEABILITY_MATRIX.md).

## Plan, stage A1

| Plan text | Status | Evidence |
|---|---|---|
| C++20 library and CLI independent of Python | PASS | [Architecture](V85_A1_RUNTIME_ARCHITECTURE.md); `test_library_and_program_depend_on_the_c_library_only` |
| Created, running, stopping, finalizing, terminal | PASS | [Lifecycle](V85_A1_RUNTIME_LIFECYCLE_SPEC.md); `test_events_show_the_transitions_in_order` |
| Bounded control channel | PASS | `stop_token.h`: one flag and one `eventfd`, no queue |
| RAII ownership | PASS | Ownership table; each start step made to fail; ASan with leak detection |
| Error taxonomy | PASS | 12 reasons, 14 events, errno codes; `test_every_code_has_one_name` |
| Capability negotiation | PASS | `required_capabilities`; C consumer |
| D09 to D11 terminal decision | PASS | Rule L9: model, checks "blocked disk" and "stop wins after the capture started" |
| Explicit native selection | PASS | `pi/` unchanged |
| Runs on clean supported Linux without Python | PASS | Hosted job: `ubuntu:24.04` container, no Python, no network, x86-64 and ARM64 |
| Deterministic lifecycle tests: concurrent stop and cancel, timeout, destruction, failure | PASS | `runtime_check.cpp`, `runtime_consumer.c`, model |
| No exception crosses the C ABI | PASS | `noexcept` everywhere; every allocation made to fail; planted defect `exception_crosses_abi` found |
| State transition table | Delivered | Lifecycle document |
| Build graph, dependency inspection | Delivered | Architecture document; `readelf` output in the hosted evidence |
| Lifecycle model and tests | Delivered | `tools/runtime_lifecycle_model.py` |

## M01 to M16

| Module | Effect of stage A1 |
|---|---|
| M02 Native ingress | Transport interface and synthetic device. Serial port: [added in A2](V85_A2_MASTER_PLAN_TRACEABILITY.md) |
| M03, M04, M07 Data plane | Reused unchanged; differential tests now also cover the runtime |
| M05 Allocation control | None after start without a capture; finding A1-04 with one: A3 |
| M06 Queues, topology | The approved fused topology: one acquisition thread, bounded queues |
| M08, M09 Capture engine | Reused unchanged. D22: A4 |
| M10 ABI | New C ABI, version 1. Existing ABIs unchanged |
| M11 Timing | Five timestamps per sample, bounded histograms. Join with capture stages: A5 |
| M12 Overload policy | Same policies as the SDK: host queue drops the newest and counts, capture ends |
| M14 Verification | 34 tests, model, 31 planted defects, three sanitizer controls |
| M15 Workloads | Four workloads of the study as native producers. D13 stays open |
| M16 Delivery | Not packaged: A6 |
| M01, M13 | Not affected |

## Open obligations

| Item | Stage |
|---|---|
| V85-D13, burst timing in the study's harness | Open; decide when the study moves to the native producer |
| V85-D22, median latency of batching | A4 |
| A1-04, allocations with a capture | A3 |
| Signals during start on a real port | Done in A2 |
| Dedicated-host performance, E1 of the runtime, E2, E3, hardware, power loss, independent review | Deferred |
