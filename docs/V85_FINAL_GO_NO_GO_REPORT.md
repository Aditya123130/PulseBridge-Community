# V8.5 final go/no-go report

> **Later change (owner decision of 2026-12-24):** both capture engines now default to batches of 16
> records (native 2 ms, Python 10 ms); from stage A0 until then the Python engine used 64. This document
> describes the state before both changes. See the [A4 closure report](V85_A4_CLOSURE_REPORT.md).

**Status: stopped at the owner's release-candidate decision.** Nothing has been merged,
tagged, released or published.

## 1. Identity

| Item | Value |
|---|---|
| Branch | `development/v8.5-low-latency-architecture` |
| Candidate commit | `13ec681183652a3cbeafb82ed822fdb45b52970d` |
| Candidate tree | `4be9b5060302232a03694342aa329782057d60b7` |
| Base | `origin/main` 4898118 (V8.4); 15 linear commits, no merges, no rewritten history |
| Change since V8.4 | 66 files, +8,037 / −806 lines: `pi/` +868/−19, `native/` +1,793/−668, `tools/` +1,135/−43, `tests/` +1,838/−17, `docs/` +2,178/−9, `.github/` +222/−47 |
| Open pull requests | Only #19 (head 046a80b82f, "qualification only - do not merge"). It is **not** an ancestor of the candidate |
| Version string | Still `8.4.0` (owner decision O1) |

Commits after the candidate change documentation only. This report and its companions
were committed after qualification, and they describe 13ec681.

## 2. Recommendation

**Conditional GO: name 13ec681 the V8.5 release candidate. NO-GO for a release until
decisions O1 to O3 are made.**

- **Correctness:** every hosted gate passed on the candidate, and no critical or high
  correctness defect is open.
- **Performance:** the data-plane gains hold in a same-day comparison.
- **Capture loss:** the native engine meets the mandatory screen under every wake policy.
  It meets the preferred screen under every opt-in policy, but not under the default.
- **What stands between this candidate and a release:**
  - an owner-chosen version, so provenance can run (O1);
  - an accepted or rejected Python-engine capture-loss gap (O2);
  - a disposition for the open Python-capture p99 regression, V85-D18 (O3).

## 3. Gate matrix

| Gate | Plan evidence | Result | Evidence |
|---|---|---|---|
| G0 identity | Full SHA/tree, clean baseline, environment record | **Pass** | Section 1. Every qualification job refused any checkout other than `expected_commit`. The storage and integrity report covers worktrees, tags and Git objects |
| G1 design | Approved ADRs, contracts, risk and performance budgets | **Prepared; owner approval pending** | [Architecture decision](V85_CAPTURE_ARCHITECTURE_DECISION.md), [scheduler specification](V85_ADAPTIVE_SCHEDULER_SPECIFICATION.md), [queue and ownership contract](V85_QUEUE_AND_OWNERSHIP_CONTRACT.md), [resource budget](V85_RESOURCE_BUDGET.md). Implementation went ahead under the owner's implementation authorization, but the documents themselves are not yet approved |
| G2 correctness | Regression, differential, fuzz, lifecycle, compatibility | **Pass** | 1,315 tests on Python 3.10–3.14 and ARM64. 10,000 differential seeds. 15-minute libFuzzer run (4,766,095 executions), with its planted control detected. Queue model and 5 mutations. Capture files compatible with 8.3.0 and V8.4 in both directions |
| G3 native safety | Warnings, sanitizers, controls, concurrency | **Pass** | ASan/UBSan, and TSan with 2 planted races. Planted defects detected under g++ and clang++: 71/71 capture engine, 11/11 data plane |
| G4 resources | Bounded queues, overload accounting, allocation and copy | **Pass, within stated limits** | Bounded by records and bytes, with exact accounting. E1 growth after warm-up: 0.37 MiB (native), 0.20 MiB (Python). What is not bounded is listed in the [resource budget](V85_RESOURCE_BUDGET.md) |
| G5 performance | Exploratory controlled measurements; formal host gate deferred | **Exploratory evidence complete; formal gate deferred** | [Performance comparison](V85_PERFORMANCE_COMPARISON_REPORT.md). Python-engine capture loss misses the 15 % screen (O2). D18 is open (O3) |
| G6 UX/docs | Actual telemetry, browser checks, installation, navigation | **Pass** | [Frontend evidence](V85_FRONTEND_EVIDENCE_REPORT.md): only backed metrics, stale label fixed, accessibility checks; browser job green. Wiki changes are proposals only, unpublished |
| G7 distribution | Wheel/sdist, tags, checksum and provenance | **Partial** | Wheels and sdist built, inspected, installed and checksummed on x86_64 and aarch64 ([distribution manifest](V85_DISTRIBUTION_MANIFEST.md)). Provenance not run, because the files are named 8.4.0 (O1) |
| G8 release | Hosted gates pass; owner authorization; deferred gates disclosed | **Owner decision** | Hosted gates pass at 13ec681. Deferred gates are listed in section 6 and the [handoff](V85_DEFERRED_QUALIFICATION_HANDOFF.md). Authorization not given |

## 4. Hosted qualification of 13ec681

| Workflow | Run | Result |
|---|---|---|
| Software qualification (dispatch, E1 on, provenance off) | 50637486961 | Success; `required_stages_passed: true`; 117 evidence checksums verify |
| Community verification (dispatch: adds `arm64` and five ESP32 firmware profiles) | 50637490188 | Success, every job |
| Community verification (push) | 50637485191 | Success |
| V8.5 development checks (push, includes fuzzing) | 50637485125 | Success |

The first candidate, 2b2ea5c, failed one test on two runners: V85-D19, a test timing
race, now fixed. The full history is in the [hosted CI report](V85_HOSTED_CI_REPORT.md).

## 5. Performance and adaptive scheduling

All figures are from one WSL2 development host. They are not G5 acceptance figures.

- **Data plane, capture off, same day against V8.4:**
  - 1.86× throughput;
  - CPU per event −46 %;
  - p50 −30 %;
  - p99 −45 %, against −47 % at the original measurement.
  The gains are preserved.
- **Capture on (default `immediate`):**
  - Throughput is +35 % (Python engine) and +33 % (native), with lower CPU and p50 on both.
  - Python-engine p99 is 20 % worse than V8.4 (V85-D18). About 7 percentage points come
    from stage timing; the rest is unexplained.
  - Native p99 is unchanged.
- **Capture loss, medians with the 95 % upper bound in brackets:**

  | Engine | `immediate` (default) | Best policy |
  |---|---|---|
  | Native | 9.2 % (11.8) | 4.9 % (7.8), `batch:64` |
  | Python | 32.7 % (35.0) | 15.3 % (17.6), `batch:64` |

  The platform wheel selects the native engine. Only pure-wheel installations, and
  platforms without the native engine, use the Python engine.
- **Adaptive scheduler:**
  - It loses less than `immediate`, but more than a fixed `batch:64`.
  - The study's registered decision rule needed hypotheses H1–H3 on both engines. H1
    failed on the Python engine (burst workload).
  - **Recommendation: keep `immediate` as the default.** Adaptive stays opt-in and
    experimental.

## 6. Defects and risks

- **Open defects:**
  - V85-D18 (Medium, performance): Python-capture p99.
  - V85-D13 (Low, research harness).
- **Fixed defects:** all others, D01–D17 and D19, are closed, each with regression
  evidence. See the [defect register](V85_DEFECT_REGISTER.md).
- **Not product defects:** every hosted CI failure in this campaign was a test, check,
  configuration or process defect.
- **Deferred items, none run and none passed:**
  - physical ESP32 and Raspberry Pi;
  - dedicated-host G5;
  - E2 (6 h) and E3 (24 h) endurance;
  - power loss;
  - independent review.
  Runbooks are in the [deferred qualification handoff](V85_DEFERRED_QUALIFICATION_HANDOFF.md).
- **Risks:**
  - Performance figures from a shared WSL2 host may not carry over to a dedicated host.
  - The Python engine misses the capture-loss screen.
  - Builds are not byte-reproducible across builders.
  - The development machine's Ubuntu disk has one ext4 error recorded on 2026-11-29,
    before this campaign. See the [storage and integrity report](V85_STORAGE_AND_INTEGRITY_REPORT.md).

## 7. Owner decisions

| # | Decision | Options | Evidence-based suggestion |
|---|---|---|---|
| O1 | Version identity | `8.5.0rc1`, `8.5.0`, other | Choose a V8.5 version, then dispatch qualification with `provenance: true` on that commit |
| O2 | Python-engine capture loss above the 15 % mandatory screen | Accept as a documented limitation; or hold the release for more work | The thresholds were not changed. The gap is 15.3 % at best, and 32.7 % under the default |
| O3 | V85-D18, Python-capture p99 +20 % | Accept and document; turn stage timing off by default (recovers about 7 points); or investigate further first | A load-matched comparison would settle the unexplained part |
| O4 | Approve the G1 design documents | Approve or amend | — |
| O5 | Adaptive default | Keep `immediate`; or change it, which needs approval | Keep `immediate` |
| O6 | E2/E3 slope bound | Set the bound before the deferred runs | — |
| O7 | Pre-existing ext4 error on the development machine | Schedule an `e2fsck` with WSL stopped; or leave it | Not a campaign stop condition; repair needs approval |
| O8 | Merge, tag, release, wiki | Each needs separate authorization | Not done |
