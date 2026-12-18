# Version-specific qualification status

V8.3.0 Community is the published baseline at commit
`caabe2dfe6fe3c25a79cbf2826d19b0b5cc07194`, tree
`7d213d3ed2868ff23552fba64cd93bac9dc7fe0c`.
V8.4.0 is a **hosted-qualified software release** of performance engineering and an
optional native capture engine, not a new runtime API release. Dedicated-host performance acceptance (throughput loss <= 15%, CPU overhead <= 30%), 6-hour and 24-hour endurance, physical ESP32/Raspberry Pi and power-loss qualification, and independent review are deferred to the consolidated campaign after V8.6; they have not passed. The frozen Q and E1 inputs remain 8.3.0, and
the earlier integration candidate identified as 8.4.0.dev1.

## Separate V8.4 source states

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

## Isolated integration candidate

Campaign08 combines E1 with reviewed documentation and the owner-selected
8.4.0.dev1 identity. Its distinct source manifest and fresh software results are
recorded in the external integration evidence. Historical Q/E1 results above
remain separate; integration approval is not acceptance or publication.

## Capture engines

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

## What remains unresolved

- No suitable controlled native Linux measurement host is established.
- Capture throughput acceptance and disabled-path non-inferiority are inconclusive.
- The no-fault 20% proposed screen remains a separate owner decision; the recorded
  16.03% improvement is not 20% and is not historical framework-overhead recovery.
- Option C isolated E1 integration is authorized; production promotion is not.
  The proposed 72-trial comparison has
  not been approved or executed.
- Changed Python requires fresh hosted ARM64 and applicable Actions/CodeQL evidence.
  Historical V8.3 qualification cannot be relabeled as changed-source qualification.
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

V8.4.0 is prepared as a software-only release. Physical-device validation, hardware-specific performance characterization and extended physical hardware endurance testing are deferred to the consolidated V8.x hardware qualification campaign.
Its mandatory hosted software qualification passed at commit `968e628`; this release source adds only release workflow and documentation changes and is requalified before publication as tag `v8.4.0-community`. Formal performance acceptance, E2/E3 endurance, physical and power-loss qualification and independent review are **DEFERRED**, not passed. Writer batching is
deferred. V8.5 implementation has not started. Documentation synchronization is not
an acceptance waiver or a release declaration.
