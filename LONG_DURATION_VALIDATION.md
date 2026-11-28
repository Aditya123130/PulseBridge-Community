# Local software duration tests and deferred campaigns

## Completed V8.1 software PTY runs

The final corrected candidate completed both one-hour simulated acquisition runs
using a PTY protocol fixture. These runs exercise the application, protocol,
polling, health, dashboard, resource monitoring and shutdown paths. They do not
exercise a physical serial adapter or board.

| Source | Mode | Actual duration | Accepted | Errors, gaps, drops | Exit |
|---|---|---:|---:|---:|---:|
| Final local candidate | Control, logging off | 3601.789 s | 698841 | 0, 0, 0 | 0 |
| Final local candidate | Output-heavy, log all | 3601.121 s | 698443 | 0, 0, 0 | 0 |

The previous2614 candidate also completed both modes for3601seconds; its exact
results and source hashes are preserved separately. Both final-source runs
verified normal process exit and dashboard socket closure. The log-all run wrote
one record for every accepted frame. Rotating storage retained the final29537
records and retired earlier records by design; lifetime counters distinguish
rotation from drops. Full resource samples, CPU, RSS, descriptors, threads, API
and output-queue timing, source fingerprints and log-tail reconciliation are in
the external V8.1 qualification evidence.

Reproduction with an installed candidate:

    pulsebridge simulate --seconds 3600 --rate 200 --warmup-rate 200 --quiet --log off --http-port 19282 --out runs/soak-1h-control
    pulsebridge simulate --seconds 3600 --rate 200 --warmup-rate 200 --quiet --log all --http-port 19283 --out runs/soak-1h-output-heavy

Record the actual elapsed time, exit code and resulting summary. Linux resource
monitoring is available through /proc/PID/status, fd/ and task/. This is a
software simulation and must be labeled SIMULATED.

## Deferred duration and physical campaigns

Eight-hour,24-hour and72-hour campaigns are deferred to the appropriate future
hardware/LTS milestone. They are not mandatory blockers for the scoped V8.1
software review. Example software campaigns, when useful, are:

    pulsebridge simulate --seconds 28800 --rate 100 --warmup-rate 100 --quiet --log off --out runs/soak-8h
    pulsebridge simulate --seconds 86400 --rate 100 --warmup-rate 100 --quiet --log off --out runs/soak-24h

Physical campaigns require an owner-confirmed board, verified profile, exclusive
serial ownership, actual source/artifact hash, power/thermal monitoring and
separate authorization for any flash or power-fault test. See the external
FUTURE_PHYSICAL_VALIDATION.md instructions. The current host cannot establish
ESP32/Raspberry Pi timing, USB behavior, SD durability, board memory, power,
thermal, watchdog or target-specific operation. No such result is claimed.
