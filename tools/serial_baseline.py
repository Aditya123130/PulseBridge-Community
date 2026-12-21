#!/usr/bin/env python3
"""Cost and timing of the V8.5 native serial transport over pseudo-terminals (stage A2).

    python tools/serial_baseline.py --out FILE.json [--quick]          the transport
    python tools/serial_baseline.py --burst --out FILE.json [--quick]  burst timing (V85-D13)
    python tools/serial_baseline.py --capture --out FILE.json [--quick]  cost of a capture

The first form measures, one session at a time: the closed loop of the native program and
of the existing Python client against the same software device; where the time of an
exchange goes; the cost of a capture; start, stop and cancellation; and the cost of the
CRC. The second form measures how late the native burst workload sends its requests, and
the same schedule on the same machine without the runtime, idle and under load. The third
compares closed loops with and without a capture, in pairs, with the statistic of
tools/capture_benchmark.py. The first form needs the packaged libraries: python native/build.py.

The device is software behind a pseudo-terminal: no result says anything about a UART, a
USB adapter or an ESP32, and none is a performance acceptance. --quick checks that the
tool works and gives no usable numbers.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import resource
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests import runtime_native_fixture as fixture  # noqa: E402
from tools.capture_benchmark import upper_bound  # noqa: E402

LATE_NS = 1_000_000  # The threshold of tools/workload_study.py for a late request.
STAGES = dict(producer_lateness=('due_ns', 'request_started_ns'), request_write=('request_started_ns', 'written_ns'),
              device_and_terminal=('written_ns', 'received_ns'), parse_check_analyse=('received_ns', 'classified_ns'),
              exchange=('request_started_ns', 'classified_ns'))


def spread(values):
    values = sorted(values)
    at = lambda share: values[min(len(values) - 1, int(len(values) * share))]  # noqa: E731
    return dict(n=len(values), minimum=values[0], median=statistics.median(values), p95=at(.95), p99=at(.99),
                p999=at(.999), maximum=values[-1])


def build(directory):
    module = fixture.builder()
    program = module.build_runtime(directory)[1]
    objects = module.compile_objects(directory, module.RUNTIME_SOURCES, module.runtime_flags())
    bench = directory / 'serial_bench'
    subprocess.run([*module.compiler(), '-std=c++20', '-O2', '-Wall', '-Wextra', '-pthread', '-static-libstdc++',
                    f'-I{ROOT / "native"}', str(ROOT / 'tests/native/serial_bench.cpp'), *map(str, objects),
                    '-o', str(bench)], check=True)
    return program, module.build_device(directory), bench


def usage(rows):
    # Not ru_maxrss: a child starts with the peak of the process that forked it.
    return dict(cpu_ns=round((rows.ru_utime + rows.ru_stime) * 1e9), sleeps=rows.ru_nvcsw, preemptions=rows.ru_nivcsw)


def process_state(pid):
    """Memory, threads and descriptors of a running process."""
    fields = dict(line.split(':', 1) for line in Path(f'/proc/{pid}/status').read_text().splitlines())
    return dict(peak_rss_kib=int(fields['VmHWM'].split()[0]), rss_kib=int(fields['VmRSS'].split()[0]),
                threads=int(fields['Threads']), descriptors=len(os.listdir(f'/proc/{pid}/fd')))


def measured(command, log):
    """(output lines, resource usage) of a program that must succeed."""
    with open(log, 'w+') as out:
        process = subprocess.Popen([str(part) for part in command], stdout=out)
        _, status, rows = os.wait4(process.pid, 0)
        process.returncode = os.waitstatus_to_exitcode(status)
        out.seek(0)
        lines = out.read().splitlines()
    if process.returncode != 0:
        raise RuntimeError(f'{command} ended with {process.returncode}: {lines[-1:]}')
    return lines, usage(rows)


class Device:
    def __init__(self, program, *options):
        self.process = subprocess.Popen([str(program), '--seconds', '300', *map(str, options)], stdout=subprocess.PIPE, text=True)
        self.path = self.process.stdout.readline().strip()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.process.send_signal(signal.SIGTERM)
        self.report = json.loads(self.process.stdout.read())
        _, _, rows = os.wait4(self.process.pid, 0)
        self.process.returncode = 0
        self.report['usage'] = usage(rows)


def native(program, device, directory, events, *options):
    lines, used = measured([program, '--port', device.path, '--events', events, '--timeout-ms', 2000, *options],
                           directory / 'session.jsonl')
    summary = json.loads(lines[-1])
    if (summary['outcome'], summary['samples']) != ('complete', events):
        raise RuntimeError(f'incomplete session: {summary}')
    return lines[:-1], summary, used


def closed_native(program, device_program, directory, events, *faults, options=()):
    with Device(device_program, *faults) as device:
        _, summary, used = native(program, device, directory, events, '--queue', 65536, *options)
    m = summary['metrics']
    return dict(events=events, events_per_second=events / m['running_ns'] * 1e9,
                cpu_ns_per_event=m['acquire_cpu_ns'] / events, process_cpu_ns_per_event=used['cpu_ns'] / events,
                reads_per_event=m['reads'] / events, bytes_per_read=m['bytes_rx'] / m['reads'],
                received_bytes_per_second=m['bytes_rx'] / m['running_ns'] * 1e9, sleeps_per_event=used['sleeps'] / events,
                exchange_mean_ns=m['exchange']['sum_ns'] / events,
                device_cpu_ns_per_event=device.report['usage']['cpu_ns'] / events, timeouts=m['timeouts'])


def python_client(port, plane, events):
    """Child process: the existing Python transport, closed loop. Prints one JSON object."""
    from pi.app import RunConfig
    from pi.engine import State
    from pi.transport import SerialWorker
    with tempfile.TemporaryDirectory() as folder:
        args = RunConfig(port=port, profile='fast', baud=460800, rate=0, warmup_rate=0, threshold=2.0, timeout=2,
                         boot_wait=0, board_profile=1, protocol='3', history=None, device_seed=0, log='off', quiet=True,
                         target_us=9000, terminal='tape', run_dir=Path(folder), data_plane=plane)
        stop, state = threading.Event(), State(0, 2.0)
        worker = SerialWorker(state, args, stop)
        worker.start()
        marks = []
        for total in (events // 10, events + events // 10):  # The first tenth warms up.
            while state.total < total:
                time.sleep(.002)
            used = resource.getrusage(resource.RUSAGE_SELF)
            marks.append((state.total, time.monotonic_ns(), time.process_time_ns(), used.ru_nvcsw))
        stop.set()
        worker.join(10)
    count, wall, cpu, sleeps = (b - a for a, b in zip(*marks))
    print(json.dumps(dict(events=count, events_per_second=count / wall * 1e9, process_cpu_ns_per_event=cpu / count,
                          sleeps_per_event=sleeps / count,
                          peak_rss_kib=process_state('self')['peak_rss_kib'], errors=dict(state.errors))))


def closed_python(device_program, directory, plane, events):
    with Device(device_program) as device:
        lines, _ = measured([sys.executable, __file__, '--python-client', device.path, plane, events], directory / 'python.json')
    return json.loads(lines[-1])


def closed_loop(program, device, directory, rounds, events):
    kinds = dict(native=lambda: closed_native(program, device, directory, events),
                 native_fragmented=lambda: closed_native(program, device, directory, events, '--fragment', 11),
                 python=lambda: closed_python(device, directory, 'python', events // 4),
                 python_native_parser=lambda: closed_python(device, directory, 'native', events // 4))
    rows = {name: [] for name in kinds}
    for number in range(rounds):  # The order rotates, so a drift affects every kind.
        names = list(kinds)
        for name in names[number % 4:] + names[:number % 4]:
            rows[name].append(kinds[name]())
    return dict(raw=rows, summary={name: {key: statistics.median(run[key] for run in runs) for key in runs[0] if key != 'errors'}
                                   for name, runs in rows.items()})


def stages(program, device_program, directory, rounds, events):
    """Every event of paced sessions, split at the timestamps that a sample carries."""
    values = {name: [] for name in STAGES}
    for _ in range(rounds):
        with Device(device_program) as device:
            lines, _, _ = native(program, device, directory, events, '--periodic', 1_000_000, '--samples', '--queue', 65536)
        for row in map(json.loads, lines):
            for name, (begin, end) in STAGES.items():
                values[name].append(row[end] - row[begin])
    return dict(events_per_second=1000, **{name: spread(column) for name, column in values.items()})


def captures(program, device_program, directory, rounds, events):
    kinds = dict(no_capture=(), capture_immediate=('--wake', 'immediate'), capture_batch=('--wake', 'batch'))
    rows = {name: [] for name in kinds}
    for number in range(rounds):
        names = list(kinds)
        for name in names[number % 3:] + names[:number % 3]:
            path = directory / 'capture'
            options = ['--capture', path, '--capture-queue', 65536, *kinds[name]] if kinds[name] else []
            with Device(device_program) as device:
                _, summary, used = native(program, device, directory, events, '--periodic', 333_333, '--queue', 65536, *options)
            rows[name].append(dict(acquire_cpu_ns_per_event=summary['metrics']['acquire_cpu_ns'] / events,
                                   process_cpu_ns_per_event=used['cpu_ns'] / events,
                                   written=summary['capture']['written'], rejected=summary['capture']['rejected']))
            path.unlink(missing_ok=True)
    return dict(events_per_second=3000, raw=rows,
                summary={name: {key: statistics.median(run[key] for run in runs) for key in runs[0]} for name, runs in rows.items()})


def closed_captures(program, device_program, directory, rounds, events):
    """Loss of throughput and added CPU of a capture in the closed loop, paired by round."""
    kinds = dict(none=None, immediate='immediate', batch='batch')
    rows = {name: [] for name in kinds}
    for number in range(rounds):
        names = list(kinds)
        for name in names[number % 3:] + names[:number % 3]:
            path = directory / 'capture'
            options = ['--capture', path, '--capture-queue', 65536, '--wake', name] if kinds[name] else []
            rows[name].append(closed_native(program, device_program, directory, events, options=options))
            path.unlink(missing_ok=True)
    result = {}
    for name in ('immediate', 'batch'):
        pairs = list(zip(rows['none'], rows[name]))
        values = dict(throughput_loss_percent=[100 * (1 - b['events_per_second'] / a['events_per_second']) for a, b in pairs])
        for key in ('process_cpu_ns_per_event', 'cpu_ns_per_event'):
            values[key.replace('_ns_per_event', '_overhead_percent')] = [100 * (b[key] / a[key] - 1) for a, b in pairs]
        result[name] = {key: dict(median=statistics.median(column), upper_bound=upper_bound(column), rounds=column)
                        for key, column in values.items()}
    return dict(raw=rows, summary=result)


def lifecycle(program, device_program, rounds):
    """Start, stop while waiting, and a stop during the start."""
    rows = dict(start_ns=[], stop_ns=[], signal_to_exit_ns=[], signal_during_start_to_exit_ns=[])
    states = []
    for _ in range(rounds):
        with Device(device_program) as device:
            for key, wait in (('signal_to_exit_ns', 0), ('signal_during_start_to_exit_ns', .3)):
                process = subprocess.Popen([str(program), '--port', device.path, '--samples', '--periodic', '10000000000'],
                                           stdout=subprocess.PIPE, text=True)
                if wait:
                    time.sleep(wait)
                else:
                    process.stdout.readline()
                    time.sleep(.05)  # Now it waits for the next due time.
                    states.append(process_state(process.pid))
                begin = time.monotonic_ns()
                process.send_signal(signal.SIGTERM)
                out, _ = process.communicate(timeout=30)
                rows[key].append(time.monotonic_ns() - begin)
                if not wait:
                    metrics = json.loads(out.splitlines()[-1])['metrics']
                    rows['start_ns'].append(metrics['start_ns'])
                    rows['stop_ns'].append(metrics['stop_ns'])
    return dict(running=states, **{name: spread(column) for name, column in rows.items()})


def classify(samples):
    """Why was each late request late? Its own wake-up, or the exchange before it still running."""
    late, causes = [], dict(own_wakeup=0, backlog_of_a_late_wakeup=0, backlog_of_a_long_exchange=0)
    previous_end, root = 0, 'own_wakeup'
    for row in samples:
        lateness = row['request_started_ns'] - row['due_ns']
        exchange = row['classified_ns'] - row['request_started_ns']
        if previous_end <= row['due_ns']:
            root = 'own_wakeup'
        elif root == 'own_wakeup':
            root = 'backlog_of_a_late_wakeup'
        if lateness > LATE_NS:
            causes[root] += 1
        late.append(lateness)
        if exchange > LATE_NS // 2:
            root = 'backlog_of_a_long_exchange'
        previous_end = row['classified_ns']
    return late, causes


def burst_run(program, bench, directory, events, runtime):
    row = dict(load=os.getloadavg()[0])
    if runtime:
        lines, used = measured([program, '--workload', 'burst', '--samples', '--queue', 4096, '--events', events], directory / 'burst.jsonl')
        *samples, summary = map(json.loads, lines)
        row.update(valid=summary['outcome'] == 'complete' and len(samples) == events)
        late, row['late_causes'] = classify(samples)
        row['exchange_ns'] = spread([s['classified_ns'] - s['request_started_ns'] for s in samples])
    else:
        lines, used = measured([bench, 'timer', events], directory / 'timer.json')
        late = json.loads(lines[-1])['late_ns']
        row.update(valid=len(late) == events)
    row.update(used, late=sum(value > LATE_NS for value in late), events=len(late), lateness_ns=spread(late))
    row['late_share'] = row['late'] / len(late)
    return row


def burst(program, bench, directory, pairs, loaded_pairs, events):
    """Pairs of the runtime and the bare timer. Every run is kept, whatever it shows."""
    result = {}
    for condition, count in (('idle', pairs), ('loaded', loaded_pairs)):
        # Two busy processes for each CPU, so the scheduler must share the CPUs.
        busy = [subprocess.Popen([sys.executable, '-c', 'while True: pass']) for _ in range(2 * os.cpu_count() if condition == 'loaded' else 0)]
        try:
            rows = dict(runtime=[], timer=[])
            for number in range(count):
                for name in ('runtime', 'timer') if number % 2 == 0 else ('timer', 'runtime'):
                    rows[name].append(burst_run(program, bench, directory, events, name == 'runtime'))
        finally:
            for process in busy:
                process.kill()
                process.wait()
        result[condition] = dict(raw=rows, summary={name: dict(
            runs=len(runs), invalid=sum(not run['valid'] for run in runs), late_events=sum(run['late'] for run in runs),
            late_share=spread([run['late_share'] for run in runs]), p99_ns=spread([run['lateness_ns']['p99'] for run in runs]),
            max_ns=spread([run['lateness_ns']['maximum'] for run in runs]),
            **({'late_causes': {key: sum(run['late_causes'][key] for run in runs) for key in runs[0]['late_causes']}}
               if name == 'runtime' else {})) for name, runs in rows.items()})
    return result


def git(*arguments):
    return subprocess.run(['git', *arguments], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--burst', action='store_true')
    mode.add_argument('--capture', action='store_true')
    parser.add_argument('--quick', action='store_true')
    parser.add_argument('--python-client', nargs=3, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.python_client:
        port, plane, events = args.python_client
        return python_client(port, plane, int(events))
    if args.out is None or args.out.exists():
        parser.error('--out needs a file that does not exist')
    q = args.quick
    report = dict(kind='serial_burst' if args.burst else 'serial_capture' if args.capture else 'serial_baseline', provisional=True, usable=not q,
                  source_kind='software_fixture', commit=git('rev-parse', 'HEAD'), dirty=bool(git('status', '--porcelain')),
                  machine=platform.machine(), kernel=platform.release(), cpus=os.cpu_count(),
                  compiler=fixture.builder().compiler(), python=platform.python_version())
    with tempfile.TemporaryDirectory(prefix='pulsebridge-serial-baseline-') as name:
        directory = Path(name)
        program, device, bench = build(directory)
        report['load_before'] = os.getloadavg()
        if args.burst:
            report['burst'] = burst(program, bench, directory, 1 if q else 15, 1 if q else 5, 250 if q else 4000)
        elif args.capture:
            report['closed_captures'] = closed_captures(program, device, directory, 2 if q else 12, 400 if q else 8000)
        else:
            report['closed_loop'] = closed_loop(program, device, directory, 1 if q else 5, 800 if q else 20_000)
            report['stages'] = stages(program, device, directory, 1 if q else 3, 200 if q else 5000)
            report['captures'] = captures(program, device, directory, 1 if q else 3, 300 if q else 6000)
            report['lifecycle'] = lifecycle(program, device, 1 if q else 5)
            report['crc'] = json.loads(measured([bench, 'crc', 10_000 if q else 20_000_000], directory / 'crc.json')[0][-1])
        report['load_after'] = os.getloadavg()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=1) + '\n', encoding='utf-8')
    shown = json.loads(json.dumps(report))
    for part in [shown.get('closed_loop'), shown.get('captures'), shown.get('closed_captures'), *shown.get('burst', {}).values()]:
        if part:
            del part['raw']
    print(json.dumps(shown, indent=1))


if __name__ == '__main__':
    main()
