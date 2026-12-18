# Release history

Every Community release has its own source identity, artifacts and qualification
level. Results from one version are never transferred to another. The GitHub release
page for each version is authoritative. This page summarizes those pages and does not
replace them.

| Version | Tag commit | Published | Assets |
|---|---|---|---|
| [8.4.0](https://github.com/Aditya123130/PulseBridge-Community/releases/tag/v8.4.0-community) | `636ee76` | 2026-12-18 | x86-64 and ARM64 manylinux_2_28 wheels, pure wheel, sdist, `SHA256SUMS`, provenance attestation |
| [8.3.0](https://github.com/Aditya123130/PulseBridge-Community/releases/tag/v8.3.0-community) | `caabe2d` | 2026-12-03 | Pure wheel, sdist, source ZIP, `SHA256SUMS`, source manifest and identity |
| [8.2.0](https://github.com/Aditya123130/PulseBridge-Community/releases/tag/v8.2.0-community) | `942f78a` | 2026-12-03 | Pure wheel, sdist, source ZIP, `SHA256SUMS`, source manifest and identity |
| [8.1.0](https://github.com/Aditya123130/PulseBridge-Community/releases/tag/v8.1.0-community) | `15b06cd` | 2026-11-28 | Pure wheel, sdist, source ZIP, manifest, `SHA256SUMS.txt` |
| [8.0.0](https://github.com/Aditya123130/PulseBridge-Community/releases/tag/v8.0.0-community) | `8151180` | 2026-11-05 | GitHub source archives only |

No version has been published to PyPI.

## 8.4.0: native capture engine and portable wheels

**Added:**
- an optional C++20 native capture engine for Linux x86-64 and ARM64, with the Python
  engine as reference and fallback, and deterministic engine selection;
- capture lifecycle and terminal-status corrections;
- the modernized dashboard and Studio;
- portable manylinux_2_28 wheels with checksums and verified build provenance.

**Unchanged:** Protocol 3, the capture format and the public SDK and CLI contracts.

**Qualification:** hosted software and distribution qualification on GitHub-hosted
x86-64 and ARM64 runners. The E1 one-hour endurance result is inherited from the
identical qualified implementation `968e628`. Dedicated-host performance, E2 and E3
endurance, physical hardware, power-loss qualification and independent review are
deferred, not passed. Details: [V8.4 status](V84_STATUS.md).

## 8.3.0: research, observability and deterministic replay

**Added:**
- observability;
- bounded decoded capture and recovery;
- logical replay and seeded faults;
- diagnostics and experiment comparison;
- evidence export;
- the authenticated local Studio.

**Qualification:**
- 867 tests on each of CPython 3.10–3.14 in post-merge hosted verification;
- CodeQL;
- a native ARM64 (Python 3.12) and five-profile firmware campaign, run on candidate
  `85ec244`, whose source tree is identical to the release.

No physical hardware qualification was performed. The release notes record a
historical software overhead for active capture (about 31% lower throughput). V8.4
addressed this separately.

## 8.2.0: Python SDK and recorder reliability

**Added:** the synchronous public Python SDK (serial, explicit simulation and custom
transports) and a recorder write-failure correction.

**Qualification:**
- 300 tests on each of CPython 3.10–3.14 in hosted verification;
- a manual campaign covering hosted ARM64 Python 3.12 and five firmware profiles, run
  on an exact-tree-equivalent commit.

No physical hardware qualification was performed.

## 8.1.0: installable package and reliability

**Added:**
- the installable package and `pulsebridge` CLI;
- bounded dashboard handling and raw recording;
- resource-cleanup and snapshot corrections.

It includes the corrective scope previously described as 8.0.1, which was never
published separately.

**Qualification:**
- 138 local tests, with a preserved Python 3.10–3.14 matrix;
- hosted software CI (eight jobs: Python, security, browser and native sanitizers);
- one-hour software PTY soaks.

ARM64 runtime and target-firmware workflow execution were deferred. No physical
hardware qualification was performed.

## 8.0.0: first public release record

The `v8.0.0-community` tag records the initial public release point. It **predates
the later upload of the complete public source tree** and subsequent
documentation-alignment commits. The tag is intentionally preserved and has not been
moved. Its release notes refer to archived full-workstation evidence (190 tests, a
287-file manifest), which is not a Community test count.

The physical ESP32-to-Raspberry Pi run of 5 November 2026 belongs to this period. It
is functional Protocol 3 evidence with a nonzero Pi throttling flag (`0x50005`), not a
power-qualified benchmark or a qualification of any later version. See
[hardware validation](HARDWARE_VALIDATION.md).

## Unpublished states

These were never published as releases:
- 8.0.1 (folded into 8.1.0);
- 8.4.0.dev1 (an integration candidate, superseded by 8.4.0).

[CHANGELOG.md](../CHANGELOG.md) keeps their notes, labelled as unpublished.
