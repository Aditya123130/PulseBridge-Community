# V8.5 stage A1: final CI reconciliation

Completes the [hosted CI report](V85_A1_HOSTED_CI_REPORT.md), which was written before the runs on
the documentation commit had ended.

## Documentation commit b0117b0

| Run | Workflow | Result |
|---|---|---|
| 50806953733 | V8.5 development checks | 14 of 14 jobs passed |
| 50806954174 | Community verification | 10 jobs passed; ARM64 and firmware skipped on push |

ARM64 and the five firmware builds passed on the qualified source in run 50790138978. The skipped
jobs are not counted as passes here.

## Failed runs of a37188c

They stay on record: 50784630079 (five jobs) and 50784668690 (ARM64 suite). None was rerun.

## The three corrected test limits

| Test | Change | Can it hide a hang? | Weaker assertion? |
|---|---|---|---|
| `test_capture_engines.py`, concurrent producers | Drain limit from 20 s to 90 s | No. A writer that hangs still ends as a failed drain, later | No. Every record must be counted and written |
| `test_dataplane_native.py`, scripted clock | The writes use the scripted clock too | No | No. It removes a dependence on real time |
| `test_overload_policy.py`, overload | Waits for the rejection, within the same 5 s; queue limit 8 | No | Slightly: it now requires that one record was admitted, before that one written. Other tests check that admitted records are written |

**The cause of the ARM64 failure is not proven.** On the hosted runner 501 of 8,078 records were
still pending after 20 s; the writer was alive and all counts were exact. Locally the test needs at
most 0.54 s, also on a deliberately overloaded machine. On passing hosted ARM64 runs it needs 30 to
41 s. The register names a likely contributor: the test's own status thread competes with the
writer for the interpreter lock. Neither that nor a slow shared disk was measured there. If the test fails at 90 s, it
must be treated as a possible defect of the writer.

## The script that waits for hosted runs

An earlier version hung for an hour because a network call had no limit. The replacement was tested
on real runs:

| Property | Check |
|---|---|
| Every network call ends after 60 s, the whole wait after 45 min by default | In the script; the overall limit has its own exit status |
| Waits for a stated number of runs, so a run that was never created is noticed | `b0117b0`, 2 runs: exit 0 |
| Names the failed jobs and steps | `a37188c`: exit 1, six failed jobs listed |
| Skipped and cancelled jobs are not counted as passed | Listed separately |
