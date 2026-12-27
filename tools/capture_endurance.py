#!/usr/bin/env python3
"""Repeated captures for a set time, with resource checks and forced kills.

    run      work until --seconds in total are logged; the same --out resumes
    report   totals and resource trends of a log

Every capture is verified against the session that produced it. The first failure
is logged, keeps its file and ends the run. With --port a device replaces the
simulator. Simulator results say nothing about a device or its USB link.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import random
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
MIN_FREE_BYTES = 1 << 30  # Captures are limited to 256 MiB by default.


def identity():
    """One hash over every source and library byte in use; it must not change during a run."""
    import pi
    digest = hashlib.sha256()
    for path in sorted(Path(pi.__file__).parent.rglob('*')):
        if path.suffix in ('.py', '.so'):
            digest.update(str(path.name).encode() + path.read_bytes())
    return digest.hexdigest()


def resources():
    fields = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines())
    return dict(rss_kib=int(fields['VmRSS'].split()[0]), threads=int(fields['Threads']),
                fds=len(os.listdir('/proc/self/fd')))


def open_client(args):
    from pi import Client, ClientConfig
    where = dict(backend='serial', port=args.port) if args.port else dict(backend='simulator', boot_wait=0)
    return Client(ClientConfig(profile=args.profile, rate=args.rate, warmup_rate=args.rate, **where)).open()


def samples(path):
    """Indexes in a file that was just verified or recovered; recovered files lack a footer."""
    with open(path, 'rb') as file:
        records = (json.loads(line)['data'] for line in file)
        return [record['payload']['index'] for record in records if record['kind'] == 'sample']


def check(condition, *detail):
    if not condition:
        raise RuntimeError(f'check failed: {detail}')


def observe(client, totals):
    """Read the diagnostic snapshot during a capture and check what must hold in every one of them."""
    capture = client._runtime_snapshot()['capture']
    if capture is None or capture['progress'] is None:
        return
    p = capture['progress']
    check(p['offered'] == p['admitted'] + p['rejected'], p)
    check(p['admitted'] == p['written'] + p['failed'] + p['discarded'] + p['pending'], p)
    check(p['flushed'] <= p['written'] and p['durable'] is None, p)  # Nothing is synced before the end.
    totals['snapshots'] += 1
    totals['most_pending'] = max(totals['most_pending'], p['pending'])


def capture_once(client, path, args, choose, totals):
    """One capture, ended by stop or cancel at a random moment."""
    from pi import CaptureReader, recover_capture
    handle = client.start_capture(path, engine=args.engine)
    check(handle.engine == args.engine, handle.engine)
    end = time.monotonic() + choose.uniform(*args.length)
    observed = time.monotonic()
    while time.monotonic() < end:
        client.read_sample(10)
        if args.snapshots and time.monotonic() - observed >= args.snapshots:
            observe(client, totals)
            observed = time.monotonic()
    cancel = choose.random() < .2
    status = handle.stop(timeout=30, cancel=cancel)
    check(not status.writer_alive and status.primary_error is None and status.pending == 0, status)
    check(status.offered == status.admitted + status.rejected, status)
    check(status.admitted == status.written + status.failed + status.discarded, status)
    if cancel:
        check(status.state == 'cancelled' and not status.complete, status)
        recover_capture(path)
    else:
        check(status.complete, status)
        check(CaptureReader(path).verify().records == status.written, status)
        stored = samples(path)
        check(stored == list(range(stored[0], stored[0] + len(stored))), 'missing or repeated sample')
    return status.written


def killed_once(path, args, choose):
    """Kill a capturing process; what reached the file must recover as an unbroken prefix."""
    from pi import CaptureError, CaptureReader, recover_capture
    command = [sys.executable, '-B', __file__, 'victim', '--engine', args.engine, '--profile', args.profile,
               '--rate', str(args.rate), '--file', str(path)] + (['--port', args.port] if args.port else [])
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as victim:
        try:
            check(victim.stdout.readline() == 'capturing\n', 'the process did not start capturing')
            time.sleep(choose.uniform(.1, 1))
            check(victim.poll() is None, 'the process ended early')
        finally:
            victim.kill()
    check(victim.returncode == -signal.SIGKILL, victim.returncode)
    try:
        CaptureReader(path).verify()
    except CaptureError:
        pass
    else:
        raise RuntimeError('a killed capture verified as complete')
    target = path.with_name('recovered')
    try:
        recover_capture(path, target)
        stored = samples(target)
        check(stored == list(range(stored[0], stored[0] + len(stored))) if stored else True, 'recovered samples')
        return len(stored)
    finally:
        target.unlink(missing_ok=True)


def victim(args):
    client = open_client(args)
    client.start_capture(args.file, engine=args.engine)
    client.read_sample(10)
    print('capturing', flush=True)
    while True:
        client.read_sample(10)


def read_log(path):
    items = []
    for line in path.read_text().splitlines() if path.exists() else ():
        try:
            items.append(json.loads(line))
        except ValueError:
            pass  # A killed run can leave a torn line; only its last interval is lost.
    return items


def run(args):
    settings = {key: getattr(args, key) for key in ('engine', 'port', 'profile', 'rate', 'length', 'seed')}
    if args.snapshots:
        settings['snapshots'] = args.snapshots
    settings = json.loads(json.dumps(settings))
    earlier = read_log(args.out)
    if any(item.get('settings', settings) != settings for item in earlier):
        raise SystemExit('This log used other settings; choose another --out')
    if any('failure' in item for item in earlier):
        raise SystemExit('This log already ends in a failure; investigate it first')
    done = sum(item.get('seconds', 0) for item in earlier)
    sessions = sum('settings' in item for item in earlier)
    source, choose = identity(), random.Random(f'{args.seed}/{sessions}')
    args.out.parent.mkdir(parents=True, exist_ok=True)
    stop = threading.Event()
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, lambda *_: stop.set())
    totals = dict(captures=0, kills=0, reopened=0, records=0)
    if args.snapshots:
        totals.update(snapshots=0, most_pending=0)
    with args.out.open('a') as out, tempfile.TemporaryDirectory(dir=args.work) as directory:
        def log(**item):
            out.write(json.dumps(item) + '\n')
            out.flush()
            os.fsync(out.fileno())
        if earlier:
            out.write('\n')  # Ends a torn line.
        log(settings=settings, source=source, python=platform.python_version(), platform=platform.platform(),
            machine=platform.machine(), started=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))
        path, number, client, baseline = Path(directory) / 'capture', 0, None, None
        begin = last = time.monotonic()

        def interval():
            nonlocal last
            now = time.monotonic()
            log(seconds=round(now - last, 3), **totals, **resources())
            last = now
            totals.update(dict.fromkeys(totals, 0))
        try:
            while not stop.is_set() and done + time.monotonic() - begin < args.seconds:
                number += 1
                check(shutil.disk_usage(directory).free > MIN_FREE_BYTES, 'too little free space')
                if args.kill_every and number % args.kill_every == 0:
                    if client is not None and args.port:  # A port has one owner.
                        client.close()
                        client = None
                    totals['records'] += killed_once(path, args, choose)
                    totals['kills'] += 1
                else:
                    if client is None:
                        client = open_client(args)
                        totals['reopened'] += 1
                    totals['records'] += capture_once(client, path, args, choose, totals)
                    totals['captures'] += 1
                    if choose.random() < .1:
                        client.close()
                        client = None
                        used = resources()
                        used.pop('rss_kib')
                        baseline = baseline or used
                        check(used == baseline, 'threads or files left open', used, baseline)
                path.unlink()
                if time.monotonic() - last >= args.interval:
                    interval()
                    check(identity() == source, 'source or library bytes changed during the run')
            interval()
        except Exception as error:
            kept = args.out.with_suffix('.failed-capture')
            if path.exists():
                shutil.copyfile(path, kept)
            log(failure=f'{type(error).__name__}: {error}', cycle=number, totals=totals, **resources())
            raise
        finally:
            if client is not None:
                client.close()
    print(json.dumps(summary(read_log(args.out)), indent=1))


def summary(items):
    ticks = [item for item in items if 'seconds' in item]
    if not ticks:
        return dict(failures=[item['failure'] for item in items if 'failure' in item], seconds=0)
    quarter = max(1, len(ticks) // 4)
    return dict(seconds=round(sum(item['seconds'] for item in ticks), 1),
                sessions=sum('settings' in item for item in items),
                **{key: sum(item[key] for item in ticks) for key in ('captures', 'kills', 'reopened', 'records')},
                rss_kib={name: statistics.median(item['rss_kib'] for item in part)
                         for name, part in (('first_quarter', ticks[:quarter]), ('last_quarter', ticks[-quarter:]))},
                most_threads=max(item['threads'] for item in ticks), most_fds=max(item['fds'] for item in ticks),
                sources=sorted({item['source'] for item in items if 'source' in item}),
                failures=[item['failure'] for item in items if 'failure' in item])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('run', 'victim'):
        command = commands.add_parser(name)
        command.add_argument('--engine', choices=('python', 'native'), required=True)
        command.add_argument('--port', help='serial port of a device; default is the simulator')
        command.add_argument('--profile', default='fast')
        command.add_argument('--rate', type=float, default=0)
        if name == 'victim':
            command.add_argument('--file', type=Path, required=True)
            continue
        command.add_argument('--seconds', type=float, required=True, help='total over all resumed runs')
        command.add_argument('--out', type=Path, required=True)
        command.add_argument('--work', type=Path, help='directory for the captures in progress')
        command.add_argument('--length', type=float, nargs=2, default=(.05, 3), metavar=('MIN', 'MAX'))
        command.add_argument('--interval', type=float, default=60)
        command.add_argument('--kill-every', type=int, default=10, help='0 disables forced kills')
        command.add_argument('--seed', type=int, default=1)
        command.add_argument('--snapshots', type=float, default=0, metavar='SECONDS',
                             help='read and check the diagnostic snapshot this often during a capture')
    commands.add_parser('report').add_argument('file', type=Path)
    args = parser.parse_args()
    if args.command == 'report':
        print(json.dumps(summary(read_log(args.file)), indent=1))
    else:
        (run if args.command == 'run' else victim)(args)


if __name__ == '__main__':
    main()
