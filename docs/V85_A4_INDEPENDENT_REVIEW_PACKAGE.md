# V8.5 A4: package for an independent reviewer

**No independent review has taken place.** This page tells a reviewer what to check and how. The self-review at the end was done by the
implementing agent and does not count as independent qualification.

## What changed

One product file, `native/sha256.h`: SHA-256 through the x86 SHA instructions when the CPU has them. Two test files changed with it:
`tests/native/capture_engine_check.cpp` (`sha256_paths`) and `tools/capture_engine_checks.py` (five planted defects). `0fa4bd3` then changed `native/capture_engine.cpp`
(mapped buffers) and `pi/transport.py` (unregistered logger), with tests. There is no change to
the API, ABI, defaults, wake policies, capture format, Protocol 3 or the Python engine.

Later commits do change more: `c8c116c` (flush deadline), `74a1425` (memory), `2095c1d` and `0a26226` (default `batch:16`, Windows recovery).
The [closure report](V85_A4_CLOSURE_REPORT.md) describes them. **No independent reviewer has looked at any of them.**

## Reproduce

```bash
python tools/capture_engine_checks.py --only defects --select SHA-256 --out /tmp/sha-defects
python tools/capture_engine_checks.py --only sanitizers --out /tmp/engine-san
python -m unittest discover -s tests
```

The benchmark scripts and raw rows are in the local evidence store (`u/`, `scripts/u_*.py`), which is not part of the repository. Ask the
owner for a copy. The rules fixed before the runs are in `u/PREDECLARED_RULES.md`.

## Questions worth asking

1. Can the two digest paths differ for any length or split? The check covers every length from 0 to 700 bytes with one split each, and
   three FIPS examples.
2. Can the accelerated path run on a CPU without the instructions? The choice is CPUID leaf 1 (SSSE3, SSE4.1) and leaf 7 (SHA).
3. Is pairing each run with `none` in the same block a fair measure of added CPU?
4. Does the adaptive result hold on a CPU **without** the SHA instructions? No evidence says so: with portable hashing it is over the limit.
5. Is `immediate` really unable to reach 30 %? The argument is in the A2-F1 root cause report.
6. Would bare metal change the ranking? Not measured.
7. Is the cause given for A4-F6 right, and does `0fa4bd3` remove it without side effects? See the [memory report](V85_A4_MEMORY_AND_RESOURCE_IMPACT.md).
8. Is the challenge of the A2-F1 root cause complete, and are its diagnostics fair? See the [topology decision](V85_A4_EXECUTION_TOPOLOGY_DECISION.md).

9. Does the A4-F8 correction flush every record of a late batch in both engines, without a new write per record? See `drain()` and `_consume`.
10. Is `batch:16` really the better choice than commit points, or do the fixed weights decide it? See [selection, sections 5 and 10](V85_A4_ARCHITECTURE_SELECTION.md).
11. Is the reference cycle (A4-F10) the whole cause of the memory failure, and does `74a1425` remove it safely? The evidence is in the [memory report](V85_A4_MEMORY_AND_RESOURCE_IMPACT.md).
12. Does any program rely on one wake per record without asking for it? The new default changes its timing; see the [compatibility matrix](V85_COMPATIBILITY_MATRIX.md#defaults).

## Adversarial self-review

| Challenge | Answer |
|---|---|
| The gain depends on the CPU | True. The 28 % for `adaptive` holds only where the instructions exist. A4-F4 is therefore closed only for such CPUs |
| No ARM64 or Clang build was run here | True. The code is guarded for x86-64 and GNU-compatible compilers. Hosted CI has to confirm both |
| A planted defect might go unseen on hosted machines without the instructions | True for three of the five. They are reported there as not applicable, not as passed |
| The prototype figure for producer-side commit looks like a pass for `immediate` | It is not. The writer sees records later, so it is a different policy and is not in the product |
| Smaller Python batches look like a free improvement | They are not. In bursts, `batch:8` has about twice the p99.9 of `batch:64` |
| The same agent wrote the code, the tests and this text | True. That is why independent review is still required |
