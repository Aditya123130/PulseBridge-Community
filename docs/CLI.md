# Unified local CLI

The installed `pulsebridge` command retains `run`, `simulate`, `doctor`, `benchmark`, `config`, `devices`, `--version`, and their existing arguments and exit behavior. `python -m pulsebridge.cli` uses the same dispatcher. Existing source-mode `python pi/app.py` and `python -m pulsebridge.app` are unchanged. New research operations use actual SDK implementations; physical acquisition requires hardware. A simulator is labelled simulated evidence.

New research commands print one versioned JSON object to stdout. `--json` is accepted and JSON is also the default. Successful operations have `schema_version: 1`, `ok: true`, `data`. Errors have `ok: false`, `error.code`, and may retain partial `data`. Generic progress/error messages go to stderr. No per-record payload stream is printed. Help remains human-readable. Existing commands keep their prior output formats. Studio startup delegates to the existing human-readable launcher.

## Commands

Use `pulsebridge COMMAND --help` for argument syntax. Each operation accepts only its applicable arguments; irrelevant options reject rather than being silently ignored. Paths are explicit operator-selected local paths. Output parents must already exist. No output is overwritten; no shell, expression evaluation, upload or archive extraction is supported.

```sh
pulsebridge metrics --backend simulator --samples 5 --seconds 10
pulsebridge capture record --backend simulator --samples 20 --seconds 10 --output run.jsonl
pulsebridge capture inspect --input run.jsonl
pulsebridge capture verify --input run.jsonl
pulsebridge capture recover --input interrupted.jsonl --output recovered-prefix.jsonl
pulsebridge capture export --input run.jsonl --first 1 --last 5 --max-records 5 --format json --output selected.json
pulsebridge replay --input run.jsonl --timeout 20 --output baseline.json
pulsebridge fault --input run.jsonl --campaign campaign.json --output fault-result.json
pulsebridge diagnostics analyze --input run.jsonl --output diagnosis.json
pulsebridge diagnostics analyze --result --input fault-result.json
pulsebridge compare --left baseline.json --right fault-result.json --output comparison.json
pulsebridge diagnostics compare --left baseline.json --right fault-result.json
pulsebridge compare --captures --left run.jsonl --right second.jsonl --descriptive
pulsebridge evidence export --input baseline.json --right fault-result.json --comparison comparison.json --output evidence.json
pulsebridge evidence verify --input evidence.json
pulsebridge studio --capture-root ./captures --backend simulator --port 8081
```

`campaign.json` is strict SDK FaultCampaign configuration, for example `{"model":"omit","seed":42,"probability_ppm":1000000}`. Supported models are `none`, `omit`, `duplicate`, `alter`. Parameters retain their existing SDK validation and units. Logical replay is unpaced decoded execution; speed, wall pacing, random seeking and raw UART replay are unsupported.

`metrics` and `capture record` share ClientConfig resolution: defaults, configuration file (`--config`), `PULSEBRIDGE_*` environment, explicit overrides, with each source validated by the SDK. Available explicit overrides are `--backend`, `--port`, `--profile`, `--board-profile`, `--rate`, `--warmup-rate`, `--threshold`, `--boot-wait`. The SDK `timeout` configuration remains available in the configuration file/environment; command `--timeout` is a finite startup/experiment wait in seconds. Defaults preserve serial selection; select `--backend simulator` explicitly for software execution.

Acquisition is foreground and always bounded by `--seconds` (default 10, positive finite, at most 86400). Optional `--samples` is 1–1000000 and must be met before the duration expires or the command reports incomplete. `capture record --max-bytes` bounds the capture at 1–1073741824 bytes (default 268435456), backed by CaptureConfig; configured limits can terminate capture with explicit loss/incomplete accounting. Counts reflect actual SDK capture admissions, which can include records beyond the sample count delivered to the CLI. They are not inferred from printed rows. The sample count also includes samples read after the device opened and before the capture began, which the capture never receives, so a file can hold a few samples fewer than `--samples`; the device sequence inside the file has no gap. Without `--samples`, reaching `--seconds` is the planned end and can complete normally. The underlying capture limit is set five seconds later as a backstop, so a request above 86395 seconds records for 86395 seconds.

`capture inspect` reports actual header/record/footer observations, declared loss and unavailable fields; inspection of an incomplete prefix returns exit4 and does not qualify it for replay. `capture verify` requires strict valid completion. `capture recover` returns a recovery report and writes only a validated prefix; that output remains explicitly incomplete and is not a complete replay input. Recovery uses the existing synchronous SDK operation; arbitrary filesystem work is not immediately interruptible.

`capture export` is an explicit payload selection, bounded by `--first`, `--last` and `--max-records` (default/max 10000). The shared SDK verifies an immutable bounded copy before publishing selected JSON. JSON is the only selected-record/export format implemented in this campaign. CSV, ZIP and other archives are unsupported. The record selection preserves original identities and marks simplified export semantics. Evidence bundles do not automatically include capture payloads.

`replay` and `fault` execute actual SDK sessions, hash consumed outputs incrementally and report source/output accounting separately. Optional `--output` saves the complete result DTO. `diagnostics analyze` executes a capture through the same engine and returns its genuine diagnostic findings. With `--result`, it reports validated retained historical findings; it does not claim fresh evaluation of imported history. `compare` defaults to validated saved results; `--captures` explicitly compares strict capture files. Unknown/different populations are labelled descriptive or rejected by the SDK. No statistical significance or physical timing claim is inferred.

`evidence export` writes a bounded versioned canonical JSON bundle with one result, optional `--right` result and optional `--comparison` report. It includes explicit reproduction metadata and integrity hashes, excludes credentials and arbitrary filesystem content, and never executes reproduction data. `evidence verify` checks the original bytes, strict schema, allowlisted entries, result validation and hashes. Integrity is not authenticated authorship. Imported evidence does not restore live SDK state.

New file exports may accept `--durable` to request actual fsync. A successful receipt means the documented write/close condition completed, and `synced` reports actual requested sync. It does not guarantee power-loss reliability. Existing destinations, input/output aliases and unsupported secure-directory platforms reject. The shared export implementation documents filesystem visibility/partial-write assumptions in the evidence guide.

The C++ program `pulsebridge-runtime` is a separate program with its own options. The native wheel contains it; `python -m pulsebridge.native_sdk` prints its path. See the [standalone runtime guide](V85_A1_STANDALONE_RUNTIME_GUIDE.md).

## Exit and cancellation contract

| Code | New research command outcome |
|---|---|
| 0 | Requested supported operation completed; recovery reports its deliberately incomplete derived output |
| 2 | Usage or configuration error |
| 3 | Unsupported operation, format or required platform capability |
| 4 | Invalid integrity/schema, incomplete execution or rejected incompatible comparison |
| 5 | IO, output/resource or cleanup failure |
| 130 | Interruption/cancellation |

Ctrl-C cancels cooperatively. Capture and acquisition retain their SDK owners until bounded cleanup retries finish; pending cleanup is reported on stderr. Research exceptions retain SDK-owned cleanup wrappers, which the CLI retries until completion. A finite wait does not force cancellation of arbitrary blocking filesystem/custom transport operations. Repeated Ctrl-C requests do not abandon owned workers. Partial terminal evidence and cancellation are explicit; failed operations never return success. Primary failure remains the reported operation failure even if cleanup requires retries.

The existing six commands and Studio launcher retain their existing exit semantics; the table governs new research adapters. Studio retains its authenticated loopback-only boundary and operator-approved capture root. It is not a public Internet service.

## Qualification boundary

Source-mode tests exercise actual SDK fixtures and simulated acquisition, plus invalid input, overwrite rejection and SIGINT cleanup. Installed qualification must build wheel and source distribution, install each into isolated environments, invoke the real console script outside the checkout with PYTHONPATH absent, check package origins/assets, and repeat representative commands and all existing SDK examples. Source-mode help or mocked dispatch is not installed-package qualification. Physical acquisition, ARM64, hosted CI and additional browser engines require their separately recorded evidence.

## Correlated structured events

`pulsebridge events --backend simulator --boot-wait 0 --samples 5 --seconds 5`
returns a versioned JSON event report with actual session/generation/source kind,
bounded subscription accounting and at most16 events. `--session-id ID` filters
that population without changing event identities. Subscription begins after open;
earlier events are unavailable and are not fabricated. JSON is also readable as
ordinary text; diagnostics remain on stderr. No durable event-file or whole-history
claim follows from this bounded export. Preserve existing logging configuration.
