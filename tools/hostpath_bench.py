"""Host processing-path benchmark (V8.5 M01/M15). Software only, no device timing.

Drives the real ``SerialWorker.exchange`` and ``SampleBuffer.publish`` with an
in-memory loopback device whose responses are precomputed, so device emulation
cost stays outside the measured boundary.

Boundaries (master plan section 14), all from one process monotonic clock:

* T0  ``received_ns``: the read returning the response bytes completed;
* T2  ``classified_ns``: parsing, identity checks and analysis completed;
* T3  accepted: ``SampleBuffer.publish`` (state, telemetry, capture admission and
  application queue) returned.

Host latency = T3 - T0.  ``exchange_ns`` additionally covers the request write
and the loopback read (T3 - request start).  CPU/event uses process CPU time over
the measured block, so it includes the consumer thread and any capture writer.

The loopback device answers synchronously: there is no transport wait, so the
closed-loop rate is the host software service capacity, not a USB or ESP32 rate.
Results on WSL2 or a laptop with known memory errors are provisional.

With ``--rate`` each request starts at a fixed schedule (open loop, RATE_EPS events
per second): the loop sleeps until the next start, as a real reader waits for the
device, so two versions can be compared at the same offered load.  A request that
starts after its scheduled time is counted in ``late``; latency still runs from T0.
"""
from __future__ import annotations

import argparse
import binascii
import gc
import json
import os
from pathlib import Path
import platform
import random
import resource
import struct
import subprocess
import sys
import tempfile
import threading
import time
import tracemalloc
import uuid
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pi.protocol import RESPONSE  # noqa: E402
from pi.engine import State  # noqa: E402
from pi.observability import ObservationStore  # noqa: E402
from pi.session import SampleBuffer  # noqa: E402

NONCE = 0x12345678
BOOT = 0x53494D33


def make_frames(count: int, seed: int, malformed_every: int = 0) -> list[bytes]:
    """Responses for request ids 1..count, generated like the PTY fixture."""
    rng = random.Random(seed)
    frames = []
    counts = [0] * 6
    for request in range(1, count + 1):
        symbol = (request - 1) % 6
        counts[symbol] += 1
        movement = rng.randint(-5000, 5000) + rng.randint(-5000, 5000)
        if counts[symbol] % 17 == 0:
            movement = rng.randint(24000, 34000) * (-1 if (counts[symbol] // 17) % 2 == 0 else 1)
        raw = RESPONSE.pack(b'PB', 3, 2, NONCE, request, BOOT, request, request * 50 & 0xFFFFFFFF,
                            movement, symbol, 1, 0)
        frame = raw + struct.pack('<H', binascii.crc_hqx(raw, 0xFFFF))
        if malformed_every and request % malformed_every == 0:
            # Leading noise and a corrupted copy: exercises resynchronization.
            frame = b'\x00PB' + frame[:20] + bytes([frame[20] ^ 0xFF]) + frame[21:] + frame
        frames.append(frame)
    return frames


class LoopbackDevice:
    """Trusted in-memory Transport: the response is available on write."""
    source_kind = 'custom'

    def __init__(self, frames: list[bytes]):
        self.frames = frames
        self.pending = b''

    def open(self, stop): pass
    def configure(self, baud): pass
    def reset_input(self): self.pending = b''
    def close(self): pass

    def write(self, data, timeout, stop):
        request = int.from_bytes(data[8:12], 'little')
        self.pending = self.frames[request - 1]
        return len(data)

    def read(self, maximum, timeout, stop):
        data, self.pending = self.pending[:maximum], self.pending[maximum:]
        return data


# CaptureConfig fields for every capture (--wake, --stage-timing); empty keeps the defaults.
WAKE: dict = {}


def parse_wake(text):
    """POLICY[:RECORDS[:BUDGET_US]], as tools/capture_benchmark.py --wake."""
    policy, *rest = text.split(':')
    if len(rest) > 2:
        raise argparse.ArgumentTypeError('--wake is POLICY[:RECORDS[:BUDGET_US]]')
    options = dict(wake_policy=policy)
    if rest:
        options['wake_batch_records'] = int(rest[0])
    if len(rest) > 1:
        options['wake_budget_s'] = int(rest[1]) / 1e6
    from pi.capture_models import CaptureConfig
    try:
        CaptureConfig(**options)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from e
    return options


def make_worker(engine: str, directory: Path, capture: str | None):
    """Construct the worker exactly as Client.open does for an SDK session."""
    from pi.app import RunConfig
    from pi.transport import SerialWorker
    args = RunConfig(
        port='auto', profile='fast', baud=460800, rate=0, warmup_rate=0, threshold=2.0,
        timeout=.25, boot_wait=0, board_profile=1, protocol='3', history=None, device_seed=0,
        log='off', quiet=True, target_us=9000, terminal='tape', run_dir=directory,
        data_plane=engine)
    stop = threading.Event()
    state = State(0, 2.0)
    observations = ObservationStore(str(uuid.uuid4()), 1)
    buffer = SampleBuffer(4096, 1, observations)
    worker = SerialWorker(state, args, stop)
    worker.observations = observations
    worker.sample_buffer = buffer
    if engine != 'python' and getattr(worker, 'data_plane', 'python') != engine:
        raise SystemExit(f'data plane {engine!r} is not available in this source tree')
    # Post-negotiation identity, as negotiate() leaves it.
    worker.nonce, worker.request_id = NONCE, 0
    worker.expected_boot = worker.boot = f'{BOOT:08X}'
    worker.sequence = None
    worker.idle_seconds = float('inf')
    handle = None
    if capture:
        from pi.capture_models import CaptureConfig
        from pi.capture_selection import open_capture
        config = CaptureConfig(max_pending_records=65536, max_pending_bytes=64 << 20,
                               max_file_bytes=1 << 31, **WAKE)
        handle = open_capture(directory / 'bench.pbcap', session_id=str(uuid.uuid4()), generation=1,
                              config=config, engine=capture)
        with buffer._condition:  # As Client.start_capture attaches it.
            buffer._capture = handle
    return worker, state, buffer, stop, handle



def accept(worker, state, buffer, row):
    """The run loop's accepted path for one row (transport.py SerialWorker.run)."""
    histories = {s: len(w) for s, w in worker.analyzer.windows.items()}
    accepted_ns = buffer.publish(state, row, histories, state.connection_kind)
    stage_times = getattr(worker, 'stage_times', None)  # Absent before V8.5 A5.
    if stage_times is not None:
        stage_times.record(row['received_ns'], worker.validated_ns, row['classified_ns'], accepted_ns)
    worker.output(row)


def quantiles(values):
    values = sorted(values)
    n = len(values)
    def q(p):
        return values[min(n - 1, int(p * n))]
    return dict(n=n, p50=q(.5), p95=q(.95), p99=q(.99), p999=q(.999), max=values[-1],
                mean=sum(values) / n)


def run_block(engine, events, warmup, seed, capture=None, malformed_every=0, track_alloc=False, rate=0):
    frames = make_frames(warmup + events, seed, malformed_every)
    with tempfile.TemporaryDirectory(prefix='pb-hostpath-') as folder:
        worker, state, buffer, stop, handle = make_worker(engine, Path(folder), capture)
        device = LoopbackDevice(frames)
        consumed = [0]
        done = threading.Event()

        def consume():  # The application reader of the SDK.
            from pi.errors import SampleTimeout
            while not done.is_set() or buffer.counts()[0]:
                try:
                    if buffer.get(.05) is None:
                        return
                    consumed[0] += 1
                except SampleTimeout:
                    pass
        reader = threading.Thread(target=consume, daemon=True)
        reader.start()
        host, classify, exchange = [], [], []
        try:
            for _ in range(warmup):
                accept(worker, state, buffer, worker.exchange(device))
            gc.collect()
            if track_alloc:
                tracemalloc.start()
                before = tracemalloc.take_snapshot()
            cpu0, wall0 = time.process_time_ns(), time.perf_counter_ns()
            accepted = late = 0
            period = 1e9 / rate if rate else 0
            due = time.perf_counter_ns()
            for _ in range(events):
                if period:
                    due += period
                    wait = due - time.perf_counter_ns()
                    if wait > 0:
                        time.sleep(wait / 1e9)
                    # Late: started more than 1 ms after its scheduled time (as tools/workload_study.py).
                    late += time.perf_counter_ns() - due > 1_000_000
                row = worker.exchange(device)
                if row is None:
                    continue
                accept(worker, state, buffer, row)
                t3 = time.perf_counter_ns()
                accepted += 1
                host.append(t3 - row['received_ns'])
                classify.append(row['classified_ns'] - row['received_ns'])
                exchange.append(t3 - row['request_started_ns'])
            wall = time.perf_counter_ns() - wall0
            cpu = time.process_time_ns() - cpu0
            allocations = None
            if track_alloc:
                after = tracemalloc.take_snapshot()
                stats = after.compare_to(before, 'filename')
                allocations = dict(net_blocks=sum(s.count_diff for s in stats),
                                   net_bytes=sum(s.size_diff for s in stats))
                tracemalloc.stop()
        finally:
            done.set()
            capture_result = None
            if handle is not None:
                status = handle.stop(timeout=60)
                capture_result = {k: getattr(status, k) for k in (
                    'state', 'offered', 'admitted', 'rejected', 'written', 'failed', 'discarded',
                    'high_water_records', 'complete', 'primary_error')}
                capture_result['wake'] = handle.wake_counters()
            while buffer.counts()[0] and reader.is_alive():
                time.sleep(.01)
            buffer.close()
            reader.join(5)
            worker.close_outputs()
            stop.set()
        errors = {k: v for k, v in state.errors.items() if v}
        queue_dropped = buffer.counts()[1]
        return dict(
            engine=engine, capture=capture, events=events, accepted=accepted, seed=seed,
            malformed_every=malformed_every,
            host_ns=quantiles(host), classify_ns=quantiles(classify), exchange_ns=quantiles(exchange),
            throughput_eps=accepted * 1e9 / wall, cpu_ns_per_event=cpu / max(1, accepted),
            rate_eps=rate, late=late if rate else None,
            errors=errors, allocations=allocations, consumed=consumed[0], queue_dropped=queue_dropped,
            sequence_gaps=state.sequence_gaps, capture_status=capture_result,
            peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)


def environment():
    def git(*args):
        try:
            return subprocess.run(['git', '-C', str(ROOT), *args], capture_output=True, text=True,
                                  timeout=5, check=True).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return None
    return dict(commit=git('rev-parse', 'HEAD'), tree=git('rev-parse', 'HEAD^{tree}'),
                dirty=bool(git('status', '--porcelain', '--untracked-files=no')),
                python=sys.version, platform=platform.platform(), machine=platform.machine(),
                cpu_count=os.cpu_count(), kernel=platform.release(),
                classification='provisional-local' if 'microsoft' in platform.release().lower()
                else 'unclassified')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--engines', default='python')
    parser.add_argument('--captures', default='off', help='comma list of off,python,native')
    parser.add_argument('--events', type=int, default=50000)
    parser.add_argument('--warmup', type=int, default=3000)
    parser.add_argument('--blocks', type=int, default=6)
    parser.add_argument('--seed', type=int, default=1)
    parser.add_argument('--malformed-every', type=int, default=0)
    parser.add_argument('--allocations', action='store_true')
    parser.add_argument('--wake', type=parse_wake, default=None, metavar='POLICY[:RECORDS[:BUDGET_US]]',
                        help='capture writer wake policy (default: the engine default)')
    parser.add_argument('--stage-timing', choices=('on', 'off'), default='on',
                        help='capture stage timing (V8.5 M11); off measures its overhead')
    parser.add_argument('--rate', type=float, default=0,
                        help='paced offered rate in events/s (default 0: closed loop, unpaced)')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args(argv)
    WAKE.clear()
    WAKE.update(args.wake or {})
    WAKE['stage_timing'] = args.stage_timing == 'on'
    engines = args.engines.split(',')
    captures = [None if c == 'off' else c for c in args.captures.split(',')]
    variants = [(e, c) for e in engines for c in captures]
    results = []
    for block in range(args.blocks):
        # Balanced order: rotate the variant sequence every block (Latin-square style).
        order = variants[block % len(variants):] + variants[:block % len(variants)]
        if block % 2:
            order.reverse()
        for engine, capture in order:
            result = run_block(engine, args.events, args.warmup, args.seed + block, capture,
                               args.malformed_every, args.allocations, args.rate)
            result['block'] = block
            results.append(result)
            print(json.dumps({k: result[k] for k in ('block', 'engine', 'capture', 'throughput_eps',
                                                      'cpu_ns_per_event')} |
                             {'host_p50': result['host_ns']['p50'], 'host_p99': result['host_ns']['p99'],
                              'late': result['late']}),
                  flush=True)
    report = dict(kind='HOSTPATH_BENCHMARK', environment=environment(), arguments=vars(args) | {'out': str(args.out)},
                  results=results)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=1, default=str))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
