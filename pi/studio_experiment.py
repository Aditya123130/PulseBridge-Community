"""Small paired comparisons on the simulator, for exploration only (V8.5 A7).

Each pair runs both arms once, in random order, each with a fresh client. The result is the
raw numbers of every run and the ratio inside each pair. It is not a benchmark: a few short
runs in a process that also serves a page cannot accept or reject a performance limit, and
nothing here says that they do.
"""
import math
from pathlib import Path
import random
import statistics
import tempfile
import threading
import time

from .capture_models import CaptureConfig
from .config import ClientConfig
from .errors import PulseBridgeError, SampleTimeout
from .native_session import session_engines
from .studio_models import StudioError

WARMUP = .2
PRESETS = ('engines', 'recording', 'policies')
_NOTE = ('Exploratory. Short runs on the simulator in a process that also serves this page. '
         'CPU is that of the whole process. No limit is judged.')
MEASURES = ('records_per_second', 'cpu_us_per_record', 'latency_p50_us', 'latency_p99_us')


def _number(values, name, default, lower, upper, whole=False):
    value = values.get(name, default)
    if type(value) not in ((int,) if whole else (int, float)) or not math.isfinite(value) \
            or not lower <= value <= upper:
        raise StudioError('invalid_' + name, 422)
    return value


def _percentile(ordered, fraction, needed):
    """Exact rank of an ordered list, or None if it is too short to contain that percentile."""
    return round(ordered[math.ceil(fraction * len(ordered)) - 1], 2) if len(ordered) >= needed else None


class Experiment:
    """One bounded run; call it on the control thread. Results stay until the next one."""

    def __init__(self, values, client_factory):
        if type(values) is not dict or set(values) - {'preset', 'engine', 'pairs', 'seconds', 'rate'}:
            raise StudioError('unknown_arguments')
        preset, engine = values.get('preset', 'recording'), values.get('engine', 'python')
        if preset not in PRESETS or engine not in ('python', 'native'):
            raise StudioError('invalid_preset', 422)
        self.pairs = _number(values, 'pairs', 5, 3, 20, whole=True)
        self.seconds = _number(values, 'seconds', 1, .5, 3)
        self.rate = _number(values, 'rate', 500, 0, 2000)
        if (preset == 'engines' or engine == 'native') and session_engines()['native_unavailable'] is not None:
            raise StudioError('native_engine_unavailable', 409)
        self.preset = preset
        self.arms = {'engines': (dict(engine='python', policy=None), dict(engine='native', policy=None)),
                     'recording': (dict(engine=engine, policy=None), dict(engine=engine, policy='batch')),
                     'policies': (dict(engine=engine, policy='batch'), dict(engine=engine, policy='immediate'))}[preset]
        self.seed = random.SystemRandom().getrandbits(32)
        self._factory = client_factory
        self._cancel = threading.Event()
        self._lock = threading.Lock()
        self._runs: list = []
        self._state = 'waiting'

    def cancel(self):
        self._cancel.set()

    def __call__(self):
        with self._lock:
            self._state = 'running'
        order = random.Random(self.seed)  # nosec B311 - the order of the arms, not a secret
        state = 'failed'
        try:
            for pair in range(1, self.pairs + 1):
                for arm in order.sample((0, 1), 2):
                    if self._cancel.is_set():
                        state = 'cancelled'
                        raise StudioError('cancelled')
                    run = self._run(pair, arm)
                    with self._lock:
                        self._runs.append(run)
                    if run['error'] is not None and run['error'] != 'cancelled':
                        raise StudioError('experiment_run_failed')
            state = 'complete'
        finally:
            with self._lock:
                self._state = state

    def _run(self, pair, number):
        arm = self.arms[number]
        run: dict = dict(pair=pair, arm=number, position=len(self._runs) % 2 + 1, error=None, records=None, seconds=None,
                   not_read=None, latency_count=0, recording=None, **dict.fromkeys(MEASURES))
        config = ClientConfig(backend='simulator', profile='fast', rate=self.rate, warmup_rate=self.rate, boot_wait=0)
        client = self._factory(config, engine=arm['engine'])
        handle = None
        with tempfile.TemporaryDirectory(prefix='pulsebridge-studio-experiment-') as folder:
            try:
                client.open(timeout=5)
                if arm['policy'] is not None:
                    handle = client.start_capture(Path(folder) / 'run.jsonl',
                                                  config=CaptureConfig(wake_policy=arm['policy']), engine=arm['engine'])
                self._read(client, time.monotonic() + WARMUP)
                before = client._runtime_snapshot()['epochs']['current']
                started, cpu = time.monotonic_ns(), time.process_time_ns()
                latencies = self._read(client, time.monotonic() + self.seconds)
                cpu, elapsed = time.process_time_ns() - cpu, time.monotonic_ns() - started
                raw = client._runtime_snapshot()
                count = lambda epoch: epoch.get('counters', epoch)['samples']
                records = count(raw['epochs']['current']) - count(before)
                if handle is not None:
                    status = handle.stop(timeout=5)
                    run['recording'] = dict(engine=handle.engine, policy=handle.config.wake_policy,
                                            offered=status.offered, written=status.written, rejected=status.rejected,
                                            failed=status.failed, complete=status.complete)
                latencies.sort()
                run.update(records=records, seconds=round(elapsed / 1e9, 4), not_read=raw['queue']['dropped'],
                           latency_count=len(latencies), latency_p50_us=_percentile(latencies, .5, 1),
                           latency_p99_us=_percentile(latencies, .99, 100))
                if records > 0:
                    run.update(records_per_second=round(records * 1e9 / elapsed, 2),
                               cpu_us_per_record=round(cpu / 1000 / records, 3))
                if self._cancel.is_set():
                    run['error'] = 'cancelled'
            except (PulseBridgeError, OSError, ValueError):
                run['error'] = 'run_failed'
            finally:
                try:
                    client.close(timeout=5)
                except PulseBridgeError:
                    run['error'] = 'cleanup_incomplete'
        return run

    def _read(self, client, deadline):
        latencies = []
        while (left := deadline - time.monotonic()) > 0 and not self._cancel.is_set():
            try:
                latencies += [row.latency_us for row in client.read_samples(256, timeout=min(left, .05))]
            except SampleTimeout:
                pass
        return latencies

    def abandon(self):
        """The command ended with an error, perhaps before the first run."""
        with self._lock:
            if self._state in ('waiting', 'running'):
                self._state = 'cancelled' if self._cancel.is_set() else 'failed'

    def progress(self):
        with self._lock:
            return dict(preset=self.preset, state=self._state, runs_done=len(self._runs), runs_planned=2 * self.pairs)

    def result(self):
        with self._lock:
            runs, state = [dict(run) for run in self._runs], self._state
        good = {(run['pair'], run['arm']): run for run in runs if run['error'] is None}
        summary = {}
        for name in MEASURES:
            ratios = [round(good[pair, 1][name] / good[pair, 0][name], 4) for pair in range(1, self.pairs + 1)
                      if all((pair, arm) in good and good[pair, arm][name] for arm in (0, 1))]
            summary[name] = dict(pairs=len(ratios), ratios=ratios,
                                 median_ratio=round(statistics.median(ratios), 4) if ratios else None,
                                 lowest=min(ratios, default=None), highest=max(ratios, default=None))
        return dict(schema_version=1, kind='exploratory', note=_NOTE, preset=self.preset, arms=list(self.arms),
                    pairs=self.pairs, seconds=self.seconds, rate=self.rate, seed=self.seed, state=state, runs=runs,
                    summary=summary)
