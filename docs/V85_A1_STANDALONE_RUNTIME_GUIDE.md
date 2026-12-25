# V8.5 stage A1: standalone runtime guide

`pulsebridge-runtime` runs one session and prints a JSON summary. It needs Linux and the C library.
It does not need Python.

This guide uses the synthetic device: a software fixture in the same process. Its samples are not
hardware measurements, and every output says `software_fixture`. **For a serial port, see the
[serial guide](V85_A2_NATIVE_SERIAL_USER_GUIDE.md)** (stage A2).

## Build

Needs g++ or clang++ with C++20. The build script uses Python; the result does not.

```bash
python native/build.py --runtime --out build/runtime
build/runtime/pulsebridge-runtime --version
```

Since stage A6 the native wheel contains the program too: `python -m pulsebridge.native_sdk` prints its
path. `--sdk` instead of `--runtime` builds it with the headers for [C++](V85_A6_CPP_SDK.md).

Two builds of the same source with the same compiler are byte-identical. The files need a C library
at least as new as the one of the build machine.

## Commands (A6)

```bash
pulsebridge-runtime demo                             # software device, 20 samples
pulsebridge-runtime connect /dev/ttyUSB0             # a device, until Ctrl-C
pulsebridge-runtime capture run.jsonl --port /dev/ttyUSB0 --events 1000
pulsebridge-runtime doctor --port /dev/ttyUSB0       # is everything working?
pulsebridge-runtime config --workload burst          # the configuration that would run; runs nothing
pulsebridge-runtime version --json
```

- `demo`, `connect` and `capture` send ten requests per second unless a workload is given.
- They print text. `--json` gives the output described below, `--quiet` only the summary.
- `capture` without `--port` records the software device. It never replaces a file.
- `doctor` checks the runtime, a session and a capture in a temporary directory it removes, and with
  `--port` a session on the port. It exits with 4 if a check fails.
- There is no `verify`. That needs the full capture reader, which exists only in Python until V8.6:
  use `pulsebridge capture verify --input FILE`.

Without a command the program works as before, with JSON output.

## Run

```bash
# 10,000 exchanges as fast as they go
pulsebridge-runtime --events 10000

# The burst workload of the workload study, with every sample and a capture
pulsebridge-runtime --workload burst --samples --capture run.jsonl > samples.jsonl

# A schedule: one nondecreasing offset in nanoseconds per line
pulsebridge-runtime --schedule times.txt

# A faulty link
pulsebridge-runtime --events 1000 --drop-every 50 --corrupt-every 70 --timeout-ms 5
```

`--help` lists every option. The Python tools read the capture as any other:

```bash
pulsebridge capture inspect run.jsonl
```

| Workload | Meaning |
|---|---|
| `closed` (default) | The next request leaves when the previous exchange ends |
| `low-rate` | 200 requests, 50 ms apart |
| `burst` | 4,000 requests: 250 every 250 ms, 50 µs apart |
| `overload` | 6,000 requests: 2,000 at once every second |

A workload other than `closed` keeps its schedule. A late request is sent at once, and
`metrics.lateness` shows how late.

## Output

- `--samples` prints one JSON line per sample.
- The last line is the summary: outcome, reason, counts, capture state and metrics.
- A histogram bucket *k* counts durations from 2^(k−1) up to 2^k ns.
- A slow reader does not slow acquisition. When the queue (`--queue`, 256) is full, new samples are
  dropped and counted in `dropped`. The capture is not affected.
- The capture queue (`--capture-queue`, 1,024) never drops silently. If the disk or CPU falls that far
  behind, the capture ends with `queue_limit` and the outcome is `incomplete`. An unpaced `closed`
  workload can do that on a slow machine.

## Stop

The first SIGINT or SIGTERM stops the session and writes what is queued. The second cancels it.
A signal that arrives while the session is still starting ends the start at once (since stage A2).

| Exit status | Meaning |
|---|---|
| 0 | Complete |
| 1 | The output could not be written |
| 2 | Usage error |
| 3 | Cancelled |
| 4 | Failed; the reason is on standard error and in the summary |
| 5 | The session ended normally, the capture is incomplete |

## Use the library from C

```c
#include <pb_runtime.h>

pb_rt_config config;
pb_runtime *runtime;
if (pb_rt_abi_version() != PB_RT_ABI_VERSION) return 1;
pb_rt_config_init(&config, sizeof config);
config.max_events = 1000;
if (pb_rt_create(&config, sizeof config, &runtime) != 0) return 1;
if (pb_rt_start(runtime) == 0) {
    pb_rt_sample samples[64];
    uint32_t count;
    while (pb_rt_read(runtime, samples, sizeof samples[0], 64, -1, &count) == 0) {
        /* use count samples */
    }
}
pb_rt_wait(runtime, -1);
pb_rt_destroy(runtime);
```

```bash
cc -std=c11 -Inative host.c build/runtime/libpulsebridge_runtime.so -Wl,-rpath,build/runtime -o host
```

`tests/native/runtime_consumer.c` is a complete example. The rules are in the
[ABI specification](V85_A1_C_ABI_SPECIFICATION.md).

## Limits

No reconnect, no replay input, no capture verification, one session per runtime, Linux only.
The A6 additions have not run on ARM64 yet, and no person outside the project has reviewed them.
