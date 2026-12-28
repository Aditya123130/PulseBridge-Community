#!/usr/bin/env python3
"""Planted defects for the Python side of Client(engine="native"), for Ctrl-C in both engines and for failures.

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
INTERRUPT = ('Guard', 'Monitor', 'StartThread', 'Thread', 'CompiledLoop', 'InterruptedCall')  # In test_interrupt.
FAILURES = dict.fromkeys(('Loading', 'Runtime', 'Session'), 'native_failures') | dict.fromkeys(
    ('Acquisition', 'Error', 'Experiment'), 'command_failures') | dict.fromkeys(('TransportFailure', 'RecoveryBoundary'),
                                                                                'failure_boundaries')
MODULES = dict.fromkeys(INTERRUPT, 'interrupt') | FAILURES
CLASSES = ('SampleContract', 'SampleBuffer', 'LifecycleContract', 'CaptureContract', 'NativeEngine', 'SerialEngine', *MODULES)
BINDING, SESSION, CLIENT = '_runtime_native.py', 'native_session.py', 'session.py'
LOCKS, STORE, WRITER = '_interrupt.py', 'observability.py', 'capture.py'
COMMAND, EXPERIMENT, WORKER, FORMAT = 'research_cli.py', 'experiment.py', 'transport.py', 'capture_format.py'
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
        BINDING, '            library.request_stop(handle, 0)\n            if library.wait(',
                                '            return\n            if library.wait('),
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
        SESSION, '            self._seen = event.sequence\n', ''),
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
        SESSION, '            if runtime is not None and runtime.status().capture_id != newest:\n',
                                          '            if False:\n'),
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
    'interrupted_acquire_keeps_the_lock': ('Guard.test_an_interrupt_right_after_the_acquire_frees_the_lock',
        LOCKS, '                self.release()\n', '                pass\n'),
    'interrupted_wait_hides_the_interrupt': ('Guard.test_an_interrupted_wait_leaves_the_lock_to_its_owner',
        LOCKS, '            except RuntimeError:\n                pass  # Interrupted while', '            except ZeroDivisionError:\n                pass  # Interrupted while'),
    'interrupted_wait_returns_without_the_lock': ('Monitor.test_an_interrupt_after_the_wait_released_the_lock_takes_it_again',
        LOCKS, 'False, (1, get_ident())', 'False, None'),
    'timed_out_waiter_stays': ('Monitor.test_a_timeout_takes_the_lock_again_and_leaves_no_waiter',
        LOCKS, '                if not woken:\n', '                if woken:\n'),
    'only_one_waiter_wakes': ('Monitor.test_every_waiting_thread_wakes',
        LOCKS, '                waiter.release()\n', '                waiter.release()\n                break\n'),
    'notification_cannot_be_repeated': ('Monitor.test_a_notification_that_was_interrupted_can_be_repeated',
        LOCKS, '                pass  # An interrupted call has already released it.', '                raise'),
    'interrupted_start_hides_its_thread': ('StartThread.test_an_interrupted_caller_can_see_that_the_thread_runs',
        LOCKS, "        done.wait(1)\n        raise\n    if", "        thread.join(0)\n        raise\n    if"),
    'failed_start_is_silent': ('StartThread.test_a_failed_start_reaches_the_caller',
        LOCKS, '        raise failure[0]', '        pass'),
    'interrupted_join_ends_the_wait': ('Thread.test_an_interrupted_join_does_not_report_a_running_thread_as_finished',
        LOCKS, '        if self._over.wait(timeout):\n            super().join(1)', '        if True:\n            super().join(timeout); self._over.set()'),
    'failed_thread_never_ends': ('Thread.test_it_ends_after_an_exception_and_leaves_no_reference',
        LOCKS, '            self.run()\n        finally:\n', '            self.run()\n        except ZeroDivisionError:\n'),
    'interrupted_open_stays_open': ('InterruptedCall.test_an_interrupted_open_closes_what_it_began',
        CLIENT, '            if begun:\n', '            if begun and isinstance(error, Exception):\n'),
    'interrupted_native_open_stays_open': ('InterruptedCall.test_an_interrupted_open_closes_what_it_began',
        SESSION, '            self._fail(generation, error)\n            self._abandon(generation)\n', '            self._fail(generation, error)\n'),
    'interrupted_start_leaves_a_writer': ('InterruptedCall.test_an_interrupt_after_the_capture_was_opened_ends_it',
        CLIENT, '                created[-1]._request_stop(True)\n', '                pass\n'),
    'start_never_ends_for_close': ('InterruptedCall.test_an_interrupt_as_the_start_ends_does_not_block_close',
        CLIENT, '                startup_done._flag = True  # Not a call, so Ctrl-C cannot come first: close waits for it.\n', ''),
    'interrupted_start_leaves_a_file': ('InterruptedCall.test_an_interrupt_before_the_writer_started_leaves_no_file',
        WRITER, '            _remove_unused_output(self.path, self._file)\n', ''),
    'abandoned_writer_blocks_the_next': ('InterruptedCall.test_the_next_capture_ends_one_whose_cleanup_was_interrupted_too',
        CLIENT, 'abandoned.stop(timeout=1, cancel=True).writer_alive', 'abandoned.status().writer_alive'),
    'abandoned_native_capture_blocks_the_next': ('InterruptedCall.test_the_next_capture_ends_one_whose_cleanup_was_interrupted_too',
        SESSION, 'if newest != self._claimed or', 'if'),
    'lost_writer_blocks_the_next': ('InterruptedCall.test_the_next_capture_ends_one_that_was_lost_on_its_way_to_the_caller',
        CLIENT, '                self._abandoned = created[-1]\n', ''),
    'lost_native_capture_blocks_the_next': ('InterruptedCall.test_the_next_capture_ends_one_that_was_lost_on_its_way_to_the_caller',
        SESSION, '                self._abandoned = claimed\n', '                pass\n'),
    'a_capture_in_use_is_ended_by_the_next': ('InterruptedCall.test_the_next_capture_ends_one_that_was_lost_on_its_way_to_the_caller',
        SESSION, ' or newest and newest == self._abandoned:', ' or newest:'),
    'close_forgets_an_abandoned_writer': ('InterruptedCall.test_a_close_ends_a_capture_that_nobody_received',
        CLIENT, 'capture = self._created[-1] if self._created else self._capture\n                if capture', 'capture = self._capture\n                if capture'),
    'interrupted_event_leaves_a_gap': ('InterruptedCall.test_an_interrupted_event_leaves_no_gap',
        STORE, '            sequence = self._event_seq + 1\n', '            sequence = self._event_seq = self._event_seq + 1\n'),
    'loop_that_can_leave_a_lock_taken': ('CompiledLoop.test_no_loop_of_the_session_modules_can_leave_a_lock_taken',
        CLIENT, '            rows = [self._rows.popleft() for _ in range(min(most, len(self._rows)))]\n',
        '            rows = []\n            for _ in range(len(self._rows)):\n                if len(rows) < most:\n                    rows.append(self._rows.popleft())\n'),
    'damaged_library_is_not_unloadable': ('Loading.test_a_library_for_another_processor_is_named_unloadable',
        BINDING, "            raise EngineUnavailable('load_failed') from None",
        '            raise'),
    'other_library_is_not_incompatible': ('Loading.test_another_shared_library_is_incompatible',
        BINDING, '        except AttributeError:  # Some',
        '        except ZeroDivisionError:  # Some'),
    'layout_not_checked': ('Loading.test_a_different_configuration_layout_is_incompatible',
        BINDING, '        if self.config_init(ctypes.byref(_Config()), ctypes.sizeof(_Config)):',
        '        if False:'),
    'platform_not_checked': ('Loading.test_a_platform_without_the_runtime_keeps_the_python_engine',
        BINDING, "    if not sys.platform.startswith('linux'):",
        '    if False:'),
    'failed_create_is_silent': ('Runtime.test_invalid_configurations_start_nothing',
        BINDING, '        if error:\n            raise OSError(error, os.strerror(error))\n        _runtimes',
        '        _runtimes'),
    'refused_snapshot_is_silent': ('Runtime.test_refused_calls_are_errors_and_leave_the_session_running',
        BINDING, "            raise RuntimeError(f'the native runtime refused a snapshot: {os.strerror(error)}')",
        '            pass'),
    'refused_read_looks_empty': ('Runtime.test_refused_calls_are_errors_and_leave_the_session_running',
        BINDING, "        raise RuntimeError(f'the native runtime refused a read: {os.strerror(error)}')",
        '        return []'),
    'child_frees_the_session_of_its_parent': ('Runtime.test_no_call_reaches_the_runtime_of_another_process',
        BINDING, 'handle.value is None or os.getpid() != self._process:',
        'handle.value is None:'),
    'end_of_process_leaves_sessions': ('Runtime.test_the_end_of_the_process_completes_a_capture',
        BINDING, '    for runtime in mine:\n        runtime._library.request_stop(runtime._handle, 0)',
        '    mine = []\n    for runtime in mine:\n        runtime._library.request_stop(runtime._handle, 0)'),
    'end_of_process_never_cancels': ('Runtime.test_the_end_of_the_process_cancels_what_does_not_end',
        BINDING, '            runtime._library.request_stop(runtime._handle, 1)\n            runtime',
        '            runtime'),
    'forgotten_session_never_cancelled': ('Runtime.test_a_forgotten_session_is_cancelled_when_it_does_not_end_and_always_given_back',
        BINDING, '                library.request_stop(handle, 1)\n',
        ''),
    'forgotten_session_never_freed': ('Runtime.test_a_forgotten_session_is_cancelled_when_it_does_not_end_and_always_given_back',
        BINDING, '            library.destroy(handle)  # Refuses',
        '            pass  # Refuses'),
    'second_open_replaces_the_session': ('Session.test_a_second_open_is_refused_and_the_session_goes_on',
        SESSION, "                if self._phase != 'closed':\n                    raise InvalidStateError('Previous",
        "                if False:\n                    raise InvalidStateError('Previous"),
    'stuck_session_counts_as_closed': ('Session.test_a_session_that_does_not_end_blocks_a_restart_until_it_has',
        SESSION, '            if not runtime.wait(deadline):\n',
        '            runtime.wait(deadline)\n            if False:\n'),
    'late_close_ends_the_next_session': ('Session.test_a_close_meant_for_an_earlier_session_changes_nothing',
        SESSION, "            elif generation != self._generation:\n                return\n            if self._phase == 'closed':\n                self._observations",
        "            if self._phase == 'closed':\n                self._observations"),
    'refused_capture_is_silent': ('Session.test_a_refused_capture_leaves_no_file_and_no_writer',
        SESSION, '            raise OSError(error, os.strerror(error), str(self.path))',
        '            return'),
    'slow_drain_not_reported': ('Session.test_a_capture_that_drains_too_slowly_is_reported_and_still_finishes',
        SESSION, '                if record and self._late is None:',
        '                if False:'),
    'progress_version_not_checked': ('Session.test_progress_of_another_version_is_refused',
        SESSION, '        if progress.version != PROGRESS_VERSION:',
        '        if False:'),
    'event_wait_not_checked': ('Session.test_event_waits_are_bounded_and_see_later_events',
        SESSION, 'not 0 <= timeout <= threading.TIMEOUT_MAX',
        'timeout != timeout'),
    'filter_hides_nothing': ('Acquisition.test_events_carry_their_session_and_a_filter_never_relabels',
        COMMAND, '                if args.session_id is None or item.session_id == args.session_id:',
        '                if True:'),
    'empty_filter_accepted': ('Acquisition.test_a_filter_that_is_empty_or_too_long_is_refused',
        COMMAND, "'invalid_session_filter'",
        "'invalid_filter'"),
    'interrupt_reported_as_success': ('Acquisition.test_an_interrupt_that_is_raised_stops_and_keeps_the_partial_capture',
        COMMAND, '    except KeyboardInterrupt:\n        cancelled.set()\n        interrupted = True\n    except BaseException as exc:',
        '    except KeyboardInterrupt:\n        pass\n    except BaseException as exc:'),
    'failure_reported_as_success': ('Acquisition.test_the_first_failure_is_reported_after_the_writer_ended',
        COMMAND, '    if failure is not None:\n        raise failure\n',
        ''),
    'writer_abandoned_by_a_command': ('Acquisition.test_a_slow_writer_and_a_second_interrupt_keep_ownership_until_it_ends',
        COMMAND, '                    if not status.writer_alive:\n                        break\n',
        '                    break\n'),
    'session_abandoned_by_a_command': ('Acquisition.test_a_session_that_closes_late_is_closed_again',
        COMMAND, '                cancelled.set()\n                interrupted = True\n        interrupted =',
        '                cancelled.set()\n                interrupted = True\n                break\n        interrupted ='),
    'cancelled_verification_is_a_format_error': ('Error.test_every_kind_of_error_has_its_own_code',
        COMMAND, "        elif isinstance(exc, CaptureCancelledError):\n            code, error = 130, 'interrupted'\n",
        ''),
    'owned_resources_abandoned': ('Error.test_resources_an_error_still_owns_are_closed_before_the_answer',
        COMMAND, '                        if exc.owner.close(timeout=.5):\n                            break\n',
        '                        exc.owner.close(timeout=.5)\n                        break\n'),
    'long_response_is_an_exception': ('Error.test_a_response_beyond_the_limit_is_replaced_and_never_cut',
        COMMAND, '    except ValueError:\n        code = 5\n',
        '    except ZeroDivisionError:\n        code = 5\n'),
    'incomplete_experiment_is_a_success': ('Error.test_an_experiment_that_did_not_finish_is_not_a_success',
        COMMAND, "'experiment_incomplete'",
        "'experiment'"),
    'cancel_ignored_by_an_experiment': ('Experiment.test_cancelled_before_and_during_the_run',
        EXPERIMENT, '            if cancel_event.is_set():\n                run.cancel()\n                break\n',
        ''),
    'experiment_without_a_deadline': ('Experiment.test_an_expired_deadline_and_a_failing_source',
        EXPERIMENT, "                raise ResearchError('experiment_timeout')",
        '                break'),
    'experiment_forgets_its_owner': ('Experiment.test_cleanup_that_does_not_end_hands_over_the_owner',
        EXPERIMENT, "ResearchError('cleanup_pending', owner=owner)",
        "ResearchError('cleanup_pending')"),
    'other_board_accepted': ('TransportFailure.test_an_acknowledgement_of_another_board_accepts_nothing',
        WORKER, "                if expected_profile and device['board_profile']!=expected_profile:",
        '                if False:'),
    'stop_counts_as_a_handshake_error': ('TransportFailure.test_a_stop_during_the_handshake_is_no_handshake_error',
        WORKER, "        if not self.stop.is_set():\n            self.state.error('handshake_errors'",
        "        if True:\n            self.state.error('handshake_errors'"),
    'unknown_profile_accepted': ('TransportFailure.test_an_acknowledgement_with_impossible_values_is_ignored',
        'protocol.py', '        if f[6] not in (\'1\', \'2\', \'3\', \'4\', \'5\'): raise ValueError("unknown board profile")\n',
        ''),
    'impossible_movement_accepted': ('TransportFailure.test_a_movement_out_of_range_never_becomes_a_sample',
        'protocol.py', "        if abs(ppm) > 1_000_000: raise ValueError('movement out of range')\n",
        ''),
    'history_error_hidden': ('TransportFailure.test_a_history_that_cannot_be_saved_is_reported_and_the_rest_ends',
        WORKER, '                self.cleanup_errors.append(exc)\n                self.state.log_warning = "History',
        '                self.state.log_warning = "History'),
    'output_failure_goes_unnoticed': ('TransportFailure.test_a_failure_of_the_output_thread_stops_the_worker',
        WORKER, '            if self.failure is None:\n                self.failure = error\n            self.stop.set()\n',
        '            self.failure = error\n            self.stop.set()\n'),
    'odd_port_accepted': ('TransportFailure.test_no_device_names_what_to_connect',
        WORKER, "        if real.startswith(('/dev/ttyUSB', '/dev/ttyACM')):",
        '        if True:'),
    'uuid_form_not_checked': ('RecoveryBoundary.test_values_outside_the_schema_are_refused_although_the_hashes_fit',
        FORMAT, '        if type(v) is not str or str(uuid.UUID(v)) != v:',
        '        if type(v) is not str or not uuid.UUID(v):'),
    'change_during_hashing_missed': ('RecoveryBoundary.test_a_source_that_changes_never_gives_a_silent_recovery',
        FORMAT, "            raise CaptureFormatError('source changed during hashing')",
        '            initial = _identity(os.fstat(f.fileno()))'),
    'change_during_copy_missed': ('RecoveryBoundary.test_a_source_that_changes_never_gives_a_silent_recovery',
        FORMAT, "            raise CaptureFormatError('source changed during recovery')",
        '            pass'),
    'short_copy_missed': ('RecoveryBoundary.test_a_source_that_shrinks_under_the_copy_is_incomplete',
        FORMAT, "                        raise CaptureIncompleteError('source changed during recovery')",
        '                        break'),
}


def run(directory, names, timeout=150):
    environment = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': ''}
    command = [sys.executable, '-m', 'unittest', '-f', *(f"tests.test_{MODULES.get(group, 'session_engines')}.{group}Tests{dot}{test}"
                                                             for group, dot, test in (name.partition('.') for name in names))]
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
