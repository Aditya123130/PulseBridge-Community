# PulseBridge Community 8.4.0 — hosted-qualified software release

PulseBridge V8 Community Edition is a focused open-source research toolkit for ESP32-to-Linux USB-serial communication, Protocol 3 framing, CRC-16 validation, deterministic synthetic market-data movement generation, host-side rolling analysis, latency instrumentation, and reproducible protocol testing.

> **Scope:** educational and research software. It is not an exchange-grade HFT system, not a live trading product, and does not claim trading profitability.

**Release:** V8.4.0 is prepared as a hosted-qualified software release at tag [`v8.4.0-community`](https://github.com/Aditya123130/PulseBridge-Community/releases/tag/v8.4.0-community). The previous release is [V8.3.0](https://github.com/Aditya123130/PulseBridge-Community/releases/tag/v8.3.0-community).

## Why this Community Edition exists

The full PulseBridge V8 workstation contains broader research, paper-trading and optional hosted-AI workflows. This public edition deliberately focuses on the embedded USB/UART and protocol toolchain so that it can be installed, tested and understood independently. Hosted AI functionality is not advertised as a working feature here.

## Interfaces

![Illustrative PulseBridge dashboard rendering a software-fixture feed](docs/images/dashboard-software-fixture.jpeg)

*Illustrative screenshot. The dashboard is rendering the explicit software fixture
(`pulsebridge simulate`). Its synthetic values are not hardware, latency or
performance evidence.*

PulseBridge has two local browser interfaces, both static HTML, CSS and JavaScript
served by the existing Python servers. They use no framework, CDN, web font or
runtime package.

- **Dashboard** (`pulsebridge run` / `pulsebridge simulate`). Live acquisition
  status, the latest and most recent unusual signal, and cumulative decision
  counters with throughput. It also shows request-to-decision latency in µs, stage
  timing, a watchlist, a filterable signal tape, system health and snapshot export.
  Software-fixture runs are labelled as such throughout.
- **Engineering Studio** (`python -m pulsebridge.studio`; see [docs/STUDIO.md](docs/STUDIO.md)).
  An authenticated loopback workspace over captures, logical replay, controlled
  decoded faults, diagnostics, evidence and retained research results.

![Illustrative Engineering Studio overview over the simulator backend](docs/images/studio-overview-simulator.jpeg)

*Illustrative screenshot of Studio over the explicit simulator backend.*

Both pages share one dark design system: tokens, a keyboard focus ring, reduced-motion
support, and state that never relies on colour alone. They target WCAG 2.2 AA, but
this has not been audited or certified. Capture-engine identity (requested or
selected engine, fallback, native ABI) is not exposed by either HTTP API, so neither
page displays it.

## Python SDK

See the [public SDK guide](docs/SDK.md) for typed configuration, context-managed
acquisition, explicit simulation, bounded sample iteration and custom transports.

## Included

- `firmware/PulseBridgeESP32/` - Protocol 3 ESP32 firmware and explicit board-profile configuration
- `pi/` - Linux/Raspberry Pi protocol, transport, simulator, analysis and benchmarking code
- `tests/` - protocol, transport and native firmware test fixtures selected from V8
- `tools/` - configuration, preflight and benchmark utilities
- protocol, architecture, installation, benchmark and hardware-validation documentation

## Quick start

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -p 'test_community_smoke.py' -v
```

For physical hardware, read `INSTALLATION.md`, `docs/USB_SETUP.md`, `PROTOCOL_SPEC.md`, and `HARDWARE_VALIDATION_CHECKLIST.md` first. Configure the exact ESP32 target in `firmware/PulseBridgeESP32/board_config.h` before compiling.

## Release snapshot note

The published `v8.0.0-community` tag records the initial public release point, which predates the later upload of the complete Community Edition source tree and documentation-alignment commits. The tag is intentionally preserved rather than moved after publication. For the complete current Community Edition source, use the `main` branch. See `CHANGELOG.md` for details.

## Validation status

V8.4.0 adds an optional C++20 native capture engine with the Python engine as reference
and fallback, capture lifecycle fixes, a modernized dashboard and Studio, and portable
Linux x86-64 and ARM64 wheels. Protocol 3, the capture format and the public SDK/CLI
contracts are unchanged, and V8.3 and V8.4 read each other's capture files. Its
mandatory hosted software and distribution qualification and the one-hour E1 endurance
run passed; formal performance, E2/E3 endurance, physical hardware, power-loss and
independent review are deferred by the owner, not passed. Structural copy/retention
observations do not establish throughput, CPU or total-RSS improvement. See
[version-specific qualification](docs/V84_STATUS.md) for exact source identities and evidence.

Version 8.3.0 adds observability, bounded decoded capture and recovery,
logical replay, seeded faults, diagnostics, experiment comparison, evidence export
and a unified CLI with an authenticated local Studio. Protocol 3 remains unchanged.
The [release notes](https://github.com/Aditya123130/PulseBridge-Community/releases/tag/v8.3.0-community)
record the exact released source and its software verification. These are software
tests: hosted ARM64 and target compilation for V8.3 remain unqualified, and V8.3
physical hardware and extended endurance qualification have not been done.

Run the Community suite rather than quoting historical workstation totals:

```sh
python -m pip install '.[test,quality]'
python -m unittest discover -s tests -p 'test_*.py' -v
python tools/check_versions.py
python tools/validate_hardware_evidence.py
```

The archived 190-test/full-V8 and 287-file results in PUBLICATION_AUDIT.md are
historical evidence, not current Community test or packaging counts.
See RELEASE_READINESS.md for current limitations. Native Arduino API shims are
software tests, not target compilation or physical radio/USB validation.

## Installed commands

```sh
python -m pip install .
pulsebridge --version
pulsebridge run --board-profile 1 --port /dev/ttyUSB0
pulsebridge doctor --board-profile 1
pulsebridge simulate --seconds 30 --quiet --log off
pulsebridge benchmark --samples 20000 --repeats 5 --out software-results.json
```

Simulation must be explicitly selected. Its dashboard/API says SIMULATED and
does not represent physical USB latency. Existing `python pi/app.py` commands
remain supported. Default run output is the current directory's `runs/`,
including when installed as a wheel.

## Hardware validation and remaining claims

A physical ESP32-to-Raspberry-Pi/Linux USB-UART run was completed on **5 November 2026** using PulseBridge Protocol 3 at 115200 baud with a 20 signals/s steady-state target. The captured 60.60-second run recorded 1,765 messages with zero CRC errors, format errors, timeouts, sequence gaps, I/O errors, or observed ESP32 resets. See [`docs/HARDWARE_VALIDATION.md`](docs/HARDWARE_VALIDATION.md) and the machine-readable evidence under [`docs/hardware-validation/2026-11-05/`](docs/hardware-validation/2026-11-05/).

The Raspberry Pi reported `throttled=0x50005` during that session. The run therefore supports **functional physical hardware and Protocol 3 validation**, but its latency measurements are not presented as a clean, power-qualified performance benchmark. Live broker integration and hosted language-model connectivity also remain outside the validated Community Edition scope. The bundled simulator remains software evidence only.

## Research reproducibility and citation

The [research reproducibility guide](RESEARCH_REPRODUCIBILITY.md) explains which claims the archived physical run supports, which evidence is missing, and how to design an independently repeatable study. Run the standard-library evidence validator from the repository root:

```sh
python3 tools/validate_hardware_evidence.py
```

This checks the published snapshot for internal consistency; it **does not** reproduce raw p95/p99 values or certify the run as a power-qualified benchmark. The archived Pi health flags remain nonzero. Cite the exact source version using [CITATION.cff](CITATION.cff) when referencing this software.

## Development

The project is maintained by its developer with coding assistance from OpenAI Codex. AI assistance does not replace testing, review, licensing or release responsibility.

## License

Licensed under the Apache License, Version 2.0. See `LICENSE`.

## V8.4.0 hosted-qualified software release

This source identifies as **8.4.0**, a hosted-qualified software release: its mandatory
software qualification passed on GitHub-hosted Linux x86-64 and ARM64 runners. Dedicated-host performance acceptance (throughput loss <= 15%, CPU overhead <= 30%), 6-hour and 24-hour endurance, physical ESP32/Raspberry Pi and power-loss qualification, and independent review are deferred to the consolidated campaign after V8.6; they have not passed.
E1 integration approval does not establish performance acceptance or production promotion.
