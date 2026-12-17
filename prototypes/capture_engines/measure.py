"""Paired capture-overhead measurement for every engine.

A development tool: results describe one host and one simulator, not a device.
client: the real Client and simulator, unpaced, with and without capture.
offer:  acquisition-thread cost of one record at a fixed pace.
"""
import argparse
from functools import partial
import json
import os
from pathlib import Path
import random
import resource
import statistics
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(Path(__file__).resolve().parent)]

import pi.capture as capture  # noqa: E402
from pi import Client, ClientConfig  # noqa: E402
from pi.capture_format import CaptureReader  # noqa: E402
from native_engine import Library, NativeCaptureHandle  # noqa: E402
from python_engine import OptimizedCaptureHandle  # noqa: E402

REFERENCE = capture.CaptureHandle


def engines():
    # /1 wakes the writer for every record, /16 in batches. Compare like with like.
    result = {'python': REFERENCE}
    for wake in (1, 16):
        result[f'python-optimized/{wake}'] = partial(OptimizedCaptureHandle, wake_records=wake)
    for path in filter(None, os.environ.get('PB_ENGINE_LIBS', '').split(':')):
        library = Library(path)
        for wake in (1, 16):
            result[f'{library.name}/{wake}'] = partial(NativeCaptureHandle, library, wake_records=wake)
    return result


def client_run(engine, samples):
    """Return acquisition cost per sample between two observed sample indexes."""
    with tempfile.TemporaryDirectory() as directory, patch.object(capture, 'CaptureHandle', engine or REFERENCE):
        client = Client(ClientConfig(backend='simulator', profile='fast', rate=0, warmup_rate=0, boot_wait=0))
        try:
            client.open()
            path = Path(directory) / 'capture'
            handle = client.start_capture(path) if engine else None
            for _ in range(300):
                client.read_sample(5)
            first, cpu, start = client.read_sample(5).index, time.process_time(), time.perf_counter()
            last = first
            while last < first + samples:
                last = client.read_sample(5).index
            wall, cpu = time.perf_counter() - start, time.process_time() - cpu
            result = dict(us=wall * 1e6 / (last - first), cpu_us=cpu * 1e6 / (last - first))
            if handle:
                begin = time.perf_counter()
                status = handle.stop(timeout=10)
                result['stop_ms'] = (time.perf_counter() - begin) * 1e3
                if not status.complete or CaptureReader(path).verify().records != status.written:
                    raise RuntimeError(f'incomplete capture: {status}')
                result['high_water'] = status.high_water_records
            return result
        finally:
            client.close()


def client_mode(args):
    table = engines()
    runs = {name: [] for name in ['none', *table]}
    for _ in range(args.rounds):
        order = list(runs)
        random.shuffle(order)
        for name in order:
            runs[name].append(client_run(table.get(name), args.samples))
            # Keep each result, so an interrupted run is not lost.
            print(json.dumps({name: runs[name][-1]}), file=sys.stderr, flush=True)
    base = [r['us'] for r in runs['none']]
    out = {}
    for name, rows in runs.items():
        out[name] = {key: round(statistics.median(r[key] for r in rows), 2) for key in rows[0]}
        if name != 'none':
            # Throughput loss within each round; the interval resamples rounds.
            loss = [100 * (1 - b / r['us']) for b, r in zip(base, rows)]
            boot = sorted(statistics.median(random.choices(loss, k=len(loss))) for _ in range(4000))
            out[name].update(loss_pct=round(statistics.median(loss), 2),
                             loss_ci95=[round(boot[100], 2), round(boot[3899], 2)])
    return out


def offer_mode(args):
    row = dict(index=0, request_id=1, sequence=1, boot_id='0123456789abcdef', symbol='IDLE', movement_pct=1.25,
               source='calibrated', latency_us=123.456, request_started_ns=10, received_ns=20, classified_ns=30, nonce=7)
    out = {}
    for name, engine in engines().items():
        snapshot = capture._snapshot_from_row(row, 'software_fixture', 1)
        with tempfile.TemporaryDirectory() as directory:
            handle = engine(Path(directory) / 'c', session_id='12345678-1234-5678-1234-567812345678', generation=1)
            costs, before = [], resource.getrusage(resource.RUSAGE_SELF)
            due = time.perf_counter_ns()
            for _ in range(args.samples):
                due += 1_000_000
                time.sleep(max(0, due - time.perf_counter_ns()) / 1e9)
                start = time.perf_counter_ns()
                if not handle._offer_sample(snapshot, 'software_fixture', 1):
                    raise RuntimeError(handle.status())
                costs.append(time.perf_counter_ns() - start)
            after = resource.getrusage(resource.RUSAGE_SELF)
            begin = time.perf_counter()
            status = handle.stop(timeout=10)
            stop = time.perf_counter() - begin
            assert status.complete
        costs.sort()
        out[name] = {f'p{p}': round(costs[min(len(costs) - 1, int(len(costs) * p / 100))] / 1000, 1)
                     for p in (50, 95, 99, 99.9)}
        seconds = after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime
        out[name].update(cpu_us=round(seconds * 1e6 / args.samples, 1),
                         switches=round((after.ru_nvcsw - before.ru_nvcsw) / args.samples, 2),
                         stop_ms=round(stop * 1e3, 2), high_water=status.high_water_records)
        if isinstance(handle, NativeCaptureHandle):
            c = handle.counters()
            out[name].update({k: c[k] for k in ('writer_waits', 'flushes', 'os_writes')},
                             max_flush_delay_ms=round(c['max_flush_delay_ns'] / 1e6, 1))
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('client', 'offer'))
    parser.add_argument('--samples', type=int, default=3000)
    parser.add_argument('--rounds', type=int, default=12)
    parser.add_argument('--seed', type=int, default=1)
    args = parser.parse_args()
    random.seed(args.seed)
    result = client_mode(args) if args.mode == 'client' else offer_mode(args)
    print(json.dumps(dict(mode=args.mode, python=sys.version.split()[0], samples=args.samples, rounds=args.rounds,
                          seed=args.seed, results=result), indent=1))


if __name__ == '__main__':
    main()
