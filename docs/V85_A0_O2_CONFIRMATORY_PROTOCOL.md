# V8.5 A0 — O2 confirmatory run protocol (declared before execution)

Owner decision: option A, one predeclared confirmatory run on a quiet machine. This file is
committed before the run. Nothing in it is changed after the run starts.

## What is measured

Exactly one campaign, unchanged from the earlier O2 runs and M08:

```
python tools/capture_benchmark.py run --mode client --samples 1500 --rounds 12 --seed 85 \
    --wake default --out default-confirm.jsonl
python tools/capture_benchmark.py report default-confirm.jsonl
```

- Ordering, warm-up, workload, payload, capture format and durability: as implemented in
  `tools/capture_benchmark.py` at the frozen commit. Python runs its default (`batch`, 64 records,
  10 ms), and native runs its default (`immediate`).
- Statistic: the tool's one-sided 95 % bound of the paired median (bootstrap over the 12 rounds,
  seed 840204, 20,000 resamples).
- Frozen implementation: the commit that adds this file. Its code is identical to `33da300`
  (tree `eb705515`); only this document is added.

## Decision

- **PASS (provisional, exploratory)** when, for the Python engine, the throughput-loss bound is at
  most 15 % and both CPU-overhead bounds are at most 30 %.
- **FAIL** otherwise.
- The decision uses the **unrounded** bound. The tool rounds to two decimals before its own
  `within` flag; `o2c_evaluate.py` recomputes the same statistic from the same raw rounds without
  rounding. If the two disagree, the unrounded value governs.
- Native results are reported against the same limits.
- Every round is kept and used. No round is removed for its value. The earlier failed runs
  (r1, r2, r4) and the invalid r3 stay on record and are not superseded.
- In every case, formal dedicated-host performance qualification remains deferred.

## Validity: the run is INVALID if any of these holds

Checked by monitors that sample every 10 s for the whole run, plus checks before and after.

1. **Source.** HEAD is not the frozen commit, the working tree is not clean, or the native
   library's SHA-256 differs between before and after.
2. **Completeness.** The tool exits non-zero, or the report has fewer than 12 complete rounds
   with all four arms.
3. **WSL load.** A process outside the benchmark's process tree uses more than 50 % of one CPU
   averaged over the run, or more than 100 % of one CPU in two consecutive samples.
4. **Windows load.** The same two rules for each Windows application (all processes with the same
   name, summed), excluding the WSL virtual machine
   process (`vmmem` / `vmmemWSL`, which contains the benchmark) and the idle process.
5. **Power.** The machine is not on AC power at any sample, or the active power scheme changes.
6. **Host integrity.** Any of these appears after the preparation baseline:
   - a new WHEA-Logger event, a bugcheck, Kernel-Power 41 or EventLog 6008;
   - a new WSL kernel message matching `EXT4-fs error`, `I/O error`, `Machine check`, `mce:`,
     `BUG:` or `Oops`;
   - a change in an ext4 `errors_count` (sdd is 1 at baseline, pre-existing, owner item O7);
   - a `git fsck` failure after the run.

   A failure under item 6 also stops all further work and is reported. It is never repaired.

The following are **not** validity criteria: the value of any round, the spread of the
`none-again` control arm, and load average. If the run is invalid, it is recorded as INVALID with
its reason. It is not rerun automatically.

## Procedure files (campaign evidence archive, `scripts/`), SHA-256 at declaration

```
c946fe78ef2cba1ae6efc97e4315ff234b040b18f5e0fbc5b0f54e55c77f75e1  o2c_run.sh
417c64f77ace8c720ecc44b8cf4dc7adf735a41abc73ff231bd022914a50e76b  o2c_evaluate.py
6e43064f79870a16c31aed4b781914c8e89ee2c762595bcdb8e9eefca9789a0e  o2c_monitor_wsl.py
c61c3a96f20f433cbd63b89db9ea8495ee994cda4db3296bae92ba512e84e9b9  o2c_monitor_win.ps1
0a09fc0b4ab30a1fee00899d884c3cc6eff0eaf91ef8e72eed5f3b3de24ee3e9  o2c_health.sh
da95afb1904f927dfac172d6c61ad99e36569f1dc1dd23aa54468a209fccfb5c  o2c_health_win.ps1
```

Amended before execution: `o2c_health_win.ps1` (first declared as `9f9df856...`) counted crash
events outside the requested window; the date filter was corrected. No other file changed.

Order: host snapshots (Windows and WSL, with `git fsck`), owner confirms the desktop is quiet,
the Windows monitor starts, then `o2c_run.sh FROZEN` runs the campaign once (it refuses if a
confirmatory result already exists), then host snapshots again and `o2c_evaluate.py`.
