# V8.5 stage A3: baseline and scope reconciliation

## Baseline

| Item | Value |
|---|---|
| Branch | `development/v8.5-low-latency-architecture` |
| A2 qualified source | `0101ee19fe633ec6be3ee6721d4a1deadea69162` |
| A2 documentation commit, A3 base | `9e5db91fa13013da2d4d8775619d8011e18ab8c9` (= `origin` at the start of A3) |
| Change of `9e5db91` against `0101ee1` | Files under `docs/` only: no functional change (`git diff --name-only 0101ee1 9e5db91`) |
| Hosted runs of `9e5db91` | 50964395997 and 50964391005: success |
| Hosted runs of `0101ee1` | 50958273641, 50958273688, 50958286715, 50958290834: success |
| Earlier failed hosted runs | Kept and unchanged, with their corrections (`e10ae26`, `8a3d456`, `6da1a19`); see the A2 hosted CI report |
| Working tree at the start | Clean; Git object check (`fsck`) clean after the WSL restart of 05:16 UTC |
| A2 gate and manifest | Reviewed: A2-F1 (CPU of `immediate`) open, owned by A4; A2-T11 and A2-T12 open; A1-04 assigned to A3 |

## Owner decision taken over

A2 is accepted conditionally and is not performance-qualified: **A2-F1 stays open, assigned to A4, with its budget
unchanged.** A3 does not change the wake policy or batching.

## Scope: prompt and roadmap

The A3 prompt and the roadmap's stage A3 ("Memory and concurrency", revised plan p. 7) agree on bounded memory,
explicit ownership, exhaustion handling and sanitizers. They differ in four places:

| Roadmap item | Prompt | Reconciliation |
|---|---|---|
| Bounded buffer leases, size classes where useful, generation checks | Preallocation, fixed-capacity queues; **no custom allocator** | The measured problem needs neither leases nor size classes ([architecture](V85_A3_ALLOCATION_ARCHITECTURE.md)). The roadmap allows rejecting pools "if evidence is worse"; they are rejected as unnecessary, which is reported here as a scope difference, not hidden |
| Compare fused execution, mutex queues and SPSC "only where topology proves it" | No unnecessary lock-free code | A **topology argument with measurements** is given in the [performance results](V85_A3_PERFORMANCE_RESULTS.md): the queue is one producer, one consumer, batch swap under one mutex; no SPSC ring or fused writer was built |
| Native rolling analytics: numeric differential, precision and reset | Numeric and serialization equivalence | A3 does not change the data plane. The existing differential of the native analytics against the Python oracle (`tests/test_dataplane_native.py`) is part of the A3 regression run; the capture serialization equivalence is covered by the engine differential tests |
| Evidence: ownership map, memory budget, topology benchmark, numeric differential, stress | 21 named documents | Ownership map and budget are in the architecture and memory-bound documents; stress in the exhaustion results |

The prompt's additions, A2-T11 and A2-T12 as separate investigations and a storage inventory, are not in the roadmap
and are done as asked.

## Not in A3

A4 (wake policy, A2-F1, V85-D22) and A8 (V85-D13) are not touched. Endurance E1, dedicated-host performance, physical
devices, power loss and independent review stay deferred.
