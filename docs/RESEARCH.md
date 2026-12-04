# Community research workflows

These workflows are part of the published V8.3 baseline. Unpublished V8.4 qualification and the unpromoted snapshot experiment are tracked separately in [version-specific status](V84_STATUS.md). Existing commands and SDK behavior are preserved. Read [CLI.md](CLI.md), [EVIDENCE.md](EVIDENCE.md), [STUDIO.md](STUDIO.md), [CAPTURE.md](CAPTURE.md), [REPLAY.md](REPLAY.md), [FAULTS.md](FAULTS.md) and [DIAGNOSTICS.md](DIAGNOSTICS.md).

## Installed SDK workflow

```python
from pulsebridge import (execute_experiment, FaultCampaign, compare_results,
                        export_bundle, verify_bundle, export_records)
from pathlib import Path

# Operator-approved complete capture; decoded logical replay is not raw UART.
source = Path("capture.jsonl")
baseline = execute_experiment(source)
omitted = execute_experiment(source, campaign=FaultCampaign(model="omit", seed=7))
comparison = compare_results(baseline, omitted)
export_bundle("experiment-evidence.json", (baseline, omitted), comparison=comparison)
verification = verify_bundle(Path("experiment-evidence.json").read_bytes())
assert verification["integrity_verified"] and not verification["authenticated"]
export_records(source, "selected-records.json", first=1, last=10)
```

Examples require a real complete capture. Create one explicitly through the SDK or `pulsebridge capture record --backend simulator --boot-wait 0 --samples 5 --seconds 5 --output capture.jsonl`. Simulation must remain labeled. Export is exclusive and rejects existing destinations; never overwrite original evidence. Selected record export is explicit consent to include payloads; ordinary bundles include only allowlisted result/configuration/diagnostic/provenance summaries and never crawl paths or auto-embed capture data.

## Comparison meaning

`ExperimentResult` is immutable, versioned and bounded64KiB. It preserves actual source IDs/SHA256, original source dispositions, output dispositions, configuration, seed, logical clock, observed output hash and diagnosis. Missing metrics are null. Source records and generated outputs are different populations. Omission denominator is eligible original inputs; duplicate amplification numerator is extra admitted outputs, not duplicated input count. Relative change with zero/unknown baseline is unavailable.

`compare_results` labels compatible complete same-workload/configuration results controlled; differences or unavailable provenance/configuration are explicit descriptive reasons. A known controlled workload is not a statistical significance or causal hardware claim. Different software measurements, live/replay, capture-on/off and configuration profiles may be descriptively compared only with named compatible units/populations; missing fields are not invented. Acquisition adapters preserve actual SDK timing/rate definitions and unknown configuration. Generic logical diagnostic observations retain their clock and are never subtracted from a host monotonic timestamp.

Canonical logical fingerprints exclude only newly assigned execution/result/campaign identities, diagnostic observation times and measured process values. Original capture/session/generation, configuration semantics/seed, output payload identity, clock and accounting remain. Full evidence retains excluded provenance. Re-exporting an identical immutable result is byte-identical; independently assigned runs require logical equivalence, not identical UUIDs or wall timings. Fault configuration fingerprints preserve actual replay resource limits alongside the campaign. Existing campaign.spec_sha256 remains unchanged and includes its own campaign UUID.

`compare_captures` uses strict complete snapshots and streaming sequence alignment. Different capture bytes require explicit descriptive=True; positional identity is not proof that re-sequenced records share original input identity. Selected JSON export preserves original IDs/logical ns and explicitly omits the original envelope/hash-chain/footer; it is derived evidence, never a new authentic capture.

## Ownership, bounds and failures

`execute_experiment` uses the actual ReplaySession/FaultSession with a finite deadline(default20s,max300s), hashes consumed outputs incrementally and closes its owned worker. No full output history is retained. `ResearchError.code` is generic. When finite cleanup cannot finish, `ResearchError.owner` retains the resource and provides close(timeout=.5)->bool for cooperative retries. Do not drop a pending owner. No API can forcibly interrupt arbitrary filesystem/custom-transport IO; callers may need to wait for cleanup.

Captured evidence inputs are no-follow anchored private copies, max32MiB. Comparison record scans cap1million per side. Export selects at most10,000 records and max8MiB encoded bytes. Result counters support exact unsigned128 magnitude for imported summaries; this does not raise SDK execution limits. JSON is strict UTF8, duplicate/nonfinite/unknown-schema fields reject, metadata depth16, objectkeys128, arrays10,000. No executable configuration, archive extraction, automatic upload or remote command exists.

An export receipt complete means all documented writes/optionalfsync/close and final identity checks succeeded. It does not imply atomic visibility: a destination may be visible while exclusive writing is in progress. Durable mode requests actual file and directory fsync; it does not prove hardware power-loss resilience. Failed cleanup stays owned and retryable; replacements are not deleted. Same-OS-user malicious interference remains outside the trusted-local sandbox claim.

## Studio integration

The existing Experiments/Evidence views retain at most4 complete/partial result summaries per browser owner, with explicit eviction. Close archives actual consumed-output fingerprints after resource cleanup succeeds;16display previews are not used to reconstruct evidence. Execution counters are the snapshot taken before close, while cleanup_complete reports the separate successful cleanup. Pending counts in a partial snapshot do not describe the later post-close queue. Compare/export accepts only that browser's retained IDs. Artifacts are fixed-name JSON/bundle data via the existing authenticated POST, max40KiB raw to preserve action/envelope limits; oversized results reject rather than truncate. Browser download requested is not proof of OS save completion or durability. Large selected-record exports and general bundle verification are CLI/SDK-only; there is no arbitrary filesystem/download route.

Qualification is tied to exact source revisions: historical V8.3 hosted results do not qualify changed V8.4 code. Physical hardware, additional browser engines, full WCAG, extended endurance and LTS/2.0 remain separately scoped. Dependabot clearance is not inferred from local scanners. Major performance work remainsV8.4; no physical latency improvement or SLA is claimed.

## Raw descriptor close failures

On the qualified Linux target, a late close error can follow descriptor release. Raw descriptor numbers are retired after one close attempt and are never retried: another thread may already own the same number. The operation still reports its close failure rather than a successful export. A retained cleanup owner retries remaining owned work, such as partial-output unlink, temporary cleanup or idempotent Python file-object closure; it does not retry an uncertain released raw number. These are Linux software semantics, not a universal filesystem or power-loss guarantee.
