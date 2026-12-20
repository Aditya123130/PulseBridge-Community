#!/usr/bin/env python3
"""Paired capture benchmark of the integrated engines through the public Client.

Results describe one host, and without --port the simulator, not a device. Every run is a fresh
process. A round runs each arm once, and the arm "none-again" repeats the run without
capture: its "loss" is the noise of the host itself.

Order (P-02): by default each block of four rounds is a Williams Latin square, so every arm runs
once in every position and follows every other arm once; blocks and the arm-to-row mapping are
drawn from --seed. --order random restores the earlier independent shuffle. Each session starts
with one warm-up run per arm (rows marked "warmup", round -1), which the report skips. Every row records its position. The acceptance statistic and limits are unchanged;
the report adds the loss by the arm's position, for reading only.

    run      one JSON line per run, appended to --out
    report   distributions, paired differences and confidence intervals

--wake POLICY[:RECORDS[:BUDGET_US]] sets the writer wake policy of both capture arms (V8.5).
The default, "default", leaves each engine at its own default (Python: batch:64:10000;
native: immediate, the V8.4 behaviour). It is recorded in the session line, and a report
refuses to pool sessions with different policies.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import random
import resource
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
ARMS = ('none', 'none-again', 'python', 'native')
LIMITS = (15, 10, 5)
SCREENS = dict(throughput_loss=15, cpu_overhead=30, complete_cpu_overhead=30)  # V8.4 acceptance limits S01 and S02.
PERCENTILES = (50, 95, 99, 99.9)
WILLIAMS = ((0, 1, 3, 2), (1, 2, 0, 3), (2, 3, 1, 0), (3, 0, 2, 1))  # Balanced for position and first-order carryover.


def orders(arms, rounds, order, rng):
    """The arm order of each round: a list of tuples."""
    if order == 'random' or len(arms) != 4:
        return [tuple(rng.sample(arms, len(arms))) for _ in range(rounds)]
    mapping, out = rng.sample(arms, 4), []
    while len(out) < rounds:
        for row in rng.sample(WILLIAMS, 4):
            out.append(tuple(mapping[i] for i in row))
    return out[:rounds]


def percentile(values, p):
    values = sorted(values)
    return values[min(len(values) - 1, int(len(values) * p / 100))]


def memory():
    fields = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines())
    return int(fields['VmRSS'].split()[0]), int(fields['VmHWM'].split()[0])


def native(handle):
    return handle.native_counters() if handle is not None and handle.engine == 'native' else {}


def wake_config(text):
    """CaptureConfig for POLICY[:RECORDS[:BUDGET_US]]; every other field keeps its default.

    "default" leaves the wake fields unset, so each engine uses its own default."""
    from pi import CaptureConfig
    if text == 'default':
        return CaptureConfig()
    policy, *rest = text.split(':')
    options = dict(wake_policy=policy)
    if rest:
        options['wake_batch_records'] = int(rest[0])
    if len(rest) > 1:
        options['wake_budget_s'] = int(rest[1]) / 1e6
    if len(rest) > 2:
        raise argparse.ArgumentTypeError('--wake is POLICY[:RECORDS[:BUDGET_US]]')
    try:
        return CaptureConfig(**options)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from e


def wake(handle):
    return {f'wake_{k}': v for k, v in handle.wake_counters().items() if k != 'policy'}


def client_run(engine, samples, port=None, config=None):
    """Unpaced acquisition: cost per sample between two observed sample indexes."""
    from pi import CaptureReader, Client, ClientConfig
    with tempfile.TemporaryDirectory() as directory:
        where = dict(backend='serial', port=port) if port else dict(backend='simulator', boot_wait=0)
        client = Client(ClientConfig(profile='fast', rate=0, warmup_rate=0, **where))
        try:
            client.open()
            path = Path(directory) / 'capture'
            total_cpu, accepted = time.process_time(), client.metrics().accepted
            handle = client.start_capture(path, engine=engine, config=config) if engine else None
            for _ in range(300):
                client.read_sample(5)
            before, first = native(handle), client.read_sample(5).index
            usage, cpu, start = resource.getrusage(resource.RUSAGE_SELF), time.process_time(), time.perf_counter()
            last = first
            while last < first + samples:
                last = client.read_sample(5).index
            wall, cpu = time.perf_counter() - start, time.process_time() - cpu
            after, count = resource.getrusage(resource.RUSAGE_SELF), last - first
            rss, _ = memory()
            result = dict(us=wall * 1e6 / count, cpu_us=cpu * 1e6 / count, rss_kib=rss,
                          switches=(after.ru_nvcsw - usage.ru_nvcsw) / count,
                          preempted=(after.ru_nivcsw - usage.ru_nivcsw) / count)
            # Includes starting, draining, flushing and closing the capture.
            result['complete_cpu_us'] = (time.process_time() - total_cpu) * 1e6 / (client.metrics().accepted - accepted)
            if handle:
                counters = native(handle)
                begin = time.perf_counter()
                status = handle.stop(timeout=10)
                result['complete_cpu_us'] = (time.process_time() - total_cpu) * 1e6 / (
                    client.metrics().accepted - accepted)
                result['stop_ms'] = (time.perf_counter() - begin) * 1e3
                if not status.complete or CaptureReader(path).verify().records != status.written:
                    raise RuntimeError(f'incomplete capture: {status}')
                result.update(high_water=status.high_water_records, offered=status.offered, written=status.written,
                              lost=status.rejected + status.failed + status.discarded, **wake(handle))
                if counters:
                    result.update(wakes_per_record=(counters['writer_waits'] - before['writer_waits']) / count,
                                  flushes=counters['flushes'],
                                  max_flush_delay_ms=counters['max_flush_delay_ns'] / 1e6)
            result['peak_kib'] = memory()[1]
            return result
        finally:
            client.close()


def offer_run(engine, samples, config=None):
    """Time the acquisition thread spends per record at a steady 1,000 records a second."""
    from pi.capture import _snapshot_from_row
    from pi.capture_selection import open_capture
    row = dict(index=0, request_id=1, sequence=1, boot_id='0123456789abcdef', symbol='IDLE', movement_pct=1.25,
               source='calibrated', latency_us=123.456, request_started_ns=10, received_ns=20, classified_ns=30, nonce=7)
    snapshot = _snapshot_from_row(row, 'software_fixture', 1)
    with tempfile.TemporaryDirectory() as directory:
        handle = open_capture(Path(directory) / 'c', session_id='12345678-1234-5678-1234-567812345678', generation=1,
                              engine=engine, config=config)
        costs, late, cpu, due = [], 0, time.process_time(), time.perf_counter_ns()
        for _ in range(samples):
            due += 1_000_000
            time.sleep(max(0, due - time.perf_counter_ns()) / 1e9)
            start = time.perf_counter_ns()
            if not handle._offer_sample(snapshot, 'software_fixture', 1):
                raise RuntimeError(handle.status())
            end = time.perf_counter_ns()
            costs.append((end - start) / 1000)
            late += end > due + 1_000_000
        cpu, counters, begin = time.process_time() - cpu, native(handle), time.perf_counter()
        status = handle.stop(timeout=10)
        result = {f'offer_p{p}_us': percentile(costs, p) for p in PERCENTILES}
        result.update(offer_max_us=max(costs), cpu_us=cpu * 1e6 / samples, late=late,
                      stop_ms=(time.perf_counter() - begin) * 1e3, high_water=status.high_water_records,
                      lost=status.rejected + status.failed + status.discarded, **wake(handle))
        if counters:
            result.update(wakes_per_record=counters['writer_waits'] / samples, flushes=counters['flushes'],
                          max_flush_delay_ms=counters['max_flush_delay_ns'] / 1e6)
        if not status.complete:
            raise RuntimeError(status)
        return result


def run(args):
    random.seed(args.seed)
    arms = ARMS if args.mode == 'client' else ('python', 'native')
    if args.order == 'balanced' and len(arms) == 4 and args.rounds % 4:
        raise SystemExit('--order balanced needs a multiple of 4 rounds')
    plan = orders(arms, args.rounds, args.order, random)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open('a') as out:
        print(json.dumps(dict(mode=args.mode, seed=args.seed, samples=args.samples, python=platform.python_version(),
                              platform=platform.platform(), cpus=os.cpu_count(), load=os.getloadavg(),
                              started=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                              order=args.order, warmup=args.warmup, wake=args.wake)), file=out, flush=True)
        warmup = [(-1, position, arm) for _ in range(args.warmup) for position, arm in enumerate(arms)]
        for number, position, arm in warmup + [(n, p, a) for n, row in enumerate(plan) for p, a in enumerate(row)]:
            load = os.getloadavg()[0]
            child = subprocess.run([sys.executable, '-B', __file__, 'one', '--mode', args.mode, '--arm', arm,
                                    '--samples', str(args.samples), '--wake', args.wake]
                                   + (['--port', args.port] if args.port else []),
                                   capture_output=True, text=True, timeout=300)
            if child.returncode:
                raise SystemExit(child.stderr)
            extra = dict(warmup=True) if number < 0 else {}
            print(json.dumps(dict(round=number, position=position, arm=arm, load=load, **extra,
                                  **json.loads(child.stdout))), file=out, flush=True)


def interval(values, statistic=statistics.median):
    """Percentile bootstrap over rounds, the independent unit."""
    rng = random.Random(0)
    draws = sorted(statistic(rng.choices(values, k=len(values))) for _ in range(4000))
    return [round(draws[100], 2), round(draws[3899], 2)]


def upper_bound(values):
    """One-sided 95% bound of the paired median, with the resamples and seed V8.4 set in advance."""
    rng = random.Random(840204)
    draws = sorted(statistics.median(rng.choices(values, k=len(values))) for _ in range(20000))
    return round(draws[18999], 2)


def report(args):
    sessions, rounds = [], {}
    for path in args.files:
        for line in path.read_text().splitlines():
            item = json.loads(line)
            if item.get('warmup') is True:
                continue  # Warm-up runs are never part of the statistics.
            if 'arm' in item:
                rounds.setdefault((len(sessions), item['round']), {})[item['arm']] = item
            else:
                sessions.append(item)
    # Sessions recorded before 'default' existed ran with --wake immediate.
    if len({session.get('wake', 'immediate') for session in sessions}) > 1:
        raise SystemExit('sessions with different --wake policies cannot be pooled')
    rounds = [item for item in rounds.values() if len(item) == (4 if 'none' in item else 2)]
    out = dict(sessions=sessions, rounds=len(rounds), arms={})
    for arm in rounds[0]:
        rows = [item[arm] for item in rounds]
        out['arms'][arm] = {key: dict(p5=round(percentile(values, 5), 3), median=round(statistics.median(values), 3),
                                      p95=round(percentile(values, 95), 3), max=round(max(values), 3))
                            for key in rows[0] if key not in ('arm', 'round', 'position', 'load', 'warmup')
                            for values in [[row[key] for row in rows]]}
    if 'none' in rounds[0]:
        out['throughput_loss_pct'] = {}
        for arm in ('none-again', 'native', 'python'):
            # The acceptance definition is unchanged: loss against the paired "none" run.
            loss = [100 * (1 - item['none']['us'] / item[arm]['us']) for item in rounds]
            out['throughput_loss_pct'][arm] = dict(
                median=round(statistics.median(loss), 2), median_ci95=interval(loss),
                mean=round(statistics.mean(loss), 2), stdev=round(statistics.stdev(loss), 2),
                min=round(min(loss), 2), p90=round(percentile(loss, 90), 2), max=round(max(loss), 2),
                rounds_over={str(limit): sum(value > limit for value in loss) for limit in LIMITS},
                rounds=[round(value, 2) for value in loss])
            # P-02: reading only. The acceptance screens below use every round, as before.
            by_position = {}
            for item, value in zip(rounds, loss):
                by_position.setdefault(str(item[arm]['position']), []).append(value)
            out['throughput_loss_pct'][arm]['by_position'] = {
                position: dict(rounds=len(values), median=round(statistics.median(values), 2),
                               max=round(max(values), 2), over_15=sum(value > 15 for value in values))
                for position, values in sorted(by_position.items())}
            if arm != 'none-again':
                # CPU time excludes most waiting, so it shows the engine's own cost.
                extra = [100 * (item[arm]['cpu_us'] / item['none']['cpu_us'] - 1) for item in rounds]
                out['throughput_loss_pct'][arm].update(extra_cpu_pct=round(statistics.median(extra), 2),
                                                       extra_cpu_ci95=interval(extra))
                bounds = dict(throughput_loss=upper_bound(loss), cpu_overhead=upper_bound(extra))
                if all('complete_cpu_us' in item[arm] for item in rounds):
                    complete = [100 * (item[arm]['complete_cpu_us'] / item['none']['complete_cpu_us'] - 1)
                                for item in rounds]
                    out['throughput_loss_pct'][arm]['extra_complete_cpu_pct'] = round(statistics.median(complete), 2)
                    bounds['complete_cpu_overhead'] = upper_bound(complete)
                out.setdefault('acceptance_screens', {})[arm] = {
                    key: dict(upper_95=bounds[key], limit=limit, within=bounds[key] <= limit)
                    for key, limit in SCREENS.items() if key in bounds}
        # Averaging both no-capture runs halves the baseline's share of the noise; secondary only.
        out['loss_against_mean_baseline_pct'] = {}
        for arm in ('native', 'python'):
            loss = [100 * (1 - (item['none']['us'] + item['none-again']['us']) / 2 / item[arm]['us'])
                    for item in rounds]
            out['loss_against_mean_baseline_pct'][arm] = dict(
                median=round(statistics.median(loss), 2), median_ci95=interval(loss),
                stdev=round(statistics.stdev(loss), 2), rounds_over_15=sum(value > 15 for value in loss))
    print(json.dumps(out, indent=1))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('run', 'one'):
        command = commands.add_parser(name)
        command.add_argument('--mode', choices=('client', 'offer'), default='client')
        command.add_argument('--samples', type=int, default=3000)
        command.add_argument('--port', help='serial port of a device for client mode; default is the simulator')
        command.add_argument('--wake', default='default',
                             help="POLICY[:RECORDS[:BUDGET_US]] of both capture arms; 'default' is each engine's default")
        if name == 'run':
            command.add_argument('--rounds', type=int, default=24)
            command.add_argument('--seed', type=int, default=1)
            command.add_argument('--out', type=Path, required=True)
            command.add_argument('--order', choices=('balanced', 'random'), default='balanced',
                                 help='balanced: Williams squares of 4 rounds (default); random: the earlier shuffle')
            command.add_argument('--warmup', type=int, default=1, help='warm-up runs per arm, excluded from the report')
        else:
            command.add_argument('--arm', choices=ARMS, required=True)
    commands.add_parser('report').add_argument('files', type=Path, nargs='+')
    args = parser.parse_args()
    if args.command == 'run':
        try:
            wake_config(args.wake)  # Refuse an invalid policy before the first run.
        except argparse.ArgumentTypeError as e:
            parser.error(str(e))
    if args.command == 'one':
        engine = None if args.arm.startswith('none') else args.arm
        config = wake_config(args.wake)
        print(json.dumps(client_run(engine, args.samples, args.port, config) if args.mode == 'client'
                         else offer_run(engine, args.samples, config)))
    else:
        (run if args.command == 'run' else report)(args)


if __name__ == '__main__':
    main()
