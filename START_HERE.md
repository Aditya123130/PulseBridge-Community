# Start here

PulseBridge Community is the focused public ESP32-to-Linux/Raspberry Pi edition of
PulseBridge. Choose the path that matches what you want to do. The
[documentation index](docs/README.md) lists every guide.

| Path | Go to |
|---|---|
| Try it with no hardware | [Quickstart](QUICKSTART.md) |
| Develop Python or native code | [Contributing](CONTRIBUTING.md), then [Architecture](ARCHITECTURE.md) |
| Run it with an ESP32 and a Linux host or Raspberry Pi | The hardware path below |
| Reproduce or design an experiment | [Research reproducibility](RESEARCH_REPRODUCIBILITY.md) and [Benchmark methodology](BENCHMARK_METHODOLOGY.md) |

## Hardware path

Validate the software first, before making any physical-performance claim.

### 1. Install the host software

Install a release wheel ([Installation](INSTALLATION.md)), or set up a source checkout:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -p 'test_community_smoke.py' -v
.venv/bin/python -m unittest discover -s tests -p 'test_protocol_v3.py' -v
```

### 2. Flash the canonical firmware

The firmware is `firmware/PulseBridgeESP32/PulseBridgeESP32.ino`. Board configuration
is explicit, in `firmware/PulseBridgeESP32/board_config.h`.

Do not guess a board profile. Select the profile that matches your target. The host
validates the board profile reported by the Protocol 3 handshake.

### 3. Connect the hardware

Connect the ESP32 to the Raspberry Pi or Linux host with a data-capable USB cable. The
intended USB-serial path needs no UART jumper wires. On Linux or Raspberry Pi:

```bash
bash setup_pi.sh
.venv/bin/python pi/app.py --list-ports
```

- If `setup_pi.sh` changes your `dialout` membership, log out and back in.
- Close Arduino Serial Monitor and any other program that may already own the serial
  port.

### 4. Understand Protocol 3

Read [PROTOCOL_SPEC.md](PROTOCOL_SPEC.md) before changing transport settings or
interpreting benchmark results. Protocol 3 uses:
- CRC-16/CCITT-FALSE;
- explicit little-endian binary serialization;
- session nonces and request IDs;
- sequence validation;
- bounded recovery behaviour.

### 5. Validate before benchmarking

Software and PTY simulation validate software behaviour; they do not establish
physical ESP32-to-Pi USB latency. Before publishing physical results, complete
[HARDWARE_VALIDATION_CHECKLIST.md](HARDWARE_VALIDATION_CHECKLIST.md) and follow
[BENCHMARK_METHODOLOGY.md](BENCHMARK_METHODOLOGY.md).

V8.4 has not been physically validated on an ESP32 or Raspberry Pi. Independent
hardware reports are welcome; see the open issues.

## Scope

PulseBridge Community is educational and research software. It:
- is not an exchange-grade HFT platform;
- does not claim trading profitability;
- does not include the larger private V8 workstation's brokerage, autonomous
  deployment or hosted-AI subsystems.
