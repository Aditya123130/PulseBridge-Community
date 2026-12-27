#!/usr/bin/env python3
"""Open-loop workload study of the capture writer wake policies (V8.5 M15).

The design is pre-registered in docs/V85_RESEARCH_REPORT.md. Arrival times come from the round's
seed, so every arm of a round sees the same arrivals. The producer sleeps until each arrival time
and, when late, offers at once and records the lateness (no coordinated omission). Every run is
a fresh process. Results describe one host and are provisional.

    one      one run, printed as one JSON line (used by "run")
    run      every workload x engine x round, arms in Williams order; appends to --out
    report   paired ratios against "immediate", with bootstrap intervals, and the hypothesis checks
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
from pathlib import Path
import platform
import random
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # the pi package; tools/ stays off sys.path (V85-D14)


def _sibling(name):
    spec = importlib.util.spec_from_file_location(f'_workload_study_{name}', ROOT / 'tools' / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_bench = _sibling('capture_benchmark')
interval, orders, percentile, wake_config = _bench.interval, _bench.orders, _bench.percentile, _bench.wake_config

ARMS = ('immediate', 'batch:16:2000', 'batch:64:10000', 'adaptive:64:10000')
WORKLOADS = ('sensor', 'robotics', 'burst', 'mixed', 'low-rate', 'overload', 'synthetic-market')
MS, US = 1_000_000, 1_000
LATE_NS = MS
BUDGET_NS, SLACK_NS = 10 * MS, 5 * MS


def arrivals(workload, seed):
    """Arrival offsets in nanoseconds from the start of the run, sorted."""
    rng = random.Random(f'{workload}:{seed}')
    if workload == 'sensor':
        return [int(i * MS + rng.uniform(-.05, .05) * MS) + MS for i in range(4000)]
    if workload == 'robotics':
        return sorted([i * 2 * MS for i in range(3000)] + [700 * US + i * 5 * MS for i in range(1200)])
    if workload == 'burst':
        return [b * 250 * MS + i * 50 * US for b in range(16) for i in range(250)]
    if workload == 'mixed':
        span, out, t = 8_000 * MS, [i * 5 * MS for i in range(1600)], 0.0
        while True:
            t += rng.expovariate(300) * 1e9
            if t >= span:
                break
            out.append(int(t))
        out += [s * 1000 * MS + 500 * MS + i * 100 * US for s in range(8) for i in range(50)]
        return sorted(out)
    if workload == 'low-rate':
        return [i * 50 * MS for i in range(200)]
    if workload == 'overload':
        return [b * 1000 * MS for b in range(3) for _ in range(2000)]
    if workload == 'synthetic-market':
        sigma = 1.5
        mu = math.log(500 * US) - sigma * sigma / 2
        out, t = [], 0.0
        for _ in range(4000):
            t += rng.lognormvariate(mu, sigma)
            out.append(int(t))
        return out
    raise ValueError(workload)


def config(workload, arm):
    from dataclasses import replace
    base = wake_config(arm)
    return replace(base, max_pending_records=16) if workload == 'overload' else base


def one(workload, engine, arm, seed):
    from pi.capture import _snapshot_from_row
    from pi.capture_selection import open_capture
    row = dict(index=0, request_id=1, sequence=1, boot_id='0123456789abcdef', symbol='IDLE', movement_pct=1.25,
               source='calibrated', latency_us=123.456, request_started_ns=10, received_ns=20, classified_ns=30, nonce=7)
    snapshot = _snapshot_from_row(row, 'software_fixture', 1)
    times = arrivals(workload, seed)
    with tempfile.TemporaryDirectory() as directory:
        handle = open_capture(Path(directory) / 'c', session_id='12345678-1234-5678-1234-567812345678', generation=1,
                              engine=engine, config=config(workload, arm))
        costs, late, refused = [], 0, 0
        cpu0 = time.process_time_ns()
        start = time.perf_counter_ns() + 2 * MS
        for offset in times:
            due = start + offset
            ahead = due - time.perf_counter_ns()
            if ahead > 0:
                time.sleep(ahead / 1e9)
            begin = time.perf_counter_ns()
            if not handle._offer_sample(snapshot, 'software_fixture', 1):
                refused += 1
            end = time.perf_counter_ns()
            costs.append(end - begin)
            late += begin - due > LATE_NS
        status = handle.stop(timeout=30)
        cpu = time.process_time_ns() - cpu0
        wake = {k: v for k, v in handle.wake_counters().items() if k != 'policy'}
        stages = handle.stage_timing()
    queue = stages['stages']['queue_wait']
    admitted = max(1, status.admitted)
    return dict(
        workload=workload, engine=engine, arm=arm, seed=seed, arrivals=len(times), refused_offers=refused,
        late_share=late / len(times), offer_p50_ns=percentile(costs, 50), offer_p99_ns=percentile(costs, 99),
        cpu_ns_per_record=cpu / admitted,
        wakes_per_record=(wake['wakes_notified'] + wake['wakes_timed']) / admitted,
        max_queue_wait_ns=wake['max_queue_wait_ns'], queue_wait_p50_upper_ns=queue['p50_upper_ns'],
        queue_wait_p99_upper_ns=queue['p99_upper_ns'], queue_wait_count=queue['count'],
        wake=wake, status=dict(offered=status.offered, admitted=status.admitted, rejected=status.rejected,
                               written=status.written, failed=status.failed, discarded=status.discarded,
                               pending=status.pending, complete=status.complete,
                               primary_error=status.primary_error))


def run(args):
    rng = random.Random(args.seed)
    workloads = args.workloads.split(',')
    engines = args.engines.split(',')
    source = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    dirty = bool(subprocess.run(['git', 'status', '--porcelain', '--', 'pi', 'native', 'tools'], cwd=ROOT,
                                capture_output=True, text=True).stdout.strip())
    with args.out.open('a') as out:
        out.write(json.dumps(dict(kind='session', source=source, source_dirty=dirty, seed=args.seed,
                                  rounds=args.rounds, python=platform.python_version(),
                                  machine=platform.machine(), kernel=platform.release())) + '\n')
        for workload in workloads:
            for engine in engines:
                for round_number, order in enumerate(orders(ARMS, args.rounds, 'balanced', rng)):
                    seed = rng.getrandbits(32)
                    for position, arm in enumerate(order):
                        result = subprocess.run([sys.executable, __file__, 'one', workload, engine, arm, str(seed)],
                                                capture_output=True, text=True, timeout=600)
                        if result.returncode:
                            raise SystemExit(f'{workload} {engine} {arm}: {result.stderr[-2000:]}')
                        line = json.loads(result.stdout)
                        line.update(kind='run', round=round_number, position=position)
                        out.write(json.dumps(line) + '\n')
                        out.flush()
                    print(workload, engine, round_number, flush=True)


def identities(status):
    return (status['offered'] == status['admitted'] + status['rejected']
            and status['admitted'] == status['written'] + status['failed'] + status['discarded'] + status['pending']
            and status['pending'] == 0)


def report(args):
    runs, sessions = [], []
    for path in args.files:
        for line in path.read_text().splitlines():
            item = json.loads(line)
            (runs if item['kind'] == 'run' else sessions).append(item)
    table = {}
    for item in runs:
        table.setdefault((item['workload'], item['engine']), {}).setdefault(item['round'], {})[item['arm']] = item
    out = dict(sessions=sessions, groups={}, hypotheses={})

    def ratios(rounds, arm, key):
        return [r[arm][key] / r['immediate'][key] for r in rounds.values()
                if arm in r and 'immediate' in r and r['immediate'][key]]

    for (workload, engine), rounds in sorted(table.items()):
        group = {}
        for arm in ARMS:
            items = [r[arm] for r in rounds.values() if arm in r]
            if not items:
                continue
            summary = {key: statistics.median(i[key] for i in items) for key in
                       ('cpu_ns_per_record', 'wakes_per_record', 'max_queue_wait_ns', 'offer_p50_ns', 'offer_p99_ns',
                        'late_share')}
            for key in ('queue_wait_p50_upper_ns', 'queue_wait_p99_upper_ns'):
                values = [i[key] for i in items if i[key] is not None]
                summary[key] = statistics.median(values) if values else None
            summary.update(runs=len(items), max_of_max_queue_wait_ns=max(i['max_queue_wait_ns'] for i in items),
                           flagged_late=None if workload == 'overload' else sum(i['late_share'] > .01 for i in items),
                           accounting_holds=all(identities(i['status']) for i in items),
                           incomplete=sorted({i['status']['primary_error'] for i in items if not i['status']['complete']}
                                             - {None}),
                           incomplete_runs=sum(not i['status']['complete'] for i in items))
            if arm != 'immediate':
                for key in ('wakes_per_record', 'cpu_ns_per_record'):
                    values = ratios(rounds, arm, key)
                    if len(values) >= 2:
                        summary[f'{key}_ratio'] = dict(median=round(statistics.median(values), 4),
                                                       ci95=interval(values), rounds=len(values))
            group[arm] = summary
        out['groups'][f'{workload}/{engine}'] = group

    engines = sorted({engine for _, engine in table})
    for engine in engines:
        g = lambda w: out['groups'].get(f'{w}/{engine}', {})  # noqa: E731
        h1 = {}
        for workload in ('sensor', 'burst', 'synthetic-market'):
            adaptive = g(workload).get('adaptive:64:10000', {})
            wakes, cpu = adaptive.get('wakes_per_record_ratio'), adaptive.get('cpu_ns_per_record_ratio')
            h1[workload] = dict(wakes=wakes, cpu=cpu, holds=bool(wakes and cpu and wakes['ci95'][1] < .5
                                                                 and cpu['ci95'][1] < .90))
        h2 = {w: g(w).get('adaptive:64:10000', {}).get('max_of_max_queue_wait_ns') for w in WORKLOADS if w != 'overload'}
        low = g('low-rate')
        a99 = low.get('adaptive:64:10000', {}).get('queue_wait_p99_upper_ns')
        b50 = low.get('batch:64:10000', {}).get('queue_wait_p50_upper_ns')
        h4 = {w: all(arm['accounting_holds'] for arm in g(w).values()) for w in WORKLOADS if g(w)}
        out['hypotheses'][engine] = dict(
            H1=dict(by_workload=h1, holds=all(v['holds'] for v in h1.values())),
            H2=dict(max_queue_wait_ns=h2, limit_ns=BUDGET_NS + SLACK_NS,
                    holds=all(v is not None and v <= BUDGET_NS + SLACK_NS for v in h2.values())),
            H3=dict(adaptive_p99_upper_ns=a99, batch64_p50_upper_ns=b50,
                    holds=a99 is not None and a99 < (1 << 20) and b50 is not None and b50 >= (1 << 23) - 1),
            H4=dict(by_workload=h4, holds=all(h4.values())))
    text = json.dumps(out, indent=2)
    if args.out:
        args.out.write_text(text + '\n')
    print(json.dumps(out['hypotheses'], indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    o = sub.add_parser('one')
    o.add_argument('workload', choices=WORKLOADS)
    o.add_argument('engine', choices=('python', 'native'))
    o.add_argument('arm', choices=ARMS)
    o.add_argument('seed', type=int)
    r = sub.add_parser('run')
    r.add_argument('--workloads', default=','.join(WORKLOADS))
    r.add_argument('--engines', default='native,python')
    r.add_argument('--rounds', type=int, default=8)
    r.add_argument('--seed', type=int, default=8515)
    r.add_argument('--out', type=Path, required=True)
    p = sub.add_parser('report')
    p.add_argument('files', type=Path, nargs='+')
    p.add_argument('--out', type=Path)
    args = parser.parse_args(argv)
    if args.command == 'one':
        print(json.dumps(one(args.workload, args.engine, args.arm, args.seed)))
    elif args.command == 'run':
        if args.rounds % 4:
            raise SystemExit('--rounds must be a multiple of 4 (Williams blocks)')
        run(args)
    else:
        report(args)


if __name__ == '__main__':
    main()
