# Contributing

Thank you for helping improve PulseBridge Community Edition.

Contributions are welcome in these areas:
- reproducible protocol work;
- ESP32 firmware;
- the Linux/Raspberry Pi host;
- the native capture engine;
- the simulator;
- benchmarking;
- testing;
- documentation.

## Before you start

- Search existing issues and pull requests before opening a duplicate.
- Keep Community Edition changes focused on the public source tree.
- Keep synthetic and software results clearly separated from physical hardware claims.
- Do not add live-order execution, brokerage credentials, private datasets or
  private-workstation components.
- Never commit API keys, tokens, account identifiers or other secrets.

For substantial behaviour, protocol, capture-format or native-interface changes, open
an issue first so the scope and validation plan can be discussed. Protocol 3, the
capture format and the public SDK/CLI contracts are compatibility commitments.

## Development setup

Follow the source-checkout steps in [INSTALLATION.md](INSTALLATION.md):

```bash
python -m pip install -e '.[test,quality,browser]'
python native/build.py     # optional: builds the C++20 capture engine in place
```

[ARCHITECTURE.md](ARCHITECTURE.md) describes module ownership, and which parts are
shared between the capture engines and which are engine-specific.

## Which checks to run

Every change:

```bash
python -m compileall -q pi tools tests
python -m unittest discover -s tests -p 'test_*.py' -v
```

In addition, depending on what you changed:

| Change | Also run |
|---|---|
| Documentation only | `python tools/repository_integrity.py` (local links) and `python tools/check_versions.py` |
| Capture, capture format, `pi/_sample_snapshot.py` | Build the native engine first, so the engine, compatibility and differential tests exercise both engines |
| Native engine (`native/`) | Build with both g++ and clang++ (`CXX=clang++ python native/build.py`); the capture test files |
| Protocol, firmware | `tests/test_protocol_v3.py`, `tests/test_community_smoke.py`; the firmware must still compile for its profiles |
| Dashboard or Studio (`pi/static/`) | `tests/test_frontend_static.py` and `python tests/browser/dashboard.py -v` |
| Hardware evidence | `python tools/validate_hardware_evidence.py` |

The full hosted qualification, including sanitizers, planted defects, 10,000-seed
differential testing, ARM64 and distribution, runs in the manual
`software-qualification.yml` workflow. Maintainers dispatch it for release candidates.

## Pull requests

A useful pull request should:

1. explain the problem and the proposed change;
2. stay focused on one coherent improvement;
3. add or update tests when behaviour changes;
4. document any user-visible change;
5. report the exact validation performed;
6. avoid unsupported performance, hardware or trading claims.

Do not split one small change into several pull requests merely to create activity.
See the [branch policy](docs/BRANCH_POLICY.md) for branch naming.

## Reproducibility and benchmark contributions

When reporting a reproduction or benchmark, include enough context for another person
to understand the result:

- hardware and board model;
- operating system and version;
- Python version and PulseBridge version or commit;
- capture engine in use (`pulsebridge capture engines`);
- connection type and baud/profile;
- exact command used;
- run duration and sample count, where applicable;
- relevant output or logs;
- whether the result is software-only, simulated, or physical hardware.

A failed reproduction is also useful when the environment and failure are documented
clearly.

## Hardware claims

Physical ESP32/Raspberry Pi results must come from an actual hardware run. Photos,
terminal logs or other evidence are encouraged when they help establish the setup. Do
not relabel simulator or PTY results as physical measurements.

## Security

For vulnerabilities, follow [SECURITY.md](SECURITY.md) (private reporting) rather than
opening a public issue.

## License

By submitting a contribution, you agree that it may be distributed under the
repository's Apache-2.0 license.
