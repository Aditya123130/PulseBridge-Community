# Roadmap and maintenance policy

Everything after V8.4 on this page is **provisional** until the owner approves it. No
V8.5 or V8.6 feature is committed here.

## Completed

V8.0 to V8.4 are published; see [release history](RELEASES.md). V8.4.0 is the
current hosted-qualified software release.

## Planned

| Stage | Status |
|---|---|
| V8.5 development | Planned. Scope not yet approved; development has not started. |
| V8.6 development | Planned. Scope not yet approved. |
| Consolidated qualification | Planned after V8.6. Covers the requirements deferred from V8.4 (below), each against its original threshold. |
| Maintenance releases | Only if needed (see the policy below) |

## Requirements deferred from V8.4

These were deferred by the owner. They have not passed.

- Dedicated-host formal performance qualification: read-throughput loss ≤ 15% and added
  CPU ≤ 30%.
- E2 six-hour and E3 twenty-four-hour endurance.
- Physical ESP32, physical Raspberry Pi and physical power-loss validation.
- Independent external review.

## Maintenance policy

- A maintenance release (for example 8.4.1) is created only when a confirmed defect
  requires an implementation correction to a published version.
- If later qualification of a published version passes without code changes, the
  qualification report is published against the original release. No patch release is
  made just to record a result.
- Published tags, release assets, checksums and attestations are never rewritten.
  Corrections to a release's description are recorded separately and need owner
  approval.

Branch usage for this work is described in the [branch policy](BRANCH_POLICY.md).
