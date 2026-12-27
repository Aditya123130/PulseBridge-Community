# V8.5 verification report (M14)

What was verified, how, and what each check cannot show. Figures are from hosted runs at
b9a3b6f unless stated otherwise. The [hosted CI report](V85_HOSTED_CI_REPORT.md) lists the
runs. Defects found along the way are in the [defect register](V85_DEFECT_REGISTER.md).

The plan's limit applies throughout. Model checks cover the stated model, not the whole
product. A clean result covers the inputs, schedules and platforms that were run, and
nothing beyond them.

## Summary

| Check | Scope | Result | Positive control |
|---|---|---|---|
| Unit, contract and integration suite | 1,315 tests, Python 3.10–3.14, native engines required where built | OK on all five versions (hosted); 1,315 OK locally on 3.14 | Planted defects below must fail named tests |
| Python coverage | `pi/`, statement and branch | 98 % (7,785 statements, 122 missed; 2,796 branches, 127 partial) on 3.14 | — |
| Native engine coverage | `capture_engine.cpp`, fault-injection program | 653 of 665 lines reached | — |
| Static checks | ruff, pyright (basic mode, as configured), repository integrity | Clean | — |
| ASan + UBSan | Capture engine: fault program plus 166 contract tests. Data plane: tests and differential | Clean | Planted heap-use-after-free reported |
| TSan | Capture engine wake, stop and statistics paths | Clean | Two planted data races, each reported |
| Planted defects, capture engine | 71 defects, one at a time, each in its own copy | 71 of 71 detected (hosted, every push) | The set is itself the control |
| Planted defects, data plane | 11 defects | 11 of 11 detected (development checks, every push) | Same |
| Differential, data plane | Native vs Python parser and worker, random streams | 10,000 seeds in qualification (10 shards); 3,000 per test in development checks, on every push with g++ and with clang++ | `drop_trailing_p` and others fail it |
| Fuzzing, data plane | libFuzzer with ASan/UBSan, native vs an independent reference | 15 min hosted, 5,932,772 executions, no crash or mismatch; 20,000 generated inputs | Planted parser defect reported within seconds |
| Queue invariant model | Explicit-state model of `pi/capture.py` admission, ownership and terminal rules | No violation up to 10 offers and a bound of 4 (1,113 states) | 5 model mutations, each found with a trace |
| Fault injection | ENOSPC, short and interrupted writes, failed fsync, slow and stalled disk, signals, allocation failure, cancel at each stage | Pass | Part of the 71 |
| Overload | Handoff and capture saturated together, both engines × three wake policies | Pass; every rejection counted | — |
| Capture compatibility | V8.4 ↔ V8.5 both ways (local); 8.3.0 ↔ candidate (hosted qualification) | Pass, counts agree | Tool refuses identical versions; a skewed reader fails its test |
| Replay | Replay of V1 capture files | Pass; replay modules unchanged since V8.4 | Golden fixture verified byte for byte |
| Browser (Studio) | Playwright, including 375 px and the Performance view | Pass | — |
| Security | Hosted `security` job | Pass | — |
| Endurance E1 | One hour per engine | In software qualification, on dispatch | — |

## How the main checks work

### Planted defects (mutation testing)
Each defect is one exact text replacement in a temporary copy of the source. The copy is
built, and the named test must fail. A defect whose original text is missing stops the run,
so the set cannot silently go stale.

These are hand-chosen mutants aimed at the rules that matter:
- off-by-one limits;
- wrapped counters;
- lost wakes;
- error codes that are kept or lost;
- cancel after the footer;
- library checks.

They are not random mutation of every operator. The register (D08, D12) records two cases
where a control was not detected at first. In both, the check was fixed and not the
control.

### Differential and fuzzing
- The native data plane is compared with the Python implementation, which is the
  specification, on:
  - random byte streams split at random points;
  - frames with resets, oversize input and CRC errors;
  - the worker's exchange side effects.
- The fuzz target compares the native parser with an independent reference written for the
  fuzz target, not with the code under test.
- Sequence numbers wrap at 2^32 in both generators (D01), so seeds reach the wrap.

### Queue invariant model
`tools/capture_queue_model.py` explores every interleaving of:
- offers: admitted, rejected at the queue limit, or rejected as invalid;
- stop and cancel;
- the writer's take, write (succeeding or failing) and discard;
- the footer decision and footer write;
- the duration limit.

It checks the following invariants:
- each record has one owner;
- occupancy stays within the bound;
- every offer is accounted for;
- nothing is admitted after close;
- a terminal state is stable and its footer never changes after the decision;
- a cancel agrees with the decided footer;
- some terminal state is always reachable.

The rules are in the
[queue and ownership contract](V85_QUEUE_AND_OWNERSHIP_CONTRACT.md). A tripwire test
fails if the guard lines the model transcribes change in `pi/capture.py`.

## Not shown by these checks

- **Physical hardware:** the device path, USB timing, Raspberry Pi thermal behaviour, power
  loss.
- **Long runs:** behaviour over hours (E2, E3).
- **Formal performance:** the figures in this campaign come from a WSL2 laptop.
- **The native engine in the model:** it mirrors the Python guards line by line (four
  guard lines are listed in the contract), but it is covered by the fault program, the
  sanitizers and the planted defects, not by the model.
- **Concurrency outside the tested schedules:** TSan reports races on schedules that
  happened. It does not prove that none exist.
- **Independent review.**

These are in the [deferred qualification handoff](V85_DEFERRED_QUALIFICATION_HANDOFF.md).
