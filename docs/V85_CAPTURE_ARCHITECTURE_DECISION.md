# V8.5 capture architecture decision

Status: decided for the development branch. Two items are open owner decisions and are
marked as such. Evidence is provisional (one WSL2 host).

This record states the capture architecture V8.5 adopts and why. It is the conclusion
of work reported in more detail elsewhere:
- the measurements and candidates are in
  [V85_CAPTURE_BOTTLENECK_ANALYSIS.md](V85_CAPTURE_BOTTLENECK_ANALYSIS.md) (§6 has the
  first form of this decision);
- the scheduler is in [V85_ADAPTIVE_SCHEDULER_SPECIFICATION.md](V85_ADAPTIVE_SCHEDULER_SPECIFICATION.md);
- the controlled comparison is in [V85_RESEARCH_REPORT.md](V85_RESEARCH_REPORT.md) and
  [V85_ABLATION_STUDY.md](V85_ABLATION_STUDY.md).

The native data plane, which is separate from capture, has its own record in
[V85_ARCHITECTURE.md](V85_ARCHITECTURE.md).

## Context

V8.4 added an optional native capture engine. With capture on, the Python fallback lost
about 32 % of throughput on the loopback client benchmark, and the native engine about
9–10 %. The mandatory screen is at most 15 % throughput loss, with 10 % preferred and 5 %
stretch, and at most 30 % extra CPU. Profiling (§3 of the analysis) showed the dominant
cost was waking the writer for every record. Neither the queue nor the file format was
the cost.

## Decision

| # | Decision | Status |
|---|---|---|
| D1 | Keep the bounded, mutex-protected queue, the single writer thread and the V8.4 file format. Replay, ordering, accounting, sync, footer and terminal behaviour are unchanged. | Adopted |
| D2 | Add writer wake policies `batch` and `adaptive` to both engines, as opt-in `CaptureConfig` fields. The producer-side notify reduction applies to every policy, and changes nothing for `immediate`. | Adopted |
| D3 | The default wake policy depends on the engine: `batch` (64 records, 10 ms) for Python, `immediate` for native. | Changed by the owner in stage A0 (O2, option B). Until 0c4dcbf both engines used `immediate`. See the [O2 findings](V85_A0_O2_D18_FINDINGS.md). |
| D4 | The capture ABI stays at version 2. V8.5 adds four functions with size-checked structs: `pb_engine_set_wake`, `pb_engine_wake_stats`, `pb_engine_set_timing` and `pb_engine_stage_stats`. It changes no existing function or struct. A library without them is reported `incompatible` before a capture starts; `auto` then selects the Python engine, and an explicit `native` raises. | Adopted (M10) |
| D5 | The engine is chosen once, before the output file exists. A running capture never changes engine, and a failure inside an engine is reported, not retried. | Unchanged from V8.4 (`pi/capture_selection.py`) |
| D6 | Overload ends the capture, never acquisition. A full queue rejects the record with `queue_limit` or `byte_limit`. | Unchanged; specified in M12 |
| D7 | Stage timing (queue wait, write, flush, sync) is reported as bounded histograms with `count`. It is on by default (`stage_timing=True`) and can be turned off. A value that was not observed is reported as unavailable, not as zero. | Adopted (M11) |
| D8 | Rejected: lock-free queues, a fused data-plane-to-capture handoff, a bulk offer call, and a re-packed offer struct. None is justified by the profile; the bulk offer saves under 0.5 % (M10). | Rejected |
| D9 | The Python fallback's remaining loss is reported as a gap, not tuned further. | Gap open. Accepting it is an **owner decision**. |

## Consequences

**Native engine.** On the client benchmark (§5 of the analysis), every policy meets the
throughput and CPU screens. Throughput loss, median with the 95 % upper bound:

| Policy | Native loss | Python loss |
|---|---|---|
| `immediate` | 9.2 % (11.8 %) | 32.7 % (35.0 %) |
| `batch:16:2000` | 6.5 % (7.6 %) | 20.0 % (22.2 %) |
| `batch:64:10000` | 4.9 % (7.8 %) | 15.3 % (17.6 %) |
| `adaptive:64:10000` | 6.3 % (8.2 %) | 17.7 % (18.4 %) |

**Python fallback.** It does not meet the mandatory 15 % screen under any policy; the best
is `batch:64:10000`. Its CPU overhead meets the 30 % screen only under `batch:64:10000` (upper
bound 22.8 %) and `adaptive:64:10000` (23.9 %), not under `immediate` (62.1 %) or
`batch:16:2000` (34.3 %). The remaining cost is producer work under the GIL, which no wake policy
removes. The threshold is unchanged and the gap is reported.

**Default policy.** The pre-registered M15 study (448 runs, six workloads, both engines)
found:
- `adaptive` bounds queue wait at 4.2–4.4 ms where fixed 64-record batching reaches
  10.5–10.9 ms;
- it costs 17–33 % more writer CPU than fixed batching;
- in the Python engine it did not reduce wakes or CPU on the burst workload. There the
  harness itself could not keep the arrival schedule (V85-D13), so the result is reported
  as a negative result, not as a property of the scheduler.

Keeping `immediate` as the default means no capture pays added queue latency unless its
owner chooses to.

**Cost of the decision.** Two wake policies have to be maintained in both engines. Each
capture contract test therefore runs under three policies, and the differential compares
the engines under each.

## Verification

- Full suite, both engines, all three policies (1,311 tests locally at 2b95e38).
- Cross-engine differential.
- C++ fault program with 66 planted controls.
- ASan/UBSan and TSan with planted controls, including a race planted in the wake statistics reader.
- Queue model ([V85_QUEUE_AND_OWNERSHIP_CONTRACT.md](V85_QUEUE_AND_OWNERSHIP_CONTRACT.md)).

Hosted results are in [V85_HOSTED_CI_REPORT.md](V85_HOSTED_CI_REPORT.md).

## Open owner decisions

1. Decided in stage A0: the Python engine defaults to `batch`, the native engine keeps `immediate`.
2. Whether to accept the Python fallback's throughput gap, 15.3 % median with a 17.6 %
   upper bound, against the mandatory 15 % screen. The alternative is to require the native
   engine wherever the screen applies.
