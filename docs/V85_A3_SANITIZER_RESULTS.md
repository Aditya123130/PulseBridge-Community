# V8.5 stage A3: sanitizer results

Local runs on the A3 source with g++ 15.2, x86-64 (`a3/sanitizers-3`). Clang builds and ARM64 run in hosted CI
([hosted CI](V85_A3_HOSTED_CI_RECONCILIATION.md)). There is no clang on the local machine. That is a missing
platform, not a skip counted as a pass.

## Runtime (`tools/runtime_checks.py --only sanitizers`, 60 rounds)

| Program | ASan + UBSan | TSan |
|---|---|---|
| `runtime_check` (faults, lifecycle, capture) | Clean | Clean |
| `allocation_check` (A3: 14 scenarios, steady-state allocation) | Clean | Clean |
| C consumer of the 14-function ABI | Clean | Clean |
| Runtime program | Clean | Clean |
| `serial_check` (A2-T11 exact descriptor check included) | Clean | Clean |
| Serial differential against Python | Clean | Clean |
| Python runtime tests against the ASan library | Clean | — (TSan cannot be preloaded into Python) |
| Positive controls: address, undefined, thread | Reported | Reported |

## Capture engine (`tools/capture_engine_checks.py --only sanitizers`)

| Build | Fault program | Python contract (169 tests) | Planted sanitizer defects |
|---|---|---|---|
| address, undefined | Passes | OK | heap-use-after-free reported (1 of 1) |
| thread | Passes | OK | data race reported (2 of 2) |

Under ASan, `largest_configuration_stays_virtual` runs its records but skips only its resident-memory check, because
ASan's shadow memory makes resident size meaningless. The skip is in the source (`__SANITIZE_ADDRESS__`) and is
the only one.
