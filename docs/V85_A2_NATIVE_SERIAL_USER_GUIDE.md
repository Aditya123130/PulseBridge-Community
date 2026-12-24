# V8.5 stage A2: native serial guide

`pulsebridge-runtime --port` runs one session with a PulseBridge device on a Linux serial port. It
needs no Python and no root. **It has been tested with software devices only, not with a board.** It
is part of the unreleased V8.5 development, and no package contains it.

## Build

```bash
python native/build.py --runtime --out build/runtime   # the program and library
python native/build.py --device --out build/runtime    # the software device, for trials
```

Python is needed to build, not to run. See the [runtime guide](V85_A1_STANDALONE_RUNTIME_GUIDE.md)
for workloads, output, captures and exit status.

## Try it without hardware

```bash
build/runtime/pulsebridge-pty-device --seconds 60 > device.txt &
sleep 1
build/runtime/pulsebridge-runtime --port "$(head -n 1 device.txt)" --events 1000 --capture run.jsonl
```

The device prints the path of a pseudo-terminal, then a report when it ends. The summary says
`"source_kind":"software_fixture"`. A start takes about 2.3 s, because the firmware needs 2 s to end
an earlier session. The device can also misbehave, with a fixed seed:

```bash
build/runtime/pulsebridge-pty-device --seed 7 --fragment 5 --corrupt-every 20 --drop-every 50
```

`--help` lists all faults.

## With a device

```bash
pulsebridge-runtime --port /dev/ttyUSB0 --periodic 10000000 --duration-ms 60000 --capture run.jsonl
```

A capture takes batches of 16 by default. `--wake immediate` wakes the writer for every record and costs more CPU; see the [baseline](V85_A2_PERFORMANCE_BASELINE.md#cost-of-a-capture).

| Option | Meaning |
|---|---|
| `--port PATH` | The port. Without it, the device is synthetic |
| `--baud N` | 460800 (default) or 921600, as the firmware profile |
| `--board N` | Refuse another board profile; 0 accepts any |
| `--device-seed N` | Restart the device's series with this seed; 0 continues it |

The user needs access to the port, usually through the group `dialout`. Python programs read the
capture as any other: `pulsebridge capture inspect run.jsonl`.

## In C

```c
pb_rt_config_init(&config, sizeof config);
config.transport = PB_RT_TRANSPORT_SERIAL;
config.serial.port = "/dev/ttyUSB0";
config.serial.port_length = (uint32_t)strlen(config.serial.port);
config.required_capabilities = PB_RT_CAP_SERIAL;
```

Everything else is as in the runtime guide. `pb_rt_start` returns when the session runs or has
failed; `pb_rt_request_stop` from another thread ends it early.

## Problems

| Message | Meaning | Try |
|---|---|---|
| `open_failed`, no such file | Wrong path, or unplugged | `ls /dev/serial/by-id/` |
| `open_failed`, permission denied | No access | Join the port's group, log in again |
| `open_failed`, resource busy | Another program has the port | Close the serial monitor |
| `open_failed`, inappropriate ioctl | Not a serial port | Check the path |
| `open_failed`, not supported | The driver refuses the rate | `--baud 460800` |
| `handshake_failed`, timed out | No PulseBridge firmware, or profile `compat` | Check the firmware profile |
| `handshake_failed`, protocol error | Another board | `--board 0` |
| `link_lost`, input/output error | The device went away | Start again |
| `link_lost`, timed out | Three requests without a reply | Look at `crc_errors` in the summary |

## Limits

Linux only. No reconnection, no device discovery, one device per runtime, no profile `compat`.
Details: [configuration](V85_A2_SERIAL_CONFIGURATION_SPEC.md),
[errors](V85_A2_ERROR_AND_CANCELLATION_CONTRACT.md).
