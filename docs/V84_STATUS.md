# V8.4 qualification status

This is the canonical record of what V8.4.0 qualification established and what it did
not. For other versions, see [release history](RELEASES.md).

## Release identity

| Item | Value |
|---|---|
| Version | 8.4.0, published 18 December 2026 |
| Tag | [`v8.4.0-community`](https://github.com/Aditya123130/PulseBridge-Community/releases/tag/v8.4.0-community) |
| Release commit | `636ee76137cdce27e7db1f715e736cafbbbb6fa5` (tree `31e066f2037b35d49ebe82aeb2447df619908432`) |
| Qualified implementation | `968e628d79c20b9e9560c7d02e269292fc44553c` |
| Difference between them | The release commit merges `968e628` with `main`. Only the release workflow, README, CHANGELOG and this file differ; no product source. |
| Status | **Hosted-qualified software release.** Not production-qualified, hardware-certified or formally performance-qualified. |

## Hosted qualification evidence

All runs are GitHub Actions runs in this repository.

| Run | Source | Result |
|---|---|---|
| [50334252460](https://github.com/Aditya123130/PulseBridge-Community/actions/runs/50334252460) | `636ee76` | Software qualification with build provenance: success, 24 jobs. E1 was skipped by input. |
| [50334257570](https://github.com/Aditya123130/PulseBridge-Community/actions/runs/50334257570) | `636ee76` | Community verification: browser, ESP32 compilation, hosted ARM64, security. Success. |
| [50308923018](https://github.com/Aditya123130/PulseBridge-Community/actions/runs/50308923018) | `968e628` | Software qualification with E1 endurance: success. |
| [50305467266](https://github.com/Aditya123130/PulseBridge-Community/actions/runs/50305467266) | `968e628` | Software qualification: success. |

**Passed:**

| Requirement | Result |
|---|---|
| Python 3.10–3.14 regression suite | 1,053 tests on each version (5,265 executions) |
| Strict native builds | g++ and clang++ |
| Sanitizers | GCC ASan, UBSan and TSan, with positive controls. Clang sanitizers are not run. |
| Planted defects | All 58 detected, with both compilers |
| Native coverage gate | Passed |
| Differential testing, native vs Python | 10,000 seeds |
| Capture compatibility | V8.3 ↔ V8.4, in both directions |
| Browser and frontend static checks | Chromium only |
| ESP32 firmware | Compiles for five profiles (compile only, no device) |
| Hosted ARM64 runtime | Passed on a hosted runner; not a Raspberry Pi |
| Security and dependency checks | Passed |
| Distribution | manylinux_2_28 x86-64 and ARM64 wheels, pure wheel and sdist. Checked for tags, ABI, libraries, install without a compiler, engine selection, fallback and uninstall. |
| E1 one-hour endurance, both engines | **Inherited** from run 50308923018 at `968e628`. Product source is unchanged in `636ee76`; not re-executed. |

**Release artifacts:**
- four distribution files with `SHA256SUMS`;
- a build-provenance attestation, verified cryptographically on a hosted runner;
- published downloads checked to be byte-identical to the verified files.

**Release defect HD-5** (the provenance job attested merged bytes from two
architectures) was fixed in `636ee76`. The release staging job of run 50334252460
verified the fix.

## Deferred by the owner, not passed

These requirements keep their original acceptance thresholds. They are planned for one
consolidated campaign after V8.6 (see [roadmap](ROADMAP.md)):

- Dedicated-host formal performance qualification: read-throughput loss ≤ 15% and added
  CPU ≤ 30% (upper one-sided 95% bound of the paired median).
- E2 six-hour endurance.
- E3 twenty-four-hour endurance.
- Physical ESP32 validation.
- Physical Raspberry Pi validation.
- Physical power-loss validation.
- Independent external review.

Production qualification is not established. If that later testing passes without code
changes, its report will be published against this release, with no new patch release.

## Development record (historical)

The sections below record pre-release states. They were written before publication
and are kept unchanged in substance. Identifiers such as Q, E1, Option C and 8.4.0.dev1
are internal campaign names.

### Separate V8.4 source states

| State | Mode-aware tree | Qualification |
|---|---|---|
| Qualified pre-snapshot baseline | `c4dea67d5ec3ea2b24f0510170210bd2207bc806` | 884 tests on each Python 3.10–3.14; 4,420 passes |
| Isolated E1 snapshot experiment | `c4a06f73f8acc2371165ea49eea112e555c52c47` | 909 tests on each Python 3.10–3.14; 4,545 passes |

These are frozen virtual tree identifiers, not newly published commits. Historical
normalized identifiers `7830527ff7d7df4709a249ff9d5dd9ce9cccaf3e` and
`b135444c9fdaf9c3bbaaf65931cf2f795086efc6` use the documented older mode convention.
The inherited executable test mode is preserved; provenance closure does not
promote the experiment or authorize publication.

Local suites reported zero failures, errors or skips and passed the independent
98% statement / 95% pure branch gates. E1 also has eleven deterministic differential
scenarios, eight semantic mutation detections, 21 browser checks and ten installed
research commands. These are software-only, source-scoped results, not evidence
of physical performance, full hosted compatibility or universal correctness.

### Isolated integration candidate (8.4.0.dev1, unpublished)

Campaign08 combines E1 with reviewed documentation and the owner-selected
8.4.0.dev1 identity. Its distinct source manifest and fresh software results are
recorded in the external integration evidence. Historical Q/E1 results above
remain separate; integration approval is not acceptance or publication.

### Capture engines

The owner provisionally approved the native C++20 capture engine on 17 December 2026.
It is not production-qualified and has had no independent review.

| Platform | State |
|---|---|
| Linux x86-64, CPython 3.10–3.14 | Built and tested on GitHub-hosted ubuntu-24.04 runners (native required). |
| Linux ARM64 | Built and tested on GitHub-hosted ARM64 runners. Not tested on a Raspberry Pi. |
| 32-bit ARM, Windows and macOS | No native engine; the Python engine is used. |

A locally built wheel carries the `linux_x86_64` tag and needs the glibc of the machine that
built it (2.38 or newer on the development machine). [Capture](CAPTURE.md) describes a portable
build for glibc 2.28, which has been tried on x86-64 and on emulated ARM64. Release wheels are
configured to be built in the manylinux_2_28 image, on x86-64 and on a native ARM64 runner, and
checked with `tools/wheel_check.py`; both were built, inspected and installed without a compiler on hosted runners.

Provisional simulator results on that machine, measured on 17 December 2026 at commit `9616acc`
with captures on disk, from 72 paired rounds of 1,500 samples and 24 of 6,000, against the V8.4
acceptance limits (upper one-sided 95% bound of the paired median):

| Limit | Native engine | Python engine |
|---|---:|---:|
| Read-throughput loss at most 15% | 11.3% and 11.9% | 31.5% and 31.9% |
| Added CPU at most 30%, with stop and flush | 16.3% and 16.7% | 51.6% and 52.8% |

Eight of those 96 native rounds were above 15% on their own, and one of 72 more on a RAM disk.
The preferred 10% loss is not met: most of the remaining cost is waking the writer thread for
each record. The machine failed a Windows memory test and is not a controlled measurement host,
so these limits stay open until the measurements are repeated on stable native Linux and on a
physical device. [Qualifying the capture engines](CAPTURE_QUALIFICATION.md) has the steps.

### Open items at the time (superseded by the summary above)

- No suitable controlled native Linux measurement host is established.
- Capture throughput acceptance and disabled-path non-inferiority are inconclusive.
- The no-fault 20% proposed screen remains a separate owner decision; the recorded
  16.03% improvement is not 20% and is not historical framework-overhead recovery.
- Option C isolated E1 integration is authorized; production promotion is not.
  The proposed 72-trial comparison has
  not been approved or executed.
- Changed Python required fresh hosted ARM64 evidence; this was obtained before
  publication (see above). Historical V8.3 qualification is not relabeled.
- Physical Raspberry Pi/ESP32 qualification is unavailable. Historical hardware
  records remain historical; their power/throttling limitations are preserved.
- Extended endurance, physical benchmarking and power-loss durability are not established.

E1 shares private immutable primitive values between independent application and
capture owners. Bounded fixture observations show fewer enriched-row copies and
smaller retained owner graphs, not zero-copy operation, lower total RSS or proven
throughput improvement. Public Sample validation, strict readers, format bytes,
independent accounting and the one-record in-flight cancellation contract remain.

The raw TraceRecorder, decoded capture, replay and evidence exporters have different
completion and durability semantics. Read their individual guides. Custom transport
cancellation is cooperative; general OOM resilience is not guaranteed. Studio assumes
trusted local filesystem providers; integrity hashes do not authenticate an author.
