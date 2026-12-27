# V8.5 stage A2: pseudo-terminal qualification

The transport ran against software devices behind Linux pseudo-terminals. These use the kernel's real
terminal layer and the same system calls as a serial port. **They are not a UART, a USB adapter or an
ESP32, and this is no hardware qualification.**

## Two devices

| Device | Role |
|---|---|
| `native/fixture/pty_device.h`, `pulsebridge-pty-device` | New. C++, follows the firmware's session rules, injects 20 kinds of faults from a seed, records its own timing |
| `pi/simulator.py` | The existing Python simulator, written independently of the new device |

The runtime works with both. The existing Python transport also works with the new device, so the
device is not merely consistent with the new code.

## Results

| Subject | Test | Result |
|---|---|---|
| Open, settings, both session rates | The device refuses requests if the terminal is not raw or has the wrong rate | PASS |
| Bidirectional traffic, bytes counted on both sides | "complete": requests × 14 and replies × 34 bytes | PASS |
| Partial reads and writes, any fragmentation | Splits, fragments, partial writes | PASS |
| Bursts, pauses, jitter | Differential seeds; burst workload | PASS |
| Stop in every wait | Recovery wait, handshake, idle wait, reply, partial frame, blocked write | PASS |
| Hangup | In a frame, between frames, in the handshake, while idle, together with a stop | PASS |
| Device that never reads | The write waits until its deadline or a stop | PASS |
| Repeated sessions | 60 rounds on one port, several ports at once; descriptors and threads constant | PASS |
| Injected errors | `open`, `flock`, `tcsetattr`, `read`, `write`: each made to fail | PASS |
| No root | All tests run as a normal user | PASS |

## What pseudo-terminals cannot show

| Not tested | Consequence |
|---|---|
| Baud rate, bit timing, framing and parity errors, line noise | The rate is only a number here. Throughput is not that of a line |
| DTR and RTS, board reset on opening | The calls are made, and a pseudo-terminal ignores them |
| USB: latency timer, packet sizes, unplugging | Real latency will be higher; an unplugged adapter may report other errors |
| Drivers that refuse a rate or block | Only simulated by injected errors |
| The ESP32 firmware running on a board | The five firmware profiles are compiled, not run |
| `source_kind` `physical_usb` | Follows from the device number; never observed |
| Stability over hours | DEFERRED |
