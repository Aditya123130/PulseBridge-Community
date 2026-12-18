# Quickstart

## Software only: no hardware needed

PulseBridge is not on PyPI. Install the release wheel for your platform from the
[V8.4.0 release](https://github.com/Aditya123130/PulseBridge-Community/releases/tag/v8.4.0-community).
This example is for Linux x86-64 with Python 3.10–3.14:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install https://github.com/Aditya123130/PulseBridge-Community/releases/download/v8.4.0-community/pulsebridge_community-8.4.0-py3-none-manylinux_2_28_x86_64.whl
pulsebridge --version
pulsebridge capture engines
pulsebridge simulate --seconds 30
```

For other platforms, change the wheel:
- **Linux ARM64:** `pulsebridge_community-8.4.0-py3-none-manylinux_2_28_aarch64.whl`
- **Anything else:** the pure `pulsebridge_community-8.4.0-py3-none-any.whl`, which
  uses the Python capture engine.

`pulsebridge capture engines` shows which capture engine `auto` will use.
`pulsebridge simulate` runs the explicit software fixture through the real host parser
and serves the dashboard locally. Its output is labelled SIMULATED and is not a
measurement of physical ESP32 USB latency.

Next steps:
- [CLI](docs/CLI.md) for capture, replay, faults, diagnostics and evidence commands;
- [Studio](docs/STUDIO.md) for the browser workspace;
- [SDK](docs/SDK.md) for Python use.

## From source

```sh
git clone https://github.com/Aditya123130/PulseBridge-Community.git
cd PulseBridge-Community
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[test]'
.venv/bin/python -m unittest discover -s tests -p 'test_protocol_v3.py' -v
```

## Physical hardware

Follow [START_HERE.md](START_HERE.md):
1. Select your exact ESP32 board profile in `firmware/PulseBridgeESP32/board_config.h`.
2. Compile and upload the firmware.
3. Follow [USB setup](docs/USB_SETUP.md).

Before publishing latency numbers, follow
[BENCHMARK_METHODOLOGY.md](BENCHMARK_METHODOLOGY.md) and
[HARDWARE_VALIDATION_CHECKLIST.md](HARDWARE_VALIDATION_CHECKLIST.md).
