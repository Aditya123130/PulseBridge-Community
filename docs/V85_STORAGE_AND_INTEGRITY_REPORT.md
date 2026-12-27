# V8.5 storage and integrity report

The storage the V8.5 campaign used, what it left behind, and the integrity checks on the
repository and the development machine. Measured on 2026-12-20, at candidate 2b2ea5c.

## 1. Physical storage

| Measure | Campaign start (2026-12-18) | 2026-12-20 |
|---|---|---|
| Windows C: free (physical SSD) | 77 GiB | 68.9 GiB |
| Ubuntu (WSL) filesystem free | — | 850 GiB of 1,007 GiB (virtual; not physical space) |

C: free space is in the 50–75 GiB "monitor" band. The campaign's own directories,
listed below, total under 400 MiB. That does not account for the 8 GiB fall in C: free
space, and this report does not attribute the rest. No WSL virtual disk maintenance
(trim, compaction or resizing) was done, and none is proposed.

## 2. What the campaign created

| Path (Ubuntu home) | Size | Kind | Disposition |
|---|---|---|---|
| `pulsebridge-v85-low-latency/` | 9.0 MiB | V8.5 worktree (shares the main repository's objects; no clone) | Keep: active branch |
| `pulsebridge-v85-low-latency/build/` | 760 KiB | Native build output, reproducible | Disposable, too small to be worth removing now |
| `pulsebridge-v85-low-latency/tests/.hypothesis/` | 184 KiB | Property-test example cache | Disposable; ignored by Git |
| `pulsebridge-v85-env/` | 31 MiB | Python 3.14 environment for the campaign | Keep until the release decision |
| `pulsebridge-v85-evidence/` | 4.4 MiB | Raw evidence, scripts, checkpoint | Keep: hashes in the [raw evidence manifest](V85_BENCHMARK_RAW_EVIDENCE_MANIFEST.md) |
| `pulsebridge-community-quality-env/` | 315 MiB | Shared quality environment (ruff, pyright, Playwright), created before V8.5 | Reused, not created by V8.5 |

The comparison runs used temporary worktrees of V8.4 (4898118), which their scripts
removed on exit. None remains. The main repository's object store is 9.5 MiB.

**Cleanup proposal: none.** Everything disposable is under 1 MiB. After the release
decision, `pulsebridge-v85-env/` and `build/` can be removed and rebuilt on demand from
`pyproject.toml` and `native/build.py`.

## 3. Repository integrity

| Check | Result |
|---|---|
| `git fsck --connectivity-only` on the shared repository | Exit 0, no missing or broken objects |
| Worktrees | `git worktree list` showed 26 entries at the start (main checkout plus 25). Now 27: the same 26, all present and none prunable, plus the V8.5 worktree |
| Main checkout | Left as found: on `main`, with its uncommitted changes (57 status entries now). Not modified by this campaign |
| V8.4 and earlier tags | Unchanged. `v8.4.0-community` still resolves to 636ee76 |
| Branch history | Linear on top of `origin/main` 4898118, no merges, no rewritten history, only non-force pushes |
| `tools/repository_integrity.py` | Passes on the committed tree of every commit pushed after V85-D16 (run by `integrity_committed.sh`) |
| Licence | `LICENSE` unchanged since V8.4; the GitHub licence API reports Apache-2.0 |

## 4. Development-machine integrity

The campaign's stop conditions are a new memory error, a new crash, a new filesystem
checksum error or new Git object corruption. The kernel log from 2026-12-18 to
2026-12-20 shows none of them:

- **EDAC:** only the driver's version banner, logged at each WSL start. No error records.
- **ext4 on the Ubuntu disk (`sdd`):** each mount logs that the filesystem has an error
  recorded and that `e2fsck` is recommended. There is **one** recorded error, from
  **2026-11-29 06:24:46 UTC**, in a directory block (`htree_dirblock_to_tree`, inode
  815443). That is three weeks before this campaign started. The error count stayed at 1
  on every mount during the campaign, and no new ext4 error was logged.
- **Git:** fsck is clean (above), and every evidence file listed in the manifest was
  hashed when it was written.

The pre-existing ext4 error is **not** a campaign stop condition, because it is not new.
It is still an open owner item, and no repair was attempted: an `e2fsck` of the WSL disk
needs the distribution stopped, and repairs need the owner's approval. A bounded search
of the home directory for inode 815443 timed out at 90 seconds and was not repeated, so
which directory holds the damaged block is unknown. The Git connectivity check, the
builds and the test runs show no sign of damage to the campaign's files, but they do not
prove the block lies elsewhere.
