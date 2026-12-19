# V8.5 implementation register and handoff

Branch `development/v8.5-low-latency-architecture`, created from `origin/main`
4898118afa7a48f2c576e08187dbcd8f2fded5dd (tree 99bd70cc…). Not released, not merged, not tagged.
Design decisions: [V85_ARCHITECTURE.md](V85_ARCHITECTURE.md).

Evidence labels: **provisional** = local WSL2 laptop run; **hosted-verified** = GitHub-hosted
runner; **deferred** = needs a dedicated host or physical hardware and has not been run.
Nothing deferred is reported as passed.

## Register

| Module | Status | Files | Tests and verification | Evidence | Open risks / next action |
|---|---|---|---|---|---|
| M01 data-path trace and V8.4 baseline | Done | `tools/hostpath_bench.py` | V8.4 suite 1,053 OK at the base commit | provisional | Formal baseline on a dedicated host: deferred |
| M03–M05 native parser, CRC, frame buffer, identity, analysis | Done | `native/pb_dataplane.h`, `native/dataplane.cpp`, `pi/_dataplane_native.py` | 22 conformance/differential tests, 3,000 seeds; ASan+UBSan with positive control; 11/11 planted defects detected | provisional | Hosted GCC/Clang run pending |
| M06–M07 selection and integration | Done | `pi/dataplane_selection.py`, `pi/transport.py`, `pi/app.py`, `pi/engine.py` | Worker-level differential on the real `exchange()`; selection and fallback tests; full suite OK with `auto` selecting native | provisional | — |
| M10–M12 host-path costs | In progress | `pi/transport.py` (adapter check cached per connection), `pi/observability.py` (single-lock counters), `pi/engine.py` (`utc_now` once per millisecond) | Format and clock test for `utc_now`; adapter cache test; observability suites | provisional | `State.add`, publish and capture offer costs remain; see budget below |
| M08 capture writer wake policy | Not started | — | — | — | Compare per-event, fixed-size, fixed-time, hybrid, occupancy and deadline-aware wakes without weakening flush bounds |
| M14 verification tooling | Partly done | `tools/dataplane_checks.py`, `tools/wheel_check.py`, `tests/capture_native_fixture.py` | Sanitizers, planted defects, wheel contract for both libraries | provisional | TSan not applicable to the data plane (single owner thread); model checking not started |
| CI | Done, not yet run | `.github/workflows/v85-development.yml`; Node 24 action pins in all workflows | Workflow YAML parses; pins resolve to the tagged commits | — | First hosted run on push |
| Studio candidate label, sensor/robotics workloads | Not started | — | — | — | Phase 5 |
| Docs and release preparation | Not started | — | — | — | Phase 7; publication needs owner approval |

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
With capture on, p99 does not improve and capture still costs about 64 % of throughput (the
stretch goal is at most 5 %), so the capture path (M08) is the main open item. Loss accounting
was not measured by this benchmark.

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
4. Evidence outside the repository: `~/pulsebridge-v85-evidence/` (baseline, m03, m14).
5. Next work: M08 wake-policy experiments, remaining host-path costs, Phase 5 items.

Approval is still required for: merging into main, tags, releases, publication, breaking
compatibility, threshold changes, paid infrastructure, another native language, and V8.6.
