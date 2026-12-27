# V8.5 stage A3: storage inventory

Measured on 2026-12-22 on the development laptop (Windows 11, Ubuntu under WSL 2). **Nothing was deleted, moved,
trimmed or compacted.** Every A3 build ran in a bounded temporary directory (`/tmp/pb-a3-*`, or the test's own
temporary directory) that was removed when it ended.

## Physical and virtual storage

| Measure | Value | Note |
|---|---|---|
| Windows C: free, at the start of A3 | 49 GiB | Physical SSD |
| C: free, lowest seen during A3 | 12.3 GiB | Caused by other workloads (below); A3 work paused large steps |
| C: free, at the end of the implementation work | 24.9 GiB | In the 10–25 GiB band of the storage policy: no large builds or SDK downloads |
| Ubuntu virtual disk (`ext4.vhdx`), host allocation | 178.13 GiB | Grows, never shrinks by itself; not compacted (policy §10) |
| Ubuntu filesystem, used | 167–172 GiB | Guest view; changes while other projects run |
| `D:` | — | Backed by a virtual disk on C:; not independent storage |

The drop of C: during A3 did not come from A3. The VHDX grew while other projects' workloads ran (below). A3's own
peak use was under 1 GiB of temporary build directories at a time.

## Largest consumers seen, classified

Classes: **E** essential source, **Q** qualification evidence, **R** rebuildable, **S** shared dependency,
**T** unnecessary temporary, **U** unknown owner or purpose.

| Path (Ubuntu) | Size | Class | Owner / note |
|---|---|---|---|
| `~/.local/share/opensilicon-accelerate` | 13 GiB | S/R | OpenSilicon builds; protected project, not inspected further |
| `~/v3b` | growing during A3 | U | A Zephyr Twister campaign of another session (cmake from `~/codex-lvgl-tools`); running, left alone |
| `~/codex-zephyr-roam/zephyr*` | not measured (would need a full scan) | E/S | Canonical Zephyr workspace; protected, not modified |
| `~/codex-lvgl-tools` | 2.2 GiB | S | Tools of the campaign above |
| `~/claude-pr128697-review` | 1.2 GiB | U | Another review; not PulseBridge |
| `~/codex-lvgl-async` | 492 MiB | U | Not PulseBridge |
| `~/LinuxForge-preview` | 366 MiB | E | Protected project |
| Docker | 500 MiB | S | |
| `~/pulsebridge-v85-evidence` | 835 MiB (A2 335 MiB) | Q | Raw V8.5 evidence; kept |
| `~/pulsebridge-v85-low-latency` (worktree) | 11 MiB | E | A3 source |
| `~/pulsebridge-v85-env` | Python 3.14 environment | S | Reused, nothing installed in A3 |
| `~/pulsebridge-community-quality` | main checkout, dirty | E | Not touched |

## Storage readiness

- A3's own needs are small: one native build is a few MiB, a sanitizer build tens of MiB, all temporary.
- With 24.9 GiB free the remaining A3 steps (gate, sanitizer builds, benchmarks) fit. A drop below 10 GiB stops them.
- **No cleanup is proposed for PulseBridge.** Candidates elsewhere (`~/claude-pr128697-review`, `~/codex-lvgl-async`,
  finished Twister outputs under `~/v3b`) belong to other work; they need their owners' decision and are listed only.
- The VHDX keeps space freed inside Ubuntu. Recovering it needs a compaction, which the policy reserves for a separate,
  explicit approval with rollback protection.

## At the end of the stage

| Measure | Value | Note |
|---|---|---|
| Windows C: free | 92.8 GiB | Above 75 GiB. The rise from 24.9 GiB comes from cleanup outside this campaign, not from A3 |
| Ubuntu virtual disk (`ext4.vhdx`), host allocation | 104.39 GiB | Was 178.13 GiB; reduced outside this campaign. A3 did not trim or compact it |
| Ubuntu filesystem, used | 68 GiB | Guest view |
| A3 raw evidence (`~/pulsebridge-v85-evidence/a3`) | 64 MiB | Kept: original evidence |
| Temporary A2 exports (`/tmp/pb-a3-*`) | None left | Removed by the benchmark scripts after each run |

A3 deleted nothing outside its own temporary directories and proposes no cleanup.
