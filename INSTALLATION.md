# Installation

PulseBridge Community targets Linux, WSL2 and Raspberry Pi OS/Linux with Python
3.10–3.14. It is **not published on PyPI**. Install it from a
[GitHub release](https://github.com/Aditya123130/PulseBridge-Community/releases) or
from source.

## 1. Release wheel with the native engine (Linux x86-64 or ARM64)

The V8.4.0 release provides manylinux_2_28 wheels. They need glibc 2.28 or newer and
no compiler, and include the optional C++20 capture engine:

```sh
python3 -m venv .venv
. .venv/bin/activate
# x86-64:
python -m pip install https://github.com/Aditya123130/PulseBridge-Community/releases/download/v8.4.0-community/pulsebridge_community-8.4.0-py3-none-manylinux_2_28_x86_64.whl
# ARM64 (aarch64):
# python -m pip install https://github.com/Aditya123130/PulseBridge-Community/releases/download/v8.4.0-community/pulsebridge_community-8.4.0-py3-none-manylinux_2_28_aarch64.whl
pulsebridge --version
pulsebridge capture engines
```

`pulsebridge capture engines` should report `"auto":"native"`. ARM64 wheels were
tested on GitHub-hosted ARM64 runners, not on a Raspberry Pi.

To check the downloads, verify them against the release's `SHA256SUMS`. With the
GitHub CLI 2.49 or newer, you can also verify the provenance attestation:

```sh
gh attestation verify <file> --repo Aditya123130/PulseBridge-Community
```

## 2. Pure Python wheel (any platform)

`pulsebridge_community-8.4.0-py3-none-any.whl` contains no native code. Capture uses the
Python engine, which is the reference implementation, and `capture engines` reports
`"native_unavailable":"not_installed"`. Use it on:
- 32-bit ARM;
- glibc older than 2.28;
- Windows and macOS (serial runtime and PTY tests are Linux-focused);
- any other platform.

## 3. Source checkout (development)

```bash
git clone https://github.com/Aditya123130/PulseBridge-Community.git
cd PulseBridge-Community
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e '.[test,quality,browser]'
```

- **Native engine:** to add it to a source checkout, you need a C++20 compiler (g++ or
  clang++). Run:

  ```sh
  .venv/bin/python native/build.py
  ```

  See [Capture](docs/CAPTURE.md) for portable wheel builds.
- **Community smoke test and Protocol 3 tests:**

  ```bash
  .venv/bin/python -m unittest discover -s tests -p 'test_community_smoke.py' -v
  .venv/bin/python -m unittest discover -s tests -p 'test_protocol_v3.py' -v
  ```

- **Broader local verification:** `bash check.sh`.
- **Browser checks:** run `python -m playwright install chromium`, then
  `python tests/browser/dashboard.py -v`.
  - Linux browser system dependencies may need to be provisioned separately.
  - A browser launch failure is not a test pass.
  - On Windows the browser test uses an installed Edge browser.

The source archive also includes the firmware, native tests and research
documentation. The wheels contain the host package and the static dashboard assets,
not an ESP32 firmware image.

## 4. Software-only evaluation

The explicit simulator runs the real host parser over a Linux PTY:

```sh
pulsebridge simulate --seconds 30
```

The simulator is never selected implicitly. Its output is labelled SIMULATED and is
not evidence of ESP32-to-Pi USB latency. A failed physical input is never silently
replaced by the simulator.

## 5. Physical ESP32 setup

The canonical firmware is `firmware/PulseBridgeESP32/PulseBridgeESP32.ino`. Select the
exact supported board profile in `firmware/PulseBridgeESP32/board_config.h`; do not
guess a target. Compile and upload with an appropriate ESP32 Arduino environment,
then follow [START_HERE.md](START_HERE.md) and [USB setup](docs/USB_SETUP.md).

- Use a data-capable USB cable.
- Close Arduino Serial Monitor and any other process that owns the serial port.

Then run:

```sh
pulsebridge run --board-profile 1 --port /dev/ttyUSB0
```

Replace the profile number and port with your own.

## 6. Raspberry Pi

`setup_pi.sh`:
- creates `.venv` when needed;
- installs `requirements.txt`;
- checks `dialout` membership;
- lists serial ports.

```bash
bash setup_pi.sh
```

If the script adds your user to `dialout`, log out and back in before retrying serial
access.

- **64-bit Raspberry Pi OS (aarch64):** can use the ARM64 wheel.
- **32-bit Raspberry Pi OS:** uses the pure wheel.

V8.4 has not been physically validated on a Raspberry Pi. That validation is deferred
(see [V8.4 status](docs/V84_STATUS.md)).

## Uninstall

```sh
python -m pip uninstall pulsebridge-community
```

Run evidence directories (`runs/`) are user data, and uninstalling does not remove
them.

## Scope

This repository is the focused Community Edition. It does not require or include the
private V8 workstation server, brokerage runtime, hosted AI provider or autonomous
deployment system. Before publishing physical benchmark numbers, follow
[BENCHMARK_METHODOLOGY.md](BENCHMARK_METHODOLOGY.md) and
[HARDWARE_VALIDATION_CHECKLIST.md](HARDWARE_VALIDATION_CHECKLIST.md).
