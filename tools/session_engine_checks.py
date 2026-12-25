#!/usr/bin/env python3
"""Planted defects for the Python side of Client(engine="native").

    python tools/session_engine_checks.py --out DIR [--select TEXT]

Each planted defect is one exact replacement in a temporary copy of pi/ and tests/. The named
test class must fail for it, and every class must pass for the unchanged copy. A replacement
whose site is not unique fails the check. The native library must be in pi/.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CLASSES = ('SampleContract', 'LifecycleContract', 'CaptureContract', 'NativeEngine')
BINDING, SESSION, CLIENT = '_runtime_native.py', 'native_session.py', 'session.py'

# name: (test class that must fail, file in pi/, original text, planted defect)
DEFECTS = {
    'silent_fallback_to_python': ('NativeEngine', CLIENT,
                                  '            self._native = native_session.NativeSession(self.config, sample_capacity, transport_factory)\n',
                                  '            try:\n'
                                  '                self._native = native_session.NativeSession(self.config, sample_capacity, transport_factory)\n'
                                  '            except ConfigurationError:\n                pass\n'),
    'version_not_checked': ('NativeEngine', BINDING, ' or self.version != __version__:', ':'),
    'compat_accepted': ('NativeEngine', SESSION, "if config.profile == 'compat':", 'if False:'),
    'warmup_ignored': ('NativeEngine', SESSION, 'if config.warmup_rate != config.rate:', 'if False:'),
    'fork_not_refused': ('NativeEngine', BINDING, '        if os.getpid() != self._process:\n            raise',
                         '        if False:\n            raise'),
    'interrupted_samples_lost': ('NativeEngine', BINDING,
                                 '                    self._stored += self._samples(buffer, got)\n', '                    pass\n'),
    'abandoned_session_leaks': ('NativeEngine', BINDING, '        library.request_stop(handle, 0)\n        if library.wait(',
                                '        return\n        if library.wait('),
    'queue_age_as_timestamp': ('NativeEngine', SESSION, 'oldest_age_ns=o.oldest_queued_ns if',
                               'oldest_age_ns=time.monotonic_ns() - o.oldest_queued_ns if'),
    'unknown_reported_as_zero': ('NativeEngine', SESSION, 'dropped=status.dropped, discarded=status.discarded, refused=None',
                                 'dropped=status.dropped, discarded=status.discarded, refused=0'),
    'dropped_and_discarded_swapped': ('SampleContract', SESSION, 'status.samples, status.queued, status.dropped, m.requests',
                                      'status.samples, status.queued, status.discarded, m.requests'),
    'closed_queue_not_discarded': ('NativeEngine', SESSION, '            status.discarded += status.queued\n', ''),
    'partial_read_lost': ('SampleContract', BINDING, '                    got += taken\n', '                    got = taken\n'),
    'minimum_ignored': ('NativeEngine', BINDING, 'if got < least and error in (0, ETIMEDOUT) and timeout > 0:',
                        'if got < 1 and error in (0, ETIMEDOUT) and timeout > 0:'),
    'close_keeps_session_running': ('LifecycleContract', SESSION, '            runtime.stop(True)\n', ''),
    'events_repeated': ('LifecycleContract', SESSION, '                self._seen = event.sequence\n', ''),
    'second_capture_loses_first': ('CaptureContract', SESSION, '                previous._keep()\n', ''),
    'capture_failure_ends_session': ('CaptureContract', SESSION, '        if status.reason < native.OPEN_FAILED:\n            return None\n',
                                     '        if status.reason < native.OPEN_FAILED and not status.capture_primary_error:\n            return None\n'),
    'failure_known_only_at_the_end': ('NativeEngine', SESSION, 'if status.reason < native.OPEN_FAILED:', 'if status.outcome != native.FAILED:'),
    'reader_raises_at_exit': ('NativeEngine', BINDING, 'while _exiting and threading', 'while False and threading'),
}


def run(directory, names, timeout=150):
    environment = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': ''}
    command = [sys.executable, '-m', 'unittest', '-f', *(f'tests.test_session_engines.{name}Tests' for name in names)]
    try:
        done = subprocess.run(command, cwd=directory, capture_output=True, text=True, timeout=timeout, env=environment)
    except subprocess.TimeoutExpired as late:
        return -1, f'timed out after {late.timeout} s'
    if 'skipped' in done.stderr:
        return 0, done.stderr + '\nskipped tests prove nothing\n'
    return done.returncode, done.stderr


def check(name, out):
    with tempfile.TemporaryDirectory(prefix='pulsebridge-engine-') as scratch:
        for part in ('pi', 'tests'):
            shutil.copytree(ROOT / part, Path(scratch) / part, ignore=shutil.ignore_patterns('__pycache__'))
        names = CLASSES
        if name in DEFECTS:
            test, file, old, new = DEFECTS[name]
            path = Path(scratch) / 'pi' / file
            text = path.read_text(encoding='utf-8')
            if text.count(old) != 1:
                return dict(name=name, result='site_not_unique', ok=False)
            path.write_text(text.replace(old, new), encoding='utf-8')
            names = (test,)
        elif name != 'unchanged':
            names = (name.removeprefix('unchanged_'),)
        code, log = run(scratch, names)
    (out / f'{name}.log').write_text(log, encoding='utf-8')
    if name in DEFECTS:
        return dict(name=name, result='detected' if code else 'survived', ok=bool(code))
    return dict(name=name, result='failed' if code else 'passed', ok=code == 0 and 'skipped' not in log)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--select', default='')
    options = parser.parse_args()
    options.out.mkdir(parents=True, exist_ok=True)
    names = [f'unchanged_{name}' for name in CLASSES] + [name for name in DEFECTS if options.select in name]
    with ThreadPoolExecutor(min(6, max(2, (os.cpu_count() or 1) // 2))) as pool:
        results = list(pool.map(lambda name: check(name, options.out), names))
    for result in results:
        print(f"{result['name']}: {result['result']}")
    (options.out / 'engine-defects.json').write_text(json.dumps(results, indent=1) + '\n', encoding='utf-8')
    return 0 if all(result['ok'] for result in results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
