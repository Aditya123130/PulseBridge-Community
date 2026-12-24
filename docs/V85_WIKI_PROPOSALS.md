# V8.5 wiki proposals (not published)

Proposed changes to the repository wiki for V8.5. **Nothing here has been published.**
Publishing is the owner's decision, and should wait for the release decision in the
[final go/no-go report](V85_FINAL_GO_NO_GO_REPORT.md). Each proposal names its source in
`docs/`. The wiki should link to the source rather than copy it, so the two cannot
drift apart.

## Rules for every page

- Call V8.5 a development build until the owner authorizes a release. Do not describe it
  as released or qualified.
- Performance figures come from one WSL2 development host. The formal performance gate
  (G5) on a dedicated host is deferred. Quote figures with that caveat, or not at all.
- Do not describe PulseBridge as a trading, exchange-grade or HFT system. The synthetic
  market workload is a labelled test load.
- Do not list a deferred item as passed: physical ESP32 or Raspberry Pi, E2 or E3
  endurance, power loss, or independent review
  ([deferred handoff](V85_DEFERRED_QUALIFICATION_HANDOFF.md)).

## Proposal 1: new page "Capture writer wake policies"

- **Source:** [CAPTURE.md, writer wake policy and stage timing](CAPTURE.md#writer-wake-policy-and-stage-timing-v85);
  [scheduler specification](V85_ADAPTIVE_SCHEDULER_SPECIFICATION.md).
- **Content:**
  - Both engines default to batches of 16 records. `immediate`, `batch` with 64 records and, on the
    native engine, `colocated` are supported choices; `adaptive` is experimental.
  - Record order and accounting are unchanged under every policy. The cost is up to one
    budget of extra latency before a record reaches the file.
- **Must state:** the research study does not recommend `adaptive` as the default
  ([research report](V85_RESEARCH_REPORT.md)). The owner chose batches of 16 on 2026-12-24.

## Proposal 2: new page "Capture stage timing"

- **Source:** the same section of CAPTURE.md.
- **Content:**
  - The stages: queue wait, write, flush and `sync_ns`.
  - Percentiles are bucket upper bounds, and a value that was not measured is `None`,
    never zero.
- **Must state:** with the Python capture engine, stage timing costs about 7 % at the
  host-path p99 on the development host (V85-D18,
  [performance comparison](V85_PERFORMANCE_COMPARISON_REPORT.md)).
  `stage_timing=False` turns it off.

## Proposal 3: update the Studio page

- **Source:** [STUDIO.md](STUDIO.md).
- **Content:**
  - The Performance view, where each value is labelled Live, Stale or Unavailable.
  - Version labels now come from the server's `software` field. That replaces the stale
    "8.4.0 candidate · not yet qualified" label.

## Proposal 4: update the installation page

- **Source:** CAPTURE.md (building the native engine);
  [distribution manifest](V85_DISTRIBUTION_MANIFEST.md).
- **Content:** `PULSEBRIDGE_BUILD_NATIVE=1` builds a platform wheel with both native
  libraries, the capture engine and the data plane. A failed native build stops the
  build rather than producing a pure wheel.
- **Wait for:** the version decision. Until then, the staged files are named 8.4.0 and
  must not be offered for download.

## Proposal 5: update the release or status page, after the owner's decision only

- **Source:** the [final go/no-go report](V85_FINAL_GO_NO_GO_REPORT.md).
- **Content:** what was qualified, at which commit, and what is deferred. Do not publish
  this before the decision.
