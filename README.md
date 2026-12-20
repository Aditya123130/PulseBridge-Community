# PulseBridge Community

An open-source research toolkit for embedded communication between an ESP32 and a
Linux host over USB serial. It provides Protocol 3 framing with CRC-16 validation,
an optional C++20 native capture engine with a Python reference engine, a Python SDK
and CLI, deterministic logical replay, fault injection, diagnostics, evidence export,
benchmarking and observability.

> **Scope:** educational and research software. It is not an exchange-grade HFT
> system, not a live trading product, not hardware-certified, and does not claim
> trading profitability.

## Current release

**[V8.4.0](https://github.com/Aditya123130/PulseBridge-Community/releases/tag/v8.4.0-community)**
(tag `v8.4.0-community`, commit `636ee76`, published 18 December 2026) is a
**hosted-qualified software release**. Its software and distribution qualification
passed on GitHub-hosted Linux x86-64 and ARM64 runners.

Not yet established, and deferred by the owner to a consolidated campaign after V8.6:
- dedicated-host performance acceptance;
- 6-hour and 24-hour endurance;
- physical ESP32 and Raspberry Pi qualification;
- power-loss qualification;
- independent review.

See [V8.4 qualification status](docs/V84_STATUS.md).

## What problem it addresses

Embedded-to-host links are often tested by eye: a serial monitor, a few printed
values, and an assumption that nothing was lost. PulseBridge makes that link
measurable and reproducible:
- every frame is checked for CRC, sequence, session and format errors;
- decoded data can be captured to a verifiable file;
- captures can be replayed deterministically and subjected to seeded faults;
- each result records whether it came from physical hardware or from the explicit
  software fixture.

The workload is synthetic market-movement data generated on the ESP32. That data
exists to give the protocol a realistic, bursty stream; it is not a trading feed.

## Interfaces

![PulseBridge dashboard rendering the software fixture](docs/images/dashboard-software-fixture.jpeg)

*Illustrative screenshot: the dashboard is rendering the explicit software fixture
(`pulsebridge simulate`). Its synthetic values are not hardware, latency or
performance evidence.*

- **Dashboard** (`pulsebridge run` / `pulsebridge simulate`):
  - live acquisition status;
  - signals and decision counters, with throughput;
  - request-to-decision latency in µs, plus stage timing;
  - system health and snapshot export.
  Software-fixture runs are labelled as such throughout.
- **Engineering Studio** (`pulsebridge studio`; see [docs/STUDIO.md](docs/STUDIO.md)):
  an authenticated, loopback-only workspace over captures, logical replay, controlled
  faults, diagnostics, evidence and research results.

![Engineering Studio overview over the simulator backend](docs/images/studio-overview-simulator.jpeg)

*Illustrative screenshot of Studio over the explicit simulator backend.*

Both interfaces are static HTML, CSS and JavaScript served by the Python package,
with no framework, CDN or web font. They target WCAG 2.2 AA; this has not been
audited.

## Key capabilities

- **Protocol 3:** binary framing with CRC-16/CCITT-FALSE, session nonces, request
  IDs, sequence validation and bounded recovery ([spec](PROTOCOL_SPEC.md)).
- **ESP32 firmware:** explicit board profiles, deterministic seeded workloads and
  diagnostic counters ([firmware](firmware/PulseBridgeESP32/)).
- **Decoded capture:** two interchangeable engines behind one API
  ([capture](docs/CAPTURE.md)):
  - an optional C++20 native engine on Linux x86-64 and ARM64;
  - a Python engine, which is the reference implementation and the fallback.
  Both write one shared, hash-chained file format with strict readers.
- **Logical replay, seeded faults and diagnostics:** deterministic processing of
  recorded populations ([replay](docs/REPLAY.md), [faults](docs/FAULTS.md),
  [diagnostics](docs/DIAGNOSTICS.md)).
- **Research and evidence:** experiment comparison and integrity-verifiable evidence
  export ([research](docs/RESEARCH.md), [evidence](docs/EVIDENCE.md)).
- **Observability:** immutable metrics and bounded structured events
  ([observability](docs/OBSERVABILITY.md)).
- **Python SDK and CLI** ([SDK](docs/SDK.md), [CLI](docs/CLI.md)).

## Architecture

![PulseBridge V8.4 architecture diagram](docs/images/architecture-v8.4.png)

*Architecture diagram (not a screenshot), derived from the V8.4.0 source.* See
[ARCHITECTURE.md](ARCHITECTURE.md) for module ownership, what is shared between the
engines and what is engine-specific.

## Install and first run

PulseBridge is **not published on PyPI**. Install a wheel from the
[V8.4.0 release](https://github.com/Aditya123130/PulseBridge-Community/releases/tag/v8.4.0-community).
On Linux x86-64 with Python 3.10–3.14:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install https://github.com/Aditya123130/PulseBridge-Community/releases/download/v8.4.0-community/pulsebridge_community-8.4.0-py3-none-manylinux_2_28_x86_64.whl
pulsebridge --version
pulsebridge capture engines
pulsebridge simulate --seconds 30
```

- **ARM64 Linux:** use the `manylinux_2_28_aarch64` wheel.
- **Other platforms:** use the pure `py3-none-any` wheel, which runs the Python
  engine.

`pulsebridge simulate` runs the explicit software fixture and serves the dashboard on a
local HTTP port (`--http-port`); no hardware is needed. For the other paths (source checkout, physical ESP32, Raspberry Pi),
see [QUICKSTART.md](QUICKSTART.md) and [INSTALLATION.md](INSTALLATION.md).

## Supported platforms

| Platform | Python | Capture engine | Qualification |
|---|---|---|---|
| Linux x86-64 (glibc ≥ 2.28) | 3.10–3.14 | Native (C++20) or Python | Hosted runners |
| Linux ARM64 (glibc ≥ 2.28) | 3.10–3.14 | Native (C++20) or Python | Hosted ARM64 runners; not tested on a Raspberry Pi |
| 32-bit ARM, Windows, macOS, other | 3.10+ | Python only (pure wheel) | Not qualified |
| ESP32 targets | — | — | Five firmware profiles compile; no V8.4 physical run |

Serial runtime and PTY tests are Linux-focused.

## Release evolution

| Version | Date | Focus |
|---|---|---|
| [8.4.0](https://github.com/Aditya123130/PulseBridge-Community/releases/tag/v8.4.0-community) | 2026-12-18 | Native C++20 capture engine, lifecycle fixes, modernized dashboard and Studio, portable wheels with provenance |
| [8.3.0](https://github.com/Aditya123130/PulseBridge-Community/releases/tag/v8.3.0-community) | 2026-12-03 | Observability, capture, replay, faults, diagnostics, evidence, Studio |
| [8.2.0](https://github.com/Aditya123130/PulseBridge-Community/releases/tag/v8.2.0-community) | 2026-12-03 | Public Python SDK, recorder reliability |
| [8.1.0](https://github.com/Aditya123130/PulseBridge-Community/releases/tag/v8.1.0-community) | 2026-11-28 | Installable package and CLI, bounded recording |
| [8.0.0](https://github.com/Aditya123130/PulseBridge-Community/releases/tag/v8.0.0-community) | 2026-11-05 | First public release record |

Each version has its own qualification level; see [release history](docs/RELEASES.md).
The `v8.0.0-community` tag predates the upload of the complete public source tree, and
is intentionally left unchanged.

## Qualification and evidence

V8.4.0 passed the following on GitHub-hosted runners:
- the 1,053-test suite on each of Python 3.10–3.14;
- strict g++ and clang++ native builds;
- GCC AddressSanitizer, UndefinedBehaviorSanitizer and ThreadSanitizer;
- 58 planted defects;
- 10,000 differential seeds comparing the two engines;
- V8.3/V8.4 capture compatibility in both directions;
- Chromium browser checks;
- five ESP32 compilation profiles;
- hosted ARM64 runtime checks;
- distribution checks.

The one-hour E1 endurance result is inherited from the unchanged qualified
implementation. All four distribution files carry SHA-256 checksums and a verified
build-provenance attestation. The exact runs are in [V8.4 status](docs/V84_STATUS.md).

**Historical hardware run.** A physical ESP32-to-Raspberry Pi USB-UART run on
**5 November 2026** predates V8.1; the evidence does not record an exact source
commit. It ran at 115200 baud and a 20 signals/s target.
It recorded 1,765 messages in 60.60 s, with zero CRC, format, timeout, sequence or I/O
errors ([hardware validation](docs/HARDWARE_VALIDATION.md)). The Pi reported
`throttled=0x50005`. The run therefore supports functional Protocol 3 validation
only, not a power-qualified latency benchmark. It is not a physical qualification
of V8.4.

## Research reproducibility

[RESEARCH_REPRODUCIBILITY.md](RESEARCH_REPRODUCIBILITY.md) explains which claims the
archived physical run supports and how to design a repeatable study. To check the
published evidence snapshot for internal consistency, run
`python3 tools/validate_hardware_evidence.py`. Before publishing any latency figure, see
[BENCHMARK_METHODOLOGY.md](BENCHMARK_METHODOLOGY.md).

## Documentation

The [documentation index](docs/README.md) organizes every guide by reader:
- new users;
- software developers;
- embedded hardware users;
- researchers and verification engineers.

A [project wiki](https://github.com/Aditya123130/PulseBridge-Community/wiki) gives a
short orientation and links back to these files.

## Known limitations

- No physical hardware, power-loss or dedicated-host performance qualification of
  V8.4. Its provisional performance measurements were made on an uncontrolled machine
  ([status](docs/V84_STATUS.md)).
- The native engine is Linux-only and has had no independent review.
- Clang sanitizers are not run (GCC sanitizers are).
- The dashboard is unauthenticated and intended for a trusted local network only.
  Studio is loopback-only.
- CRC-16 detects accidental corruption; it is not authentication
  ([security](SECURITY.md)).
- Host request-to-decision timing is not network, exchange or order latency.

## Roadmap

V8.5 and V8.6 are planned, with their scope still provisional. The V8.5
development branch identifies as **8.5.0.dev1**; it is unpublished. The deferred V8.4
qualification will follow them in one consolidated campaign. See the
[roadmap](docs/ROADMAP.md) and the [branch policy](docs/BRANCH_POLICY.md).

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md). Independent hardware runs and benchmark
reproductions are especially welcome; see the open issues. Report vulnerabilities
privately as described in [SECURITY.md](SECURITY.md).

The project is maintained by its developer with AI coding assistance. AI assistance
does not replace testing, review, licensing or release responsibility.

## Citation and license

Cite the exact release or commit you used; see [CITATION.cff](CITATION.cff).
Licensed under the Apache License, Version 2.0; see [LICENSE](LICENSE).
