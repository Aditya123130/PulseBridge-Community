# V8.5: recommendations for stages A5 to A9

**Planning only.** Nothing here is started or approved. The V8.5 Revised Engineering Master Plan stays the governing specification; each
item below supports a requirement that is already in it. **Update:** A5 was authorised and is implemented locally ([closure report](V85_A5_CLOSURE_REPORT.md)); its rows
below are kept as they were written. The bulk access for Python's consumer thread was not added. A6 to A9 are not approved.

| Stage | Plan scope | Recommendation from A4 | Upstream evidence | Needs approval |
|---|---|---|---|---|
| A5 | Timing T0-T5, overload, recovery (M11, M12) | Report wake counters and queue high water in the runtime summary (closes A4-R4). Report admission-to-write percentiles from the existing stage histograms | OpenTelemetry's schedule and queue limits are explicit settings | Runtime output change |
| A5 | Block, reject or drop policies | Keep "refuse and end the capture" as the default. Any dropping policy must be opt-in and counted | OpenTelemetry drops when its buffer is full; unsuitable as a silent default | New policy values |
| A5 | Control and UI apart from the event path | Give Python's consumer thread bulk access to samples, to reduce competition for the interpreter lock (A4-F2) | CPython's 5 ms switch interval | API addition |
| A6 | C ABI, C++ SDK, Python bindings (M10, M16) | Wheels need the SHA-256 run-time check; never compile for the build machine's CPU. Test both digest paths on ARM64 | — | — |
| A6 | Bulk bindings | A bulk admission call is worth a measurement only if a user has batches ready; serial events arrive singly | DPDK and moodycamel bulk calls | ABI addition |
| A7 | Studio (M13) | Read bounded snapshots only, and never notify the writer from the UI | Perfetto separates capture from display | — |
| A8 | Research and qualification (M14 to M16) | Repeat A2-F1, A4-R1 and the Python comparison on bare metal: this host is a virtual machine, where a wake may cost more | — | Hardware |
| A8 | Research | Candidate falsifiable question: when does producer-side serialization beat a woken writer? Needs a literature comparison first; no novelty is claimed | Zenoh and Perfetto serialize on the producer | — |
| A8 | Verification tools | Consider a concurrency model checker for the wake protocol (GenMC, Relacy) and property tests (Hypothesis), as test-only tools | Pinned in the research report | New test dependency |
| A9 | Release decision | List every open A4 finding and the deferred physical, E2/E3 and independent-review work in the release notes | — | Release |

## After the architecture selection

The owner kept the existing engine on 2026-12-24, with batches of 16 as the default, so no stage needs a changed plan. If commit points were adopted later, A5 has to define "queue wait" again and refuse
records before they are chained, and A8 has two write paths to qualify ([selection, section 8](V85_A4_ARCHITECTURE_SELECTION.md)). For A6, document which
policy suits which rate: `batch:16` or `batch:64` for sustained data, `batch:64` or `colocated` below about 1,000 records/s.

Conditions for A5 entry: A4 closed by the owner, no blocking finding carried over without explicit authorization, and the approved
candidate published and verified on hosted CI.
