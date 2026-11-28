# Local Community release readiness

## Decision: NO-GO for unconditional release approval

8.0.1 corrective scope is included in the 8.1.0 local candidate. These are not
two independently tagged/published artifacts. The original v8.0.0-community tag
is preserved, including its incomplete historical source snapshot.

Implemented: standalone Community tools, central software version, bounded raw
recording, resource/session/snapshot corrections, package/CLI, deterministic
source-release manifests, local regression and browser tests, expanded CI.

Pending release gates:
- final human code/diff and commit review;
- final coverage verification (Phase 2 has exceeded 85% statement coverage);
- physical validation for each claimed board (five actual SDK builds passed locally);
- long-duration soak configurations must be executed for their claimed duration;
- expanded hosted Python/ARM64 CI matrix has not run for this uncommitted tree;
- contextual review of LOW static-analysis findings must accompany the final package.

Historical physical run: functional validation captured on2026-11-05, power
flags0x50005, no new hardware run claimed. Historical full-V8 test/manifests are
not Community results. See PUBLICATION_AUDIT.md and RESEARCH_REPRODUCIBILITY.md.

The external engineering evidence directory records exact commands, pass/fail
counts, coverage, source fingerprints and remaining environmental limitations.
Do not publish a new release or create tags/commits automatically.


Phase 2 adds eight-worker HTTP admission, bounded headers and response deadlines,
short-lived snapshot caching, eventual consumer-owned output cleanup, cancellable
PTY writes, startup cleanup, and application type checking. Native shim
ASan/UBSan checks across five profiles and real SDK builds are software evidence.
They do not substitute for radio/USB/board hardware qualification.

Local evidence distinguishes protocol statement coverage from branch coverage.
Uncovered exception/control-flow branches remain reported; no custom coverage
exclusions were introduced to improve the result. Python/ARM64 and hosted CI
gates must be reported by actual execution, not by the prepared workflow matrix.
