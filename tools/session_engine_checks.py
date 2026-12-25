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
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CLASSES = ('SampleContract', 'SampleBuffer', 'LifecycleContract', 'CaptureContract', 'NativeEngine', 'SerialEngine')
BINDING, SESSION, CLIENT = '_runtime_native.py', 'native_session.py', 'session.py'
# The end of Runtime.read's protected region, in which samples become objects.
CONVERSION = '''            if got:
                return self._samples(buffer, got)
        except BaseException:
            # Ctrl-C: samples already taken go to the next reader. A second Ctrl-C right here, or
            # a lasting lack of memory, still loses them.
            got += count.value
            if got:
                with self._stored_lock:
                    self._stored += self._samples(buffer, got)
            raise
'''

# name: (the test that must fail, file in pi/, original text, planted defect)
DEFECTS = {
    'silent_fallback_to_python': ('NativeEngine.test_a_missing_library_is_an_error_and_never_a_fallback',
        CLIENT,
                                  '            self._native = native_session.NativeSession(self.config, sample_capacity, transport_factory)\n',
                                  '            try:\n'
                                  '                self._native = native_session.NativeSession(self.config, sample_capacity, transport_factory)\n'
                                  '            except ConfigurationError:\n                pass\n'),
    'version_not_checked': ('NativeEngine.test_library_checks',
        BINDING, ' or self.version != __version__:', ':'),
    'compat_accepted': ('NativeEngine.test_unsupported_requests_are_refused_before_anything_opens',
        SESSION, "if config.profile == 'compat':", 'if False:'),
    'warmup_ignored': ('NativeEngine.test_unsupported_requests_are_refused_before_anything_opens',
        SESSION, 'if config.warmup_rate != config.rate:', 'if False:'),
    'fork_not_refused': ('NativeEngine.test_a_forked_child_cannot_use_the_session',
        BINDING, '        if os.getpid() != self._process:\n            raise',
                         '        if False:\n            raise'),
    'interrupted_samples_lost': ('NativeEngine.test_samples_taken_before_an_interrupt_go_to_the_next_reader',
        BINDING,
                                 '                    self._stored += self._samples(buffer, got)\n', '                    pass\n'),
    'abandoned_session_leaks': ('NativeEngine.test_an_abandoned_client_ends_its_session',
        BINDING, '        library.request_stop(handle, 0)\n        if library.wait(',
                                '        return\n        if library.wait('),
    'queue_age_as_timestamp': ('NativeEngine.test_queue_age_is_an_age',
        SESSION, 'oldest_age_ns=o.oldest_queued_ns if',
                               'oldest_age_ns=time.monotonic_ns() - o.oldest_queued_ns if'),
    'unknown_reported_as_zero': ('NativeEngine.test_unknown_values_are_named_and_not_zero',
        SESSION, 'dropped=status.dropped, discarded=status.discarded, refused=None',
                                 'dropped=status.dropped, discarded=status.discarded, refused=0'),
    'dropped_and_discarded_swapped': ('SampleContract.test_overflow_drops_the_newest_and_is_counted',
        SESSION, 'status.samples, status.queued, status.dropped, m.requests',
                                      'status.samples, status.queued, status.discarded, m.requests'),
    'closed_queue_not_discarded': ('NativeEngine.test_samples_left_by_a_session_that_ended_itself_are_discarded_by_close',
        SESSION, '            status.discarded += status.queued\n', ''),
    'partial_read_lost': ('SampleContract.test_bulk_read_limits',
        BINDING, '                    got += taken\n', '                    got = taken\n'),
    'minimum_ignored': ('NativeEngine.test_a_read_waits_for_its_minimum_although_a_sample_is_queued',
        BINDING, 'if got < least and error in (0, ETIMEDOUT) and timeout > 0:',
                        'if got < 1 and error in (0, ETIMEDOUT) and timeout > 0:'),
    'close_keeps_session_running': ('LifecycleContract.test_close_ends_a_waiting_read',
        SESSION, '            runtime.stop(True)\n', ''),
    'events_repeated': ('LifecycleContract.test_events_describe_the_session',
        SESSION, '                self._seen = event.sequence\n', ''),
    'second_capture_loses_first': ('CaptureContract.test_captures_start_and_stop_during_acquisition',
        SESSION, '                previous._keep()\n', ''),
    'capture_failure_ends_session': ('CaptureContract.test_a_failed_capture_does_not_end_the_session',
        SESSION, '        if status.reason < native.OPEN_FAILED:\n            return None\n',
                                     '        if status.reason < native.OPEN_FAILED and not status.capture_primary_error:\n            return None\n'),
    'failure_known_only_at_the_end': ('NativeEngine.test_the_cause_is_known_when_the_reads_end',
        SESSION, 'if status.reason < native.OPEN_FAILED:', 'if status.outcome != native.FAILED:'),
    'interrupted_conversion_lost': ('NativeEngine.test_samples_interrupted_while_they_become_objects_go_to_the_next_reader',
        BINDING, CONVERSION, CONVERSION.partition('        except')[1] +
                                    CONVERSION.partition('        except')[2] +
                                    '        if got:\n            return self._samples(buffer, got)\n'),
    'interrupted_capture_keeps_running': ('NativeEngine.test_ctrl_c_while_a_capture_starts_leaves_none_running',
        SESSION, '                if runtime.status().capture_id != newest:\n',
                                          '                if False:\n'),
    'stop_reported_before_its_past': ('LifecycleContract.test_events_before_the_stop_come_before_it',
        SESSION, '                self._pull()  # What happened before the stop comes before it.\n', ''),
    'queue_above_high_water': ('NativeEngine.test_the_queue_is_never_above_its_high_water',
        SESSION, '            status, m, _ = self._counts(runtime, phase)\n            o = runtime.observe()\n',
                               '            o = runtime.observe()\n            status, m, _ = self._counts(runtime, phase)\n'),
    'event_lost_to_another_consumer': ('NativeEngine.test_two_event_consumers_never_time_out_early',
        SESSION, '                    if late:\n                        raise\n', '                    raise\n'),
    'too_low_rate_accepted': ('NativeEngine.test_unsupported_requests_are_refused_before_anything_opens',
        SESSION, 'if config.rate and config.rate * _LONGEST_INTERVAL < 1:', 'if False:'),
    'wake_up_goes_to_the_wrong_reader': ('SampleBuffer.test_a_row_reaches_the_reader_it_is_enough_for',
        CLIENT, 'self._condition.notify_all()  # One reader', 'self._condition.notify()  # One reader'),
    'reader_raises_at_exit': ('NativeEngine.test_a_daemon_reader_is_silent_while_the_process_ends',
        BINDING, 'while _exiting and threading', 'while False and threading'),
}


def run(directory, names, timeout=150):
    environment = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': ''}
    command = [sys.executable, '-m', 'unittest', '-f', *(f'tests.test_session_engines.{group}Tests{dot}{test}' for group, dot, test in
                                                               (name.partition('.') for name in names))]
    try:
        done = subprocess.run(command, cwd=directory, capture_output=True, text=True, timeout=timeout, env=environment)
    except subprocess.TimeoutExpired as late:
        return -1, f'timed out after {late.timeout} s'
    if 'skipped' in done.stderr:
        return 0, done.stderr + '\nskipped tests prove nothing\n'
    return done.returncode, done.stderr


def check(name, out):
    with tempfile.TemporaryDirectory(prefix='pulsebridge-engine-') as scratch:
        for part in ('pi', 'tests', 'native'):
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
        # Only an assertion or error in that very test counts, not an import error, a crash or a late end.
        found = code == 1 and re.search(rf"^(?:FAIL|ERROR): {test.partition('.')[2]} ", log, re.M) is not None
        return dict(name=name, result='detected' if found else 'survived' if code == 0 else 'unclear', ok=found)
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
