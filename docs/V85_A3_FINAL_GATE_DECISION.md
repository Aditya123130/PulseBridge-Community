# V8.5 stage A3: gate decision

**Stage A3 meets its implementation and verification criteria. It is not fully performance-qualified: A2-F1 remains
open and is assigned to A4, and A3 adds one measured finding (A3-P1) within every limit. Recommendation: accept A3 at
the owner gate. A4 is not started and needs separate authorisation.** This is not a release decision.

Candidate source: `5de54c5e5a1fc432e7cb10b79115d1800c5c0d14` on `development/v8.5-low-latency-architecture`. Base: `9e5db91`
(A2 documents on A2 source `0101ee1`). Checksums: [manifest](V85_A3_EVIDENCE_MANIFEST.md).

## Separate decisions (stage prompt §16)

| Item | Decision | Evidence |
|---|---|---|
| A1-04, allocations of the runtime threads | **Closed.** 0 steady-state allocations on the acquisition and writer threads in all 14 scenarios; positive control seen every run. The claim covers application-controlled `operator new` on those threads, not the whole process | [Allocation baseline](V85_A3_ALLOCATION_BASELINE.md) |
| Bounded resources | **Pass.** Queue memory bounded by 2 × (Q + M), reserved in start; full queues, maximum record, bursts, slow writer, exhaustion, writer failure, stop during backlog, repeated start and stop all explicit, no silent drop, no growth | [Memory bounds](V85_A3_MEMORY_BOUND_ANALYSIS.md), [exhaustion](V85_A3_RESOURCE_EXHAUSTION_RESULTS.md) |
| Behaviour change A3-N1 | **Owner decision needed.** Under strict overcommit, the largest configuration may now be refused at start (earlier and explicit), where A2 failed during the session | [Architecture](V85_A3_ALLOCATION_ARCHITECTURE.md) |
| Descriptor lifecycle | **Pass** | [Review](V85_A3_DESCRIPTOR_LIFECYCLE_REVIEW.md) |
| Writer synchronisation | **Pass.** One mutex and a buffer swap; no leases and no lock-free code | [Review](V85_A3_WRITER_SYNCHRONIZATION_REVIEW.md) |
| A2-T11 | **Closed.** The cause is a defect of the measurement, which explains the observation. It is not proven to be the event of that hosted run. Exact descriptor check and a planted defect added | [Investigation](V85_A3_A2_T11_INVESTIGATION.md) |
| A2-T12 | **Closed.** Naming race reproduced deterministically and corrected (the writer is named in start); planted defect added | [Investigation](V85_A3_A2_T12_INVESTIGATION.md) |
| C ABI (14 functions) | **Unchanged** | [ABI](V85_A3_ABI_COMPATIBILITY.md) |
| Capture ABI and format | **Unchanged** (same bytes) | [ABI](V85_A3_ABI_COMPATIBILITY.md) |
| Protocol 3 | **Unchanged** | [ABI](V85_A3_ABI_COMPATIBILITY.md) |
| Python compatibility | **Unchanged.** Default engine, default wake policies and installation without a compiler unchanged; nobody is routed to the native runtime | [ABI](V85_A3_ABI_COMPATIBILITY.md) |
| Regression | **Pass.** 1,420 tests (1,419 of A2 plus 1): 1,420 passed, 0 failed, 0 skipped, 0 deferred, locally and on Python 3.10–3.14 hosted | [Serial](V85_A3_SERIAL_REGRESSION.md), [hosted CI](V85_A3_HOSTED_CI_RECONCILIATION.md) |
| Planted defects | **Pass.** Engine 74 of 74, runtime 32 of 32, serial 30 of 30; the unchanged copy passes. One timing-dependent miss was found and corrected, and both runs are kept | [Negative controls](V85_A3_NEGATIVE_CONTROLS.md) |
| Sanitizers | **Pass.** ASan, UBSan and TSan clean, with planted controls reported; g++ locally, clang and ARM64 hosted | [Sanitizers](V85_A3_SANITIZER_RESULTS.md) |
| Hosted CI | **Pass on `5de54c5`.** Four runs, all success. The `96fef43` development run was cancelled by concurrency and is kept on record | [Hosted CI](V85_A3_HOSTED_CI_RECONCILIATION.md) |
| Performance | **Not fully qualified.** `immediate`: loss within 15 % in every run, but added CPU about 51–55 %, above 30 %, unchanged from A2 (**A2-F1 open, A4**). `batch`: within every limit, including the 5 % stretch. **A3-P1:** `batch` about 1.6 points of loss and 2.1 points of CPU above A2 (exploratory, p ≈ 0.005), cause not established. Local and provisional | [Performance](V85_A3_PERFORMANCE_RESULTS.md) |
| Storage readiness | **Ready.** Nothing was deleted. C: free was never below the 10 GiB stop (lowest 12.3 GiB, from other workloads); 92.8 GiB at the end, after cleanup outside this campaign | [Storage](V85_A3_STORAGE_INVENTORY.md) |
| A4 entry | **Ready for owner decision.** No blocking finding of A3; A2-F1, V85-D22 and A3-P1 are A4 inputs. A4 is not started | [Register](V85_A3_OPEN_FINDINGS_REGISTER.csv) |

## Carried and deferred

| Item | Status |
|---|---|
| A2-F1, `immediate` CPU above 30 % | Open, A4. Budget unchanged; not reclassified |
| V85-D22, median latency of batching | Open, A4 |
| V85-D13, burst comparison with the native producer | Open, A8 |
| A3-P1, `batch` cost above A2 | Open, owner or A4; within limits |
| A3-N1, start refusal under strict overcommit | Open, owner decision |
| Endurance, dedicated-host performance, physical devices, power loss, independent review | Deferred |
| O7, pre-existing ext4 error count 1 (2026-11-29) | Unchanged; no new error |

## Events during the stage

- The WSL virtual machine restarted twice (07:32 and 08:08 UTC), and I did not start either restart. After the first,
  a health check found no new disk, memory or Git error. The interrupted runtime baseline was kept and run again.
- One commit (`96fef43`) had CRLF line endings in three files. It was corrected forward in `5de54c5`, and no history
  was rewritten.

## Not done in A3, by instruction

No change of the wake policy or batching, no A4 or A8 work, no merge into the stable branch, no release, tag or PyPI
publication, no force push and no deletion.
