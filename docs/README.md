# PulseBridge documentation

Each subject has one authoritative document. Other pages link to it rather than repeat
it.

## Choose a path

| You are… | Start with |
|---|---|
| **New user**: trying PulseBridge with no hardware | [Quickstart](../QUICKSTART.md), then [Installation](../INSTALLATION.md) |
| **Software developer**: changing Python or native code | [Contributing](../CONTRIBUTING.md), [Architecture](../ARCHITECTURE.md), [SDK](SDK.md) |
| **Embedded hardware user**: ESP32 and a Linux host or Raspberry Pi | [Start here](../START_HERE.md), [USB setup](USB_SETUP.md), [Protocol 3](../PROTOCOL_SPEC.md) |
| **Researcher or verification engineer** | [Research reproducibility](../RESEARCH_REPRODUCIBILITY.md), [Benchmark methodology](../BENCHMARK_METHODOLOGY.md), [V8.4 status](V84_STATUS.md) |

## Getting started

- [Project overview](../README.md)
- [Quickstart](../QUICKSTART.md)
- [Installation](../INSTALLATION.md) — release wheels, source checkout, hardware and
  Raspberry Pi
- [Supported platforms](../README.md#supported-platforms)
- [Troubleshooting](../TROUBLESHOOTING.md)

## System architecture

- [Architecture](../ARCHITECTURE.md) — system path, module ownership and the capture
  engines
- [Protocol 3 specification](../PROTOCOL_SPEC.md)
- [Firmware](../firmware/PulseBridgeESP32/) and [USB setup](USB_SETUP.md)
- [Capture engines and capture lifecycle](CAPTURE.md)
- [Engineering Studio](STUDIO.md)

## User guides

- [CLI](CLI.md)
- [Python SDK](SDK.md)
- [Capture](CAPTURE.md)
- [Replay](REPLAY.md)
- [Diagnostics](DIAGNOSTICS.md)
- [Observability](OBSERVABILITY.md)
- [Fault injection](FAULTS.md)
- [Evidence export](EVIDENCE.md)
- [Research workflows](RESEARCH.md)

## Engineering and research

- [Benchmark methodology](../BENCHMARK_METHODOLOGY.md)
- [Research reproducibility](../RESEARCH_REPRODUCIBILITY.md)
- [V8.4 qualification status](V84_STATUS.md)
- [Qualifying the capture engines](CAPTURE_QUALIFICATION.md)
- Hardware validation:
  - [evidence](HARDWARE_VALIDATION.md);
  - [checklist](../HARDWARE_VALIDATION_CHECKLIST.md).
- [Long-duration tests and deferred campaigns](../LONG_DURATION_VALIDATION.md)
- [Engineering hardening notes](../ENGINEERING_HARDENING.md)
- Known limitations:
  - [README summary](../README.md#known-limitations);
  - [V8.4 status](V84_STATUS.md#deferred-by-the-owner-not-passed).

## Project governance

- [Contributing](../CONTRIBUTING.md)
- [Security policy](../SECURITY.md)
- Release history:
  - [overview](RELEASES.md);
  - [changelog](../CHANGELOG.md).
- [Branch policy](BRANCH_POLICY.md)
- [Roadmap and maintenance policy](ROADMAP.md)
- [Citation](../CITATION.cff) and [license](../LICENSE)

## Historical records

These documents are kept for traceability. They describe earlier versions, not V8.4:
- [Release readiness](../RELEASE_READINESS.md): V8.1 local qualification.
- [Publication audit](../PUBLICATION_AUDIT.md): V8.0 publication.
- [Publication and maintenance checklist](../PUBLICATION_CHECKLIST.md): written at
  V8.0 publication.
- `AUDIT_RESULTS.json` and `CURATION_MANIFEST.json`: V8.0 curation records.
