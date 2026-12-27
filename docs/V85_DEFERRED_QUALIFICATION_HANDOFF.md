# V8.5 deferred qualification handoff

Status: **none of the items below has been run for V8.5, and none is claimed as passed.**
Each needs hardware, a controlled host, wall-clock time or a person that this campaign
did not have. This document is the runbook for whoever runs them.

Every item names:
- the gate it belongs to, from the [master plan](V85_MASTER_PLAN_TRACEABILITY_MATRIX.md);
- what to run;
- what counts as a pass;
- what to keep as evidence.

Run every item on the frozen release-candidate commit. Record that commit with
`git rev-parse HEAD` and `git status --porcelain`, both kept in the evidence.

## Before any item

- Use a machine with no known memory errors. A failure on such a machine cannot be
  attributed, and neither can a pass. The campaign laptop is not suitable for G5 or for
  endurance (see the storage and integrity report).
- Install from the staged wheel for the platform, or build in a clean checkout:
  `python native/build.py` for the capture engine, and the data plane build used by
  `tools/dataplane_checks.py`.
- Check that both engines load: `python -c "from pi.capture_selection import capture_engines; print(capture_engines())"`
  must report `native: True`, unless the item is about the Python engine only.

## D1 — Dedicated-host formal performance (G5)

The campaign figures are from one WSL2 laptop and are provisional. A G5 result needs an
otherwise idle machine on mains power, with a fixed CPU frequency where possible,
and no other workloads.

1. **Capture loss and CPU, per wake policy** (method as in [CAPTURE_QUALIFICATION.md §2](CAPTURE_QUALIFICATION.md#2-performance)):
   ```sh
   export TMPDIR=/path/on/the/disk/to/test
   for wake in immediate batch:16:2000 batch:64:10000 adaptive:64:10000; do
     python tools/capture_benchmark.py run --rounds 72 --samples 1500 --wake "$wake" --out "client-$wake.jsonl"
     python tools/capture_benchmark.py report "client-$wake.jsonl"
   done
   ```
   Pass: the native engine meets the mandatory screens. The one-sided 95 % upper bound
   of the paired median must be at most 15 % throughput loss and at most 30 % extra CPU.
   Report the preferred (10 %) and stretch (5 %) levels as well. The Python engine's
   result is reported against the same screens; it is not expected to meet the 15 %
   screen (open owner decision). The `none-again` arm must be close to zero, or the host
   is too noisy and the run does not count.
2. **Data plane gains.** Run the host-path benchmark at the candidate and at V8.4
   (4898118) on the same day, with the same arguments:
   `tools/hostpath_bench.py --captures off,python,native --events 30000 --warmup 3000 --blocks 6`.
   The procedure, including the two adjustments the V8.4 tree needs, is in the
   performance comparison report. Pass: capture-off
   throughput, CPU, p50 and p99 are no worse than the provisional V8.5 figures in
   [V85_PERFORMANCE_COMPARISON_REPORT.md](V85_PERFORMANCE_COMPARISON_REPORT.md) by more
   than their block-to-block spread.
3. **M15 repetition.** Repeat the pre-registered study unchanged:
   `python tools/workload_study.py run --seed 8515 --rounds 8 --out runs.jsonl`, then
   `python tools/workload_study.py report runs.jsonl`. Pass means the same hypothesis
   outcomes, with no workload flagged late in more than 1 % of arrivals. A different
   outcome is reported as a result, not as a failure.
4. **V85-D13 repetition.** The Python-engine burst cells were flagged late in every run.
   The producer could not keep the arrival schedule under the GIL. Repeat
   `--workloads burst --engines python` on the dedicated host. If the cells are still
   flagged, the burst result for the Python engine stays unreported, as now.

Keep: every `.jsonl`, the reports, `lscpu`, the CPU governor and frequency, and the
kernel and Python versions.

## D2 — Physical devices (G7)

The ESP32 firmware build is checked by the hosted `target-firmware` job, which runs on
manual dispatch only. No device was attached during the campaign.

1. Flash the firmware and find the port, as in [USB_SETUP.md](USB_SETUP.md).
2. On a Raspberry Pi (ARM64) and on an x86-64 host, with each capture engine:
   ```sh
   python tools/capture_benchmark.py run --port /dev/ttyUSB0 --rounds 24 --samples 1500 --out device.jsonl
   python tools/capture_endurance.py run --engine native --port /dev/ttyUSB0 --seconds 3600 --out device-1h.jsonl
   ```
   On the Pi, record `vcgencmd get_throttled` before and after. Any value but `0x0` makes
   the timing unusable.
3. Do the two manual checks in [CAPTURE_QUALIFICATION.md §3](CAPTURE_QUALIFICATION.md#3-with-a-device),
   once per engine: unplug during a recording, and Ctrl+C during a recording.
4. With the device, run `tools/hostpath_bench.py` once with each data plane engine. The
   result is a device measurement and is reported separately from the loopback figures.

Pass:
- no lost sample and no unverifiable capture;
- the unplug and Ctrl+C checks behave as documented;
- both data plane engines accept the same frames (the native data plane is ABI 1 on
  ARM64 too).

The hosted ARM64 jobs run on GitHub's native ARM64 runners, not on a Pi or with a
device attached.

## D3 — Endurance E2 (6 h) and E3 (24 h)

E1 (one hour per engine, x86-64) runs in the hosted `software-qualification` workflow
when it is dispatched with `endurance: true`. E2 and E3 need a dedicated machine:

```sh
python tools/capture_endurance.py run --engine native --seconds 21600 --interval 60 --out e2-native.jsonl
python tools/endurance_criteria.py E2 e2-native.jsonl --out e2-native.json
python tools/capture_endurance.py run --engine native --seconds 86400 --interval 60 --out e3-native.jsonl
python tools/endurance_criteria.py E3 e3-native.jsonl --out e3-native.json
```

Repeat with `--engine python`. Run each engine under `immediate` and under the wake policy
the owner chooses, if one is chosen. The same command resumes a stopped log.

Pass:
- RSS after warm-up grows by less than 2 MiB;
- no failure, lost sample, leaked thread or file, or changed source byte.

`endurance_criteria.py` also applies the E1 slope bound to E2 and E3, which is the stricter
reading. Whether that bound applies is an open owner decision.

## D4 — Power loss

Nothing in the project tests power loss. A killed process loses only what was not yet
written to the operating system, and that case is tested. A power cut can also lose what
the operating system had not written to the device.

Procedure for a physical rig:
- record with `fsync` on and with it off;
- cut power at random points, using a switched outlet under script control;
- after restart, run `pulsebridge capture verify --input FILE` on every file.

Pass:
- every file either verifies as complete, or is reported as incomplete with a verifiable
  prefix;
- no file is reported complete with missing records;
- with `fsync` on, every record acknowledged as synced is present.

## D5 — Independent review

The plan requires an independent external review before release. Nobody outside the
campaign has reviewed V8.5. Suggested scope, in order of risk:
1. `native/capture_engine.cpp`: the batch swap, the wake policies and the lock discipline;
2. `native/dataplane.cpp`;
3. the ctypes boundary (`pi/_capture_native.py` and the data plane binding);
4. the overload and accounting rules
   ([V85_QUEUE_AND_OWNERSHIP_CONTRACT.md](V85_QUEUE_AND_OWNERSHIP_CONTRACT.md)).

Keep the reviewer's findings in the defect register, with their identity and scope as
they wish them recorded.

## What is not deferred

These ran during the campaign and are reported elsewhere. They do not replace any item
above:
- the full local suite;
- the hosted matrix;
- ASan/UBSan and TSan with planted controls;
- the fuzz target;
- the cross-engine differential;
- the queue model;
- the M15 study on the campaign host.

See [V85_VERIFICATION_REPORT.md](V85_VERIFICATION_REPORT.md) and
[V85_HOSTED_CI_REPORT.md](V85_HOSTED_CI_REPORT.md).
