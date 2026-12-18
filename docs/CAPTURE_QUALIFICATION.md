# Qualifying the capture engines

How to repeat the checks, and what each one can and cannot show. Run everything from
a source checkout with `python -m pip install '.[test]'`. The results so far are in
[status](V84_STATUS.md); a command listed here is not a claim that it has passed on
your platform.

## 1. Software checks on any Linux machine

```sh
uname -m; getconf LONG_BIT                # aarch64 and 64 are needed on a Raspberry Pi
python native/build.py                    # prints the library's SHA-256
python -c "import pi; print(pi.capture_engines())"
PB_TEST_REQUIRE_NATIVE=1 python -m unittest tests.test_capture_engines -v
PB_TEST_DIFFERENTIAL=0:2000 python -m unittest tests.test_capture_engines.DifferentialTests
python tools/capture_engine_checks.py --out checks.json    # sanitizers, planted defects, coverage
```

`PB_TEST_REQUIRE_NATIVE=1` turns a missing compiler into a failure, so a run cannot
pass by skipping the native engine. `PB_TEST_DIFFERENTIAL=first:count` selects
seeds; a failure names the seed that repeats it. These test switches were called
`PULSEBRIDGE_REQUIRE_NATIVE` and `PULSEBRIDGE_DIFFERENTIAL` before. The client reads
every `PULSEBRIDGE_*` variable as its configuration and refuses unknown names, so the
old names made every test that runs a command fail. The tests now refuse the old names.

`tools/capture_engine_checks.py --only defects --select TEXT` runs only the planted
defects whose name contains `TEXT`, for example `--select Python:`.

With the library in `pi/`, the default engine is the native one. Run the whole suite
twice, with and without it, to cover both defaults:

```sh
python -m unittest discover -s tests -p 'test_*.py'
rm pi/libpulsebridge_capture.so
python -m unittest discover -s tests -p 'test_*.py'
```

A Raspberry Pi 3 can run a 32-bit or a 64-bit system. The native engine does not
support 32-bit systems; they use the Python engine.

## 2. Performance

The V8.4 limits compare active capture with no capture: at most 15% lower read
throughput and at most 30% more CPU time, including stopping and flushing. The measure
is the one-sided 95% upper bound of the paired median. Use an otherwise idle machine on
mains power, with a fixed CPU frequency where possible.

```sh
export TMPDIR=/path/on/the/disk/to/test        # /tmp is often a RAM disk
python tools/capture_benchmark.py run --rounds 72 --samples 1500 --out bench.jsonl
python tools/capture_benchmark.py run --mode offer --rounds 24 --samples 3000 --out offer.jsonl
python tools/capture_benchmark.py report bench.jsonl
```

The arm `none-again` repeats the run without capture. If its loss is not close to zero,
the machine is too noisy to decide anything. Emulated runs have no performance meaning.

Each block of four rounds runs every arm once in every position (`--order balanced`, the
default, so `--rounds` must be a multiple of 4), and each session begins with one warm-up
run per arm that the report leaves out. The report also gives each arm's loss by its
position in the round. That breakdown is for reading only: the acceptance bound still
uses every round. If the first position is much worse, that is a first-capture cost and
belongs in the qualification notes, not a reason to drop rounds.

## 3. With a device

Flash the firmware and find the port as described in [USB setup](USB_SETUP.md). These
commands only request and read signals.

```sh
python tools/capture_benchmark.py run --port /dev/ttyUSB0 --rounds 24 --samples 1500 --out device.jsonl
python tools/capture_endurance.py run --engine native --port /dev/ttyUSB0 --seconds 3600 --out device-1h.jsonl
```

A device that answers more slowly than the simulator leaves the capture a smaller
share, so simulator percentages do not carry over in either direction. Record
`vcgencmd get_throttled` before and after on a Raspberry Pi; any value but `0x0`
makes the timing unusable.

Then, by hand, once per engine:

1. Start `pulsebridge capture record` and unplug the device. The command must end with a
   connection error, or reconnect; `pulsebridge capture verify` must never call a
   cut-off capture complete.
2. Press Ctrl+C during a recording. The file must verify as complete or be reported as
   incomplete, matching the command's own message.

## 4. Endurance

```sh
python tools/capture_endurance.py run --engine native --seconds 600 --out endurance.jsonl    # smoke
```

Use 3600, 14400, 43200 and 86400 seconds for the longer stages. Run both engines. The
same command resumes a stopped log, and `--seconds` is the total. Every capture is
verified, every tenth cycle kills the capturing process and recovers its file, and the
run ends at the first lost sample, leaked thread or file, or changed source byte.
Check the `rss_kib` trend with `report`.

Do not run the long stages on a machine with known memory errors: a failure there
could not be attributed, and neither could a pass.

A killed process loses what was not yet written to the operating system. It does not
test power loss, and nothing here does.
