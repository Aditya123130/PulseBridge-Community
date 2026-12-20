# V8.5 implementation register and handoff

Branch `development/v8.5-low-latency-architecture`, created from `origin/main`
4898118afa7a48f2c576e08187dbcd8f2fded5dd (tree 99bd70cc…). Not released, not merged, not tagged.
Design decisions: [V85_ARCHITECTURE.md](V85_ARCHITECTURE.md).

Evidence labels: **provisional** = local WSL2 laptop run; **hosted-verified** = GitHub-hosted
runner; **deferred** = needs a dedicated host or physical hardware and has not been run.
Nothing deferred is reported as passed.

## Register

Per-requirement status lives in one place, the
[traceability matrix](V85_MASTER_PLAN_TRACEABILITY_MATRIX.md) (M01–M16, P0–P7, with source,
tests, commits and evidence). Defects are in the [defect register](V85_DEFECT_REGISTER.md).
This file keeps the investigations, the early performance snapshot and the handoff.

## Performance so far (provisional)

`tools/hostpath_bench.py --engines python,native --captures off,python,native --events 30000
--warmup 3000 --blocks 6`, simulator transport, one WSL2 laptop (16 logical CPUs), medians of
6 blocks. Same machine as the V8.4 baseline but a different day; not a controlled host, so these
are direction-finding numbers, not acceptance results. Host latency is the host-side
exchange time, not end-to-end device latency.

| Capture | V8.4 (Python data plane) | V8.5, native data plane | Change |
|---|---|---|---|
| off | 6,901 eps; CPU 141.8 µs/event; p50 54.6 µs; p99 332.5 µs | 12,844 eps; 78.4 µs; 38.3 µs; 176.3 µs | 1.86× throughput; CPU −45 %; p50 −30 %; p99 −47 % |
| Python capture | 4,003 eps; 248.0 µs; 102.8 µs; 1,508 µs | 5,777 eps; 177.0 µs; 81.3 µs; 1,656 µs | 1.44×; CPU −29 %; p50 −21 %; **p99 +10 %** |
| native capture | 3,372 eps; 313.4 µs; 168.6 µs; 682.4 µs | 4,673 eps; 238.2 µs; 143.3 µs; 705.8 µs | 1.39×; CPU −24 %; p50 −15 %; **p99 +3 %** |

The V8.5 Python data plane, with the same host-path fixes, measures 11,915 eps, 84.5 µs,
43.0 µs and 210.2 µs with capture off: most of the gain so far is from engine-agnostic host-path
work, and the native data plane adds about 8 % throughput and 16 % lower p99 on top.

Against the proposed targets: capture-off results are inside or beyond the proposed ranges.
With capture on, this benchmark shows about 64 % lower throughput. That figure is **not** the
V8.4 capture-loss metric: `hostpath_bench` drives a zero-cost loopback transport, so capture is
compared with a pipeline that does almost nothing else. The historical metric
(`tools/capture_benchmark.py`, client mode with the simulator) gives 10.1 % for the native engine
and 32.2 % for the Python engine at 0cdd01f; see the
[capture bottleneck analysis](V85_CAPTURE_BOTTLENECK_ANALYSIS.md).

## Investigations

**Node.js 20 deprecation warnings.** Cause: four pinned actions declared `runs.using: node20`
(checkout v4.4.0, setup-python v5.6.0, upload-artifact v4.6.2, download-artifact v4.3.0).
Fixed by pinning the first release of each that runs on Node 24: checkout v5.0.0, setup-python
v6.0.0, upload-artifact v6.0.0, download-artifact v7.0.0 (each needs runner 2.327.1 or later,
which hosted runners have). cibuildwheel and attest-build-provenance are composite actions;
arduino/setup-arduino-cli already runs on Node 24.

**Apache license detection.** Not reproduced. GitHub's license API reports `Apache-2.0` for the
repository and for the v8.0.0, v8.3.0 and v8.4.0 tags. A wheel built from this branch carries
`License-Expression: Apache-2.0` and `License-File: LICENSE` (metadata 2.4, PEP 639) and ships
the license file. Tools that read only the legacy `License:` field or license classifiers will
show nothing; adding a classifier is not allowed next to a license expression by setuptools 77
or later, so no change was made. LICENSE is unchanged.

## Handoff

To resume:

1. `git -C ~/pulsebridge-v85-low-latency status` (the worktree for this branch);
   Python environment `~/pulsebridge-v85-env`; quality tools (ruff, pyright, bandit) in
   `~/pulsebridge-community-quality-env`.
2. `python native/build.py` builds both libraries into `pi/`.
3. Fast check: `python -m unittest discover -s tests -p "test_dataplane_native.py"`;
   full: `python -m unittest discover -s tests -p "test_*.py"`.
4. Evidence outside the repository: `~/pulsebridge-v85-evidence/` (baseline, m03, m08, m14),
   described by the [raw evidence manifest](V85_BENCHMARK_RAW_EVIDENCE_MANIFEST.md).
5. Next work: the "Remaining work" column of the traceability matrix.

Approval is still required for: merging into main, tags, releases, publication, breaking
compatibility, threshold changes, paid infrastructure, another native language, and V8.6.
