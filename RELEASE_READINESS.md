# Community release readiness

> **Historical document.** For the current release, see
> [V8.4 qualification status](docs/V84_STATUS.md). For every version, see
> [release history](docs/RELEASES.md).

The following report is preserved as **historical V8.1 local qualification**;
its test counts, security findings and approval state do not describe V8.4.

## Historical V8.1 decision: ready for human software candidate review

The 8.0.1 corrective scope is included in the 8.1.0 local candidate. These are
not two independently tagged or published artifacts. The original
v8.0.0-community tag and its historical source snapshot remain preserved.

Implemented capabilities include standalone Community tools, central software
versioning, bounded recording and resource ownership, session/snapshot fixes,
the package and CLI, deterministic source archives, local regression/browser
tests and the prepared verification workflow.

## Completed local software gates

The final local candidate passed138tests on CPython3.10,3.11,3.12,3.13 and3.14:
zero failures and zero skips on each interpreter. The original134 test methods
remain present; four cadence regressions were added. One-hour software PTY
control and log-all simulations each ran for more than3600seconds, exited0,
accepted about698,000 frames and recorded zero protocol errors, sequence gaps
or output/log drops. The log-all run deliberately rotates raw logs at a bounded
size; lifetime counters and the retained tail were reconciled.

The supported slow-warmup cadence defect found during qualification was fixed.
Connection freshness now follows the active warm-up or steady-state polling rate.
The final source archives, wheel and sdist passed deterministic/hash checks and
eleven isolated install, simulation and uninstall checks across CPython3.10–3.14.
Ruff, Pyright, compilation, version, whitespace, repository-integrity and
historical-evidence checks passed. The dependency audit found no known
vulnerabilities. The Bandit medium/high gate passed with zero medium/high
findings;24low-severity findings were individually reviewed in the external
qualification evidence.

See the dated external V8.1 qualification package for exact commands, logs,
source fingerprints, the six ordered patch proposals, independent review and
traceability.

## Remaining approval and environment gates

- Human review of the complete local diff, proposed patch series and evidence.
- Commit creation and publication require separate explicit owner approval.
- Hosted Python/ARM64 GitHub Actions have not run for this uncommitted candidate.
- Physical Raspberry Pi/ESP32 qualification is BLOCKED because no hardware is
  available; the owner has deferred it to the hardware milestone. No new physical
  test or hardware performance claim is made.
- The historical2026-11-05 physical run recorded power flags0x50005. It remains
  historical functional evidence only, not power-clean performance qualification.
- Eight-hour,24-hour and72-hour campaigns are deferred to future hardware/LTS
  milestones; they do not block this proportionate V8.1 software review.

Five actual Espressif SDK configurations compiled in the prior verified
candidate. Native actual-sketch ASan/UBSan host shims passed across five
profiles. These are software/build evidence, not physical USB, radio, power,
thermal, watchdog or target-memory qualification.

Local coverage evidence distinguishes protocol statement coverage from branches.
The independent timid-tracer run exercised145/145 protocol lines and62/62
protocol branches. No custom exclusions or weakened assertions were introduced.
Other uncovered application/control-flow paths remain visible in the qualification
artifacts; coverage percentages alone do not establish correctness.

The dashboard is intended for a trusted local/LAN environment. It has no TLS or
authentication and is not qualified for public Internet exposure.

Do not publish a new release or create commits, tags or packages automatically.
