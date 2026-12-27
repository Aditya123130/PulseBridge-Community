#!/usr/bin/env python3
"""Resource and cost baseline of the V8.5 native runtime (stage A1).

    python tools/runtime_baseline.py --out FILE.json [--quick]

Measures, one process at a time: the cost of create, start, stop and destroy; the
runtime's cost per event over a loop that has only the synthetic device and the data
plane; CPU, memory and threads of a paced session with and without a capture; the
stability of memory, threads and descriptors over many lifecycles; and how late the
native burst workload sends its requests (V85-D13).

The device is a software fixture in the same process, so nothing here is a
measurement of hardware or of a serial link, and nothing is a performance
acceptance. --quick checks that the tool works and gives no usable numbers.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests import runtime_native_fixture as fixture  # noqa: E402

LATE_NS = 1_000_000  # The threshold of tools/workload_study.py for a late request.
INTERVAL_NS = 333_333  # 3,000 events/s, the matched rate of the A0 comparisons.
PACED = {'no_capture': ('-', 0), 'capture_immediate': ('file', 0), 'capture_batch': ('file', 1)}


def build(directory):
    module = fixture.builder()
    program = module.build_runtime(directory)[1]
    objects = module.compile_objects(directory, module.RUNTIME_SOURCES, module.runtime_flags())
    bench = directory / 'runtime_bench'
    subprocess.run([*module.compiler(), '-std=c++20', '-O2', '-Wall', '-Wextra', '-pthread', '-static-libstdc++',
                    f'-I{ROOT / "native"}', str(ROOT / 'tests/native/runtime_bench.cpp'), *map(str, objects),
                    '-o', str(bench)], check=True)
    return program, bench


def run(*command):
    result = subprocess.run([str(part) for part in command], capture_output=True, text=True, timeout=120)
    if result.returncode:
        raise RuntimeError(f'{command[1]} ended with {result.returncode}: {result.stderr.strip()}')
    return result.stdout


def spread(values):
    values = sorted(values)
    return dict(n=len(values), median=statistics.median(values), minimum=values[0], maximum=values[-1],
                p99=values[min(len(values) - 1, int(len(values) * .99))])


def per_event(row, field):
    return row[field] / row['events']


def closed_loop(bench, pairs, events):
    rows = dict(floor=[], closed=[])
    for pair in range(pairs):  # The order alternates, so a drift affects both sides.
        for mode in ('floor', 'closed') if pair % 2 == 0 else ('closed', 'floor'):
            rows[mode].append(json.loads(run(bench, mode, events)))
    cpu = {mode: [per_event(row, 'acquire_cpu_ns') for row in rows[mode]] for mode in rows}
    return dict(raw=rows, floor_cpu_ns_per_event=spread(cpu['floor']), runtime_cpu_ns_per_event=spread(cpu['closed']),
                overhead_ns_per_event=spread([b - a for a, b in zip(cpu['floor'], cpu['closed'])]))


def paced(bench, directory, rounds, events):
    rows = {name: [] for name in PACED}
    for number in range(rounds):
        names = list(PACED)
        for name in names[number % len(names):] + names[:number % len(names)]:
            kind, policy = PACED[name]
            path = '-' if kind == '-' else directory / 'paced.capture'
            rows[name].append(json.loads(run(bench, 'paced', events, INTERVAL_NS, path, policy)))
            if path != '-':
                path.unlink()
    summary = {}
    for name, runs in rows.items():
        summary[name] = dict(
            acquire_cpu_ns_per_event=spread([per_event(row, 'acquire_cpu_ns') for row in runs]),
            process_cpu_ns_per_event=spread([per_event(row, 'process_cpu_ns') for row in runs]),
            exchange_mean_ns=spread([per_event(row, 'exchange_sum_ns') for row in runs]),
            peak_rss_over_idle_kib=spread([row['ended']['peak_kib'] - row['idle']['rss_kib'] for row in runs]),
            threads=sorted({row['running']['threads'] for row in runs}),
            dropped=sum(row['dropped'] for row in runs), captured=sum(row['captured'] for row in runs))
    return dict(raw=rows, events_per_second=round(1e9 / INTERVAL_NS), summary=summary)


def lifecycles(bench, directory, plain, captured):
    result = {}
    for name, cycles, path in (('no_capture', plain, '-'), ('capture', captured, directory)):
        row = json.loads(run(bench, 'lifecycle', cycles, path))
        result[name] = dict(
            cycles=cycles, **{step: spread(row[step]) for step in ('create_ns', 'start_ns', 'stop_ns', 'destroy_ns')},
            usage={at: row[at] for at in ('at_0', 'at_25', 'at_50', 'at_75', 'at_100')}, raw=row)
    return result


def burst(program, repeats, events):
    """Lateness of every request of the study's burst workload, produced by the native runtime."""
    runs = []
    for _ in range(repeats):
        *samples, summary = map(json.loads, run(
            program, '--workload', 'burst', '--samples', '--queue', 4096, '--events', events).splitlines())
        late = sorted(row['request_started_ns'] - row['due_ns'] for row in samples)
        if len(late) != events:
            raise RuntimeError(f'the burst run delivered {len(late)} of {events} samples')
        runs.append(dict(events=len(late), late_share=sum(value > LATE_NS for value in late) / len(late),
                         p50_ns=late[len(late) // 2], p99_ns=late[int(len(late) * .99)], max_ns=late[-1],
                         acquire_cpu_ns=summary['metrics']['acquire_cpu_ns']))
    return dict(runs=runs, late_threshold_ns=LATE_NS, late_share=spread([row['late_share'] for row in runs]),
                p99_ns=spread([row['p99_ns'] for row in runs]), max_ns=spread([row['max_ns'] for row in runs]))


def git(*arguments):
    return subprocess.run(['git', *arguments], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--quick', action='store_true')
    args = parser.parse_args()
    if args.out.exists():
        parser.error(f'{args.out} exists')
    q = args.quick
    report = dict(kind='runtime_baseline', provisional=True, usable=not q, source_kind='software_fixture',
                  commit=git('rev-parse', 'HEAD'), dirty=bool(git('status', '--porcelain')), machine=platform.machine(),
                  kernel=platform.release(), cpus=os.cpu_count(), compiler=fixture.builder().compiler(),
                  load_before=os.getloadavg())
    with tempfile.TemporaryDirectory(prefix='pulsebridge-runtime-baseline-') as name:
        directory = Path(name)
        program, bench = build(directory)
        report['lifecycles'] = lifecycles(bench, directory, 40 if q else 2000, 20 if q else 500)
        report['closed_loop'] = closed_loop(bench, 2 if q else 12, 2000 if q else 400_000)
        report['paced'] = paced(bench, directory, 1 if q else 5, 300 if q else 6000)
        report['burst'] = burst(program, 1 if q else 7, 250 if q else 4000)
    report['load_after'] = os.getloadavg()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=1) + '\n', encoding='utf-8')
    shown = {key: value for key, value in report.items() if key not in ('lifecycles', 'closed_loop', 'paced', 'burst')}
    for part in ('lifecycles', 'closed_loop', 'paced', 'burst'):
        shown[part] = {key: ({k: v for k, v in value.items() if k != 'raw'} if isinstance(value, dict) else value)
                       for key, value in report[part].items() if key not in ('raw', 'runs')}
    print(json.dumps(shown, indent=1))


if __name__ == '__main__':
    main()
