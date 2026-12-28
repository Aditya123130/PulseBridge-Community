#!/usr/bin/env python3
"""Sanitizer runs and planted defects for the V8.5 native runtime.

    python tools/runtime_checks.py --only sanitizers --out DIR [--rounds 60]
    python tools/runtime_checks.py --only defects --out DIR
    python tools/runtime_checks.py --only serial-defects --out DIR
    python tools/runtime_checks.py --only sdk-defects --out DIR
    python tools/runtime_checks.py --only coverage --out DIR

sanitizers: builds the runtime, its C++ check and the C consumer with ASan+UBSan
and with TSan. Each build must first report a planted fault of its kind (positive
control). Then the C++ check, the C consumer and the program must run clean; with
GCC's ASan+UBSan the Python tests also run against the library.

defects: each planted defect is one exact replacement in a temporary copy of
native/. The Python tests or the C++ check must fail for every one, and both must
pass for the unchanged copy. A defect whose site is not unique, or that does not
build, fails the check: it would otherwise prove nothing. serial-defects does the
same for the serial transport and the serial tests, with an unchanged device, and
sdk-defects for the C++ header, tested by tests/native/sdk_check.cpp.

coverage: the lines and branches of the runtime, the data plane and the C++ header that
the same tests and programs reach, file by file, measured with gcov. It has no threshold;
capture_engine_checks.py measures the capture engine with its own tests.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests import runtime_native_fixture as fixture  # noqa: E402

TESTS = [f'tests.test_runtime_native.{name}Tests' for name in ('ABI', 'Lifecycle', 'Conformance', 'Observation', 'Program')]
# Run side by side: they mostly wait, 2.2 s for every handshake.
SERIAL_TESTS = [f'tests.test_serial_native.{name}Tests' for name in ('Transport', 'Differential', 'SerialProgram', 'DeviceProgram')]
WORKERS = min(6, max(2, (os.cpu_count() or 1) // 2))  # Bounded memory, and timing tests are not starved.
TIMEOUT = 60  # A planted defect may hang; unchanged code needs about ten seconds.

# name: (file in native/runtime, original text, planted defect)
DEFECTS = {
    # A3 (A1-04): one allocation for every sample offered to the capture. allocation_check fails.
    'a3_capture_offer_allocates': ('capture_sink.cpp', '    pb_sample out{};\n    out.index = s.index;\n',
                                   '    static char* volatile kept;\n    kept = new char[64];\n    delete[] kept;\n'
                                   '    pb_sample out{};\n    out.index = s.index;\n'),
    'request_id_not_advanced': ('session.cpp', '    ++identity_.request_id;\n', ''),
    'fourth_silent_request_ends': ('session.cpp', 'kSilentRequests = 3', 'kSilentRequests = 4'),
    'silence_not_reset': ('session.cpp', '            silent = 0;\n', ''),
    'stats_valid_lost': ('session.cpp', '    if (r.analysis.stats_valid) s.flags |= PB_RT_STATS_VALID;\n', ''),
    'event_limit_off_by_one': ('session.cpp', 'request == config_.max_events', 'request == config_.max_events + 1'),
    'late_due_time': ('session.cpp', 'add_saturating(begin, workload_.offset_ns(request))',
                      'add_saturating(now_ns(), workload_.offset_ns(request))'),
    'admit_after_stop': ('runtime.cpp', ' || state_ != PB_RT_RUNNING) {', ') {'),
    'reason_replaced': ('runtime.cpp', 'if (reason_ == PB_RT_REASON_NONE) reason_ = cancel', 'reason_ = cancel'),
    'cancel_keeps_queue': ('runtime.cpp', '    if (cancel_requested_) queue_.discard();\n', ''),
    'cancel_after_stop_ignored': ('runtime.cpp', '        capture_->request_stop(true);\n        queue_.discard();\n', ''),
    'file_left_behind': ('runtime.cpp', '        if (created != nullptr) created->abandon();\n        return {};\n', '        return {};\n'),
    'stop_not_signalled': ('runtime.cpp', '    stop_.signal();\n', ''),
    'index_from_zero': ('runtime.cpp', 'sample.index = ++samples_;', 'sample.index = samples_++;'),
    'start_reports_wrong_code': ('runtime.cpp', 'outcome == PB_RT_CANCELLED ? ECANCELED : EIO', 'EIO'),
    'failure_reported_complete': ('runtime.cpp', '    if (is_failure(reason_)) {', '    if (is_failure(reason_) && !ran) {'),
    'second_start_accepted': ('runtime.cpp', '    if (!unstarted()) return EPERM;\n    starting_ = start', '    starting_ = start'),
    'capture_loss_hidden': ('runtime.cpp', 'cancel_requested_ ? PB_RT_CANCELLED : PB_RT_INCOMPLETE;',
                            'cancel_requested_ ? PB_RT_CANCELLED : PB_RT_COMPLETE;'),
    'destroy_while_active': ('c_api.cpp', '    if (!runtime->runtime.idle()) return EBUSY;\n', ''),
    'exception_crosses_abi': ('c_api.cpp', '    } catch (...) {\n        return ENOMEM;',
                              '    } catch (const std::bad_exception&) {\n        return ENOMEM;'),
    'status_size_unchecked': ('c_api.cpp', 'pb_rt_status_data* out, size_t size) noexcept {\n    if (runtime == nullptr || '
                              'out == nullptr || size != sizeof *out)',
                              'pb_rt_status_data* out, size_t) noexcept {\n    if (runtime == nullptr || out == nullptr)'),
    'abi_version_unchecked': ('config.cpp', '    if (c.abi_version != PB_RT_ABI_VERSION) return ENOTSUP;\n', ''),
    'burst_overlap_accepted': ('config.cpp', ' &&\n                   (w.burst_events - 1) * w.interval_ns <= w.period_ns', ''),
    'schedule_not_copied': ('config.cpp', 'config.workload.schedule_ns + config.workload.schedule_length);',
                            'config.workload.schedule_ns + 1);'),
    'queue_loses_a_slot': ('sample_queue.h', 'if (size_ == slots_.size())', 'if (size_ + 1 == slots_.size())'),
    'drop_not_counted': ('sample_queue.h', '            ++dropped_;\n', ''),
    'device_differs_from_python': ('synthetic_transport.cpp', 'n % 17 == 0', 'n % 16 == 0'),
    'capture_overwrites': ('capture_sink.cpp', 'O_CREAT | O_EXCL | O_NOFOLLOW', 'O_CREAT | O_NOFOLLOW'),
    'capture_latency_wrong': ('capture_sink.cpp', 's.classified_ns - s.request_started_ns', 's.received_ns - s.request_started_ns'),
    'descriptor_leak': ('support.h', '~Descriptor() { reset(); }', '~Descriptor() {}'),
    # A5: timing, epochs and queue pressure.
    'a5_t1_is_the_read': ('session.cpp', 'out.validated_ns = r.analysis_start_ns;', 'out.validated_ns = s.received_ns;'),
    'a5_negative_stage_recorded': ('observability.h', '    if (to < from) {\n', '    if (false) {\n'),
    'a5_negative_exchange_recorded': ('observability.h', 'if (to < from) ++anomalies;', 'if (false) ++anomalies;'),
    'a5_refused_sample_has_t3': ('runtime.cpp', '        if (capture_->offer(sample, transport_->source())) {',
                                 '        if (capture_->offer(sample, transport_->source()) || true) {'),
    'a5_wrong_stage': ('runtime.cpp', 'record_stage(o.process, e.validated_ns,', 'record_stage(o.process, e.sample.received_ns,'),
    'a5_epoch_zero': ('session.cpp', '    epoch_ = 1;\n', ''),
    'a5_frames_not_counted': ('session.cpp', '        out.frames += r.frames;\n', ''),
    'a5_high_water_lost': ('sample_queue.h', '        high_water_ = std::max(high_water_, size_);\n', ''),
    'a5_observe_size_unchecked': ('c_api.cpp', 'pb_rt_observation* out, size_t size) noexcept {\n    if (runtime == nullptr || '
                                  'out == nullptr || size != sizeof *out)',
                                  'pb_rt_observation* out, size_t) noexcept {\n    if (runtime == nullptr || out == nullptr)'),
    # A6: captures of a running session, and batch reads.
    'a6_live_file_left_behind': ('runtime.cpp', '    if (late) created->abandon();\n', '    static_cast<void>(late);\n'),
    'a6_live_replaces_writer': ('runtime.cpp', 'capture_starting_ || capture_->status().writer_alive != 0', 'capture_starting_'),
    'a6_two_live_starts': ('runtime.cpp', 'if (capture_starting_ || ', 'if ('),
    'a6_destroy_while_start_returns': ('runtime.cpp', ' && !start_returning_', ''),
    'a6_destroy_during_live_start': ('runtime.cpp', ' && !capture_starting_;', ';'),
    'a6_live_starts_after_stop': ('runtime.cpp', '        if (state_ == PB_RT_RUNNING) {\n            capture_.swap(created);',
                                  '        if (state_ >= PB_RT_RUNNING) {\n            capture_.swap(created);'),
    'a6_host_cancel_is_loss': ('runtime.cpp', 'if (capture_cancelled_ && capture', 'if (false && capture'),
    'a6_live_end_not_reset': ('runtime.cpp', 'capture_ended_ = capture_cancelled_ = false;', ''),
    'a6_live_stop_cancels': ('runtime.cpp', '    capture_->request_stop(cancel);\n', '    capture_->request_stop(true);\n'),
    'a6_capture_size_unchecked': ('c_api.cpp', 'size != sizeof *capture || ', 'size == 0 || '),
    'a6_batch_ignores_wanted': ('runtime.cpp', 'queue_.size() >= wanted || state_', 'queue_.size() >= 1 || state_'),
    'a6_wake_up_taken': ('runtime.cpp', 'if (reader->woken || queue_.size() < reader->wanted) continue;',
                         'if (reader->woken) continue;'),
    'a6_stop_does_not_wake_readers': ('runtime.cpp', '    if (cancel_requested_) queue_.discard();\n    changed_.notify_all();\n    wake_readers();\n',
                                      '    if (cancel_requested_) queue_.discard();\n    changed_.notify_all();\n'),
    'a6_wanted_above_capacity': ('runtime.cpp', '    if (wanted > queue_.capacity()) return EINVAL;', ''),
    'a6_queue_wrap_lost': ('sample_queue.h', '        std::copy_n(slots_.data(), count - first, out + first);\n', ''),
    'output_error_hidden': ('main.cpp', 'if (std::fflush(stdout) == 0 && ok) return', 'if (std::fflush(stdout) == 0 || ok || true) return'),
    # The commands of the program (V8.5 A6).
    'cli_doctor_hides_a_failure': ('main.cpp', 'passed ? kComplete : kFailed;', 'passed ? kComplete : kComplete;'),
    'cli_doctor_ignores_the_port': ('main.cpp', '    if (options.config.transport == PB_RT_TRANSPORT_SERIAL) {\n', '    if (false) {\n'),
    'cli_doctor_leaves_files': ('main.cpp', '    ::unlink(file.c_str());\n', ''),
    'cli_config_not_validated': ('main.cpp', '    const Options options = parse(argc, argv);\n',
                                 '    const Options options = parse(argc, argv);\n    if (options.command == Command::config) return show_config(options.config);\n'),
    'cli_capability_claimed': ('main.cpp', '(pb_rt_capabilities() & bit) != 0', 'bit != 0'),
    'cli_demo_unpaced': ('main.cpp', '{PB_RT_WORKLOAD_PERIODIC, 0, 100\'000\'000, 0, 0, nullptr, 0}', '{}'),
    'cli_path_unescaped': ('main.cpp', 'value != nullptr && pb::append_string(quoted, value) ? quoted : "null"',
                           'value != nullptr ? (quoted = std::string("\\"") + value + "\\"") : "null"'),
    'second_signal_ignored': ('main.cpp', 'pb_rt_request_stop(runtime, stops++ != 0);',
                              'if (stops++ == 0) pb_rt_request_stop(runtime, 0);'),
}

# Planted faults that prove a sanitizer build reports.
SERIAL_DEFECTS = {
    # A5: epochs.
    'a5_renewal_keeps_its_epoch': ('session.cpp', '    ++epoch_;\n', ''),
    'a5_epoch_inherits_counts': ('runtime.cpp', '        o.epoch_requests = o.epoch_samples = 0;\n', ''),
    # Bytes and frames.
    'partial_reads_forgotten': ('session.cpp', '        if (r.accepted != 0) break;\n',
                                '        if (r.accepted != 0) break;\n        pb_dp_reset_frames(plane_.get());\n'),
    'last_byte_dropped': ('serial_transport.cpp', 'count = static_cast<std::size_t>(received);',
                          'count = static_cast<std::size_t>(received > 1 ? received - 1 : received);'),
    'last_byte_doubled': ('serial_transport.cpp', 'count = static_cast<std::size_t>(received);',
                          'count = static_cast<std::size_t>(received);\n'
                          '            if (count < buffer.size()) { buffer[count] = buffer[count - 1]; ++count; }'),
    'one_read_is_one_frame': ('session.cpp', '        if (count == 0) return EIO;\n',
                              '        if (count == 0) return EIO;\n        if (count != wire::kResponse) continue;\n'),
    'crc_not_checked': ('../dataplane.cpp', 'if (crc16(frame, kResponse - 2) != stored) {',
                        'if (false && crc16(frame, kResponse - 2) != stored) {'),
    'bad_frame_skipped_whole': ('../dataplane.cpp', 'feed.error(PB_DP_CRC_ERRORS);\n            ++offset;',
                                'feed.error(PB_DP_CRC_ERRORS);\n            offset += kResponse;'),
    'old_sequence_accepted': ('../dataplane.cpp', 'if (difference == 0 || difference >= 0x80000000u) {', 'if (difference == 0) {'),
    'frames_kept_after_timeout': ('session.cpp', '|| ++silent == kSilentRequests) return {PB_RT_REASON_LINK_LOST, rc};\n'
                                  '        pb_dp_reset_frames(plane_.get());\n',
                                  '|| ++silent == kSilentRequests) return {PB_RT_REASON_LINK_LOST, rc};\n'),
    'partial_write_lost': ('serial_transport.cpp', 'data = data.subspan(static_cast<std::size_t>(written));', 'data = {};'),
    # Ownership.
    'descriptor_leaked': ('serial_transport.cpp', '    port_fd_.reset();\n',
                          '    [[maybe_unused]] const int leaked = ::dup(port_fd_.get());\n    port_fd_.reset();\n'),
    # A3 (A2-T11): a refused lock keeps the port open.
    'refused_lock_keeps_descriptor': ('serial_transport.cpp', 'if (::flock(fd.get(), LOCK_EX | LOCK_NB) != 0) return',
                                      'if (::flock(fd.get(), LOCK_EX | LOCK_NB) != 0 && fd.release() >= 0) return'),
    'port_not_locked': ('serial_transport.cpp', 'if (::flock(fd.get(), LOCK_EX | LOCK_NB) != 0)',
                        'if (::flock(fd.get(), LOCK_SH | LOCK_NB) != 0)'),
    # Cancellation.
    'read_not_woken_by_stop': ('serial_transport.cpp', 'stop.wait(deadline, port_fd_.get(), POLLIN)',
                               'StopToken().wait(stop.requested() ? 0 : deadline, port_fd_.get(), POLLIN)'),
    'write_not_woken_by_stop': ('serial_transport.cpp', 'stop.wait(deadline, port_fd_.get(), POLLOUT)',
                                'StopToken().wait(stop.requested() ? 0 : deadline, port_fd_.get(), POLLOUT)'),
    'recovery_not_woken_by_stop': ('serial_transport.cpp', 'stop.wait(std::min(idle_at, end)); rc',
                                   'StopToken().wait(std::min(idle_at, end)); rc'),
    # End and errors.
    'hangup_ends_normally': ('session.cpp', 'sink.exchange_finished(result);\n        if (rc == ECANCELED) return {};\n',
                             'sink.exchange_finished(result);\n        if (rc == ECANCELED || rc == EIO) return {};\n'),
    'hangup_is_a_timeout': ('serial_transport.cpp', 'if (received == 0) return EIO;', 'if (received == 0) return ETIMEDOUT;'),
    'interrupted_read_is_fatal': ('serial_transport.cpp', 'if (errno != EINTR && errno != EAGAIN) return errno;',
                                  'if (errno != EAGAIN) return errno;'),
    'read_error_retried': ('serial_transport.cpp', 'if (errno != EINTR && errno != EAGAIN) return errno;\n        ++empty;',
                           '++empty;'),
    'empty_reads_unbounded': ('serial_transport.cpp', 'empty < kEmptyReads;', 'empty < kEmptyReads + 1000000;'),
    'busy_port_misnamed': ('serial_transport.cpp', 'errno == EWOULDBLOCK ? EBUSY : errno', 'errno'),
    'refused_settings_ignored': ('serial_transport.cpp', 'return same ? 0 : ENOTSUP;', 'return same ? 0 : 0;'),
    # Handshake and sessions.
    'acknowledgement_crc_ignored': ('serial_transport.cpp', ' || check != crc(body)) return false;', ') return false;'),
    'any_board_accepted': ('serial_transport.cpp', 'return EPROTO;', '{}'),
    'no_wait_for_old_session': ('serial_transport.cpp', 'add_saturating(last_write_ns_, timing_.recovery_ns)', 'last_write_ns_'),
    'session_never_renewed': ('serial_transport.cpp', 'add_saturating(last_read_ns_, timing_.renew_ns)', 'kNever'),
    'renewed_with_old_nonce': ('session.cpp', 'if (++identity_.nonce == 0) identity_.nonce = 1;', ''),
    'terminal_not_raw': ('serial_transport.cpp', '    ::cfmakeraw(&wanted);\n', ''),
    'session_rate_not_set': ('serial_transport.cpp', 'if (const int rc = configure(config_.baud); rc != 0) return rc;', ''),
    'fixture_called_physical': ('serial_transport.cpp', 'return PB_SOURCE_SOFTWARE_FIXTURE;', 'return PB_SOURCE_PHYSICAL_USB;'),
}

CONTROLS = {
    'address': ('c_api.cpp', '    runtime->runtime.status(*out);\n',
                '    runtime->runtime.status(*out);\n    volatile std::size_t end = 1;\n    volatile char* volatile p = new char[1];\n    p[end] = 1;\n    delete[] p;\n',
                'heap-buffer-overflow'),
    'undefined': ('c_api.cpp', '    runtime->runtime.status(*out);\n',
                  '    runtime->runtime.status(*out);\n    volatile int n = 0x7fffffff;\n    n = n + 1;\n',
                  'signed integer overflow'),
    'thread': ('runtime.cpp', '    const Lock lock(mutex_);\n    const auto& capture_id =', '    const auto& capture_id =',
               'data race'),
}


def plant(directory, file, old, new):
    """A copy of native/ with one replacement, or None if the site is not unique."""
    source = Path(directory) / 'native'
    shutil.copytree(ROOT / 'native', source, ignore=shutil.ignore_patterns('*.so', '__pycache__'))
    path = source / 'runtime' / file
    text = path.read_text()
    if text.count(old) != 1:
        return None
    path.write_text(text.replace(old, new))
    return source


def run(command, *, timeout=TIMEOUT, **options):
    """(returncode or 'timeout', output); a timeout also ends the command's children."""
    process = subprocess.Popen([str(part) for part in command], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, errors='replace', start_new_session=True, **options)
    try:
        out, _ = process.communicate(timeout=timeout)
        return process.returncode, out
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        out, _ = process.communicate()
        return 'timeout', out


def tests(build, timeout=TIMEOUT, names=TESTS, **environment):
    return run([sys.executable, '-m', 'unittest', *names], cwd=ROOT,
               env=dict(os.environ, PB_TEST_RUNTIME_DIRECTORY=str(build), PB_TEST_REQUIRE_NATIVE='1',
                        PB_TEST_RUNTIME_SEEDS='4', PB_TEST_SERIAL_SEEDS='40', **environment), timeout=timeout)


def work(directory, name):
    path = Path(directory) / name
    path.mkdir()
    return path


# Planted defects.
def defect(name, scratch, unchanged, serial):
    """Build one planted defect, reusing every object it does not change, and test it."""
    module, directory = fixture.builder(), work(scratch, name)
    sources = [*module.RUNTIME_SOURCES, 'runtime/main.cpp']
    file, old, new = (SERIAL_DEFECTS if serial else DEFECTS).get(name, ('', '', ''))
    objects = list(unchanged)
    source = ROOT / 'native'
    if file:
        source = plant(directory, file, old, new)
        if source is None:
            return dict(outcome='site_not_unique', detected=False)
        changed = [s for s in sources if s.startswith('runtime/')] if file.endswith('.h') else [
            os.path.normpath(f'runtime/{file}')]
        try:
            built = module.compile_objects(directory, changed, module.runtime_flags(), source)
        except subprocess.CalledProcessError:
            return dict(outcome='build_failed', detected=False)
        for s, path in zip(changed, built):
            objects[sources.index(s)] = path
    build = directory / 'build'
    module.link_runtime(build, objects[:-1], objects[-1], source=source)
    programs = {}
    if serial:
        fixture.link_runtime_check(build / 'serial_check', objects[:-1], source=source, name='serial_check')
        os.link(Path(scratch) / module.DEVICE, build / module.DEVICE)
    else:
        fixture.link_runtime_check(build / 'check', objects[:-1], source=source)
        fixture.link_runtime_check(build / 'allocation_check', objects[:-1], source=source, name='allocation_check')
        consumer = fixture.build_consumer(build / 'consumer', build / module.RUNTIME)
    with ThreadPoolExecutor(4) as pool:
        python = [pool.submit(tests, build, names=names) for names in ([[name] for name in SERIAL_TESTS] if serial else [TESTS])]
        if not serial:
            programs = {'check': pool.submit(run, [build / 'check', work(directory, 'check-work'), 20]),
                        'consumer': pool.submit(run, [consumer, work(directory, 'consumer-work')]),
                        'allocation_check': pool.submit(run, [build / 'allocation_check', work(directory, 'allocation-work')])}
        results = [future.result() for future in python]
        ends = {program: future.result() for program, future in programs.items()}
    failing = []
    for code, out in results:
        lines = [line for line in out.splitlines() if line.startswith(('FAIL:', 'ERROR:'))]
        failing += lines or ([f'the tests ended with {code}'] if code != 0 else [])
    failing += [f'{program} ended with {end}: ' + (text.strip().splitlines() or [''])[-1]
                for program, (end, text) in ends.items() if end != 0]
    shutil.rmtree(directory)
    return dict(outcome='detected' if failing else 'survived', detected=bool(failing), failing_tests=failing)


SELECTED = ''


def defects(out, _rounds, serial=False):
    module = fixture.builder()
    names = [name for name in (SERIAL_DEFECTS if serial else DEFECTS) if SELECTED in name]
    if not names:
        raise SystemExit(f'No planted defect name contains {SELECTED!r}')
    with tempfile.TemporaryDirectory(prefix='pulsebridge-runtime-defects-') as scratch:
        unchanged = module.compile_objects(scratch, [*module.RUNTIME_SOURCES, 'runtime/main.cpp'], module.runtime_flags())
        if serial:
            module.build_device(scratch)

        def one(name):
            result = defect(name, scratch, unchanged, serial)
            print(name, result['outcome'], len(result.get('failing_tests', ())), flush=True)
            return name, result
        with ThreadPoolExecutor(WORKERS) as pool:
            results = dict(pool.map(one, ['unchanged', *names]))
    baseline = results.pop('unchanged')
    return dict(selected=SELECTED or 'all', unchanged_passes=baseline['outcome'] == 'survived', unchanged=baseline, defects=results,
                passed=baseline['outcome'] == 'survived' and all(r['detected'] for r in results.values()))


def serial_defects(out, rounds):
    return defects(out, rounds, serial=True)


# The C++ SDK: a changed header, the unchanged library and tests/native/sdk_check.cpp.
SDK_DEFECTS = {
    'sdk_destructor_leaks': ('if (pb_rt_destroy(runtime) == 0) return;  // Never started, or already ended.', 'return;'),
    'sdk_destructor_stops_without_cancel_or_free': ('.count()) == 0) pb_rt_destroy(runtime);', '.count()) == 0) {}'),
    'sdk_close_does_not_cancel': ('noexcept {\n        cancel();\n', 'noexcept {\n        stop();\n        if (status().state < PB_RT_RUNNING) return true;\n'),
    'sdk_close_does_not_wait': ('return pb_rt_wait(runtime_.get(), detail::timeout_ns(timeout)) != ETIMEDOUT;', 'return timeout != forever;'),
    'sdk_timeout_is_the_end': ('if (error == ETIMEDOUT) return {{}, ReadState::timeout};', 'if (error == ETIMEDOUT) return {};'),
    'sdk_end_is_an_exception': ('        if (error == ENODATA) return {{}, ReadState::ended};\n', ''),
    'sdk_whole_buffer_returned': ('return {buffer.first(count), ReadState::ready};', 'return {buffer, ReadState::ready};'),
    'sdk_wanted_ignored': ('wanted, detail::timeout_ns(timeout), &count);', 'wanted != 0, detail::timeout_ns(timeout), &count);'),
    'sdk_error_reason_lost': ('throw SessionError(s.os_error != 0 ? static_cast<int>(s.os_error) : error, s.reason);',
                              'throw SessionError(error, s.reason);'),
    'sdk_negative_time_accepted': ('if (d.count() < 0) throw std::system_error(EINVAL, std::generic_category(), "negative duration");\n', '\n'),
    'sdk_passed_deadline_waits_forever': ('d.count() < 0 ? 0 : d.count()', 'd.count()'),
    'sdk_stop_cancels_capture': ('detail::check(pb_rt_capture_stop(runtime_.get(), 0)', 'detail::check(pb_rt_capture_stop(runtime_.get(), 1)'),
    'sdk_capture_errors_hidden': ('detail::check(pb_rt_capture_start(runtime_.get(), &view, sizeof view), "pb_rt_capture_start");',
                                  '(void)pb_rt_capture_start(runtime_.get(), &view, sizeof view);'),
    'sdk_capture_not_passed': ('        if (capture_) out.capture = capture_->view();\n', ''),
    'sdk_events_from_the_start': ('pb_rt_events(runtime_.get(), after,', 'pb_rt_events(runtime_.get(), after * 0,'),
    'sdk_wait_never_ends': ('        if (error == ETIMEDOUT) return false;\n        detail::check(error, what);\n        return true;',
                            '        if (error == ETIMEDOUT) return false;\n        detail::check(error, what);\n        return false;'),
}


def build_sdk_check(output, include, library, sanitize=None):
    flags = [] if sanitize is None else [f'-fsanitize={sanitize}', '-fno-omit-frame-pointer', '-g']
    subprocess.run([*fixture.builder().compiler(), '-std=c++20', '-O1', '-Wall', '-Wextra', '-pthread', *flags, f'-I{include}',
                    str(ROOT / 'tests/native/sdk_check.cpp'), str(library), f'-Wl,-rpath,{Path(library).resolve().parent}',
                    '-o', str(output)], check=True, capture_output=True)
    return output


def sdk_defects(out, _rounds):
    module = fixture.builder()
    with tempfile.TemporaryDirectory(prefix='pulsebridge-sdk-defects-') as scratch:
        library, _ = module.build_runtime(Path(scratch) / 'lib')

        def one(name):
            directory = work(scratch, name)
            module.install_headers(directory / 'include')
            header = directory / 'include/pulsebridge.hpp'
            text = header.read_text()
            if name != 'unchanged':
                old, new = SDK_DEFECTS[name]
                if text.count(old) != 1:
                    return name, dict(outcome='site_not_unique', detected=False)
                header.write_text(text.replace(old, new))
            try:
                program = build_sdk_check(directory / 'check', directory / 'include', library)
            except subprocess.CalledProcessError:
                return name, dict(outcome='build_failed', detected=False)
            end, text = run([program, work(directory, 'work')], timeout=30)
            print(name, end, (text.strip().splitlines() or [''])[-1], flush=True)
            return name, dict(outcome='survived' if end == 0 else 'detected', detected=end != 0,
                              failing_tests=[f'{end}: {text.strip()[-300:]}'] if end != 0 else [])
        with ThreadPoolExecutor(WORKERS) as pool:
            results = dict(pool.map(one, ['unchanged', *(name for name in SDK_DEFECTS if SELECTED in name)]))
    baseline = results.pop('unchanged')
    return dict(unchanged_passes=baseline['outcome'] == 'survived', unchanged=baseline, defects=results,
                passed=baseline['outcome'] == 'survived' and all(r['detected'] for r in results.values()))


def misplaced():
    """Planted changes whose place in the source is missing or not unique: they would test nothing."""
    def count(path, old):
        return (ROOT / 'native' / path).read_text().count(old)
    sites = {name: count(f'runtime/{file}', old) for group in (DEFECTS, SERIAL_DEFECTS) for name, (file, old, _) in group.items()}
    sites.update({f'control_{name}': count(f'runtime/{file}', old) for name, (file, old, _, _) in CONTROLS.items()})
    sites.update({name: count('pulsebridge.hpp', old) for name, (old, _) in SDK_DEFECTS.items()})
    return sorted(name for name, number in sites.items() if number != 1)


# Sanitizers.
OPTIONS = dict(ASAN_OPTIONS='halt_on_error=1', UBSAN_OPTIONS='halt_on_error=1:print_stacktrace=1',
               TSAN_OPTIONS='halt_on_error=1:second_deadlock_stack=1')


def preload():
    """GCC's sanitizer runtimes, which must be loaded before Python itself."""
    compiler, names = fixture.builder().compiler(), ['libasan.so', 'libubsan.so']
    found = [subprocess.run([*compiler, f'-print-file-name={name}'], capture_output=True, text=True,
                            check=True).stdout.strip() for name in names]
    if not all(Path(path).is_file() for path in found):
        raise SystemExit(f'the compiler has no {names}')
    return ':'.join(str(Path(path).resolve()) for path in found)


def control(kind, sanitize, scratch):
    file, old, new, expected = CONTROLS[kind]
    directory = work(scratch, f'control-{kind}')
    source = plant(directory, file, old, new)
    if source is None:
        return False, 'site not unique'
    program = fixture.build_runtime_check(directory / 'check', sanitize=sanitize, source=source)
    code, out = run([program, work(directory, 'work'), 20], env=dict(os.environ, **OPTIONS), timeout=600)
    return code != 0 and expected in out, out


def sanitizer(sanitize, out, scratch, rounds):
    module, name = fixture.builder(), 'tsan' if sanitize == 'thread' else 'asan'
    build, environment = out / name, dict(os.environ, **OPTIONS)
    library, program = module.build_runtime(build, sanitize=sanitize)
    check = fixture.build_runtime_check(build / 'check', sanitize=sanitize)
    serial = fixture.build_runtime_check(build / 'serial_check', sanitize=sanitize, name='serial_check')
    allocation = fixture.build_runtime_check(build / 'allocation_check', sanitize=sanitize, name='allocation_check')
    module.build_device(build, sanitize=sanitize)
    consumer = fixture.build_consumer(build / 'consumer', library, sanitize=sanitize)
    sdk = build_sdk_check(build / 'sdk_check', ROOT / 'native', library, sanitize)
    capture = work(scratch, f'{name}-program') / 'capture'
    commands = dict(check=[check, work(scratch, f'{name}-check'), rounds],
                    serial=[serial, work(scratch, f'{name}-serial'), rounds],
                    serial_differential=[serial, '--differential', 1, 200],
                    allocation=[allocation, work(scratch, f'{name}-allocation')],
                    consumer=[consumer, work(scratch, f'{name}-consumer')],
                    sdk=[sdk, work(scratch, f'{name}-sdk')], doctor=[program, 'doctor'],
                    # Both queues hold the whole session: a slow machine must not end the capture by its limit.
                    program=[program, '--events', 3000, '--samples', '--queue', 4096, '--capture-queue', 4096,
                             '--capture', capture, '--drop-every', 1000, '--timeout-ms', 5])
    result = {}
    for step, command in commands.items():
        code, text = run(command, env=environment, timeout=600)
        (out / f'{name}-{step}.log').write_text(text if step != 'serial_differential' or code != 0 else
                                                f'{len(text.splitlines())} sessions, exit status 0\n')
        result[step] = code == 0 and 'Sanitizer' not in text and 'runtime error' not in text
    if name == 'asan' and 'clang' not in module.compiler()[0]:
        # clang links ASan into the program itself, which cannot run under a preloaded copy.
        # Python itself keeps memory until exit, so only here leaks are not looked for; the check above does.
        code, text = tests(build, 600, [*TESTS, *SERIAL_TESTS], LD_PRELOAD=preload(), ASAN_OPTIONS='detect_leaks=0:halt_on_error=1',
                           UBSAN_OPTIONS=OPTIONS['UBSAN_OPTIONS'])
        (out / 'asan-tests.log').write_text(text)
        result['python_tests'] = code == 0 and 'AddressSanitizer' not in text and 'runtime error' not in text
    return result


def sanitizers(out, rounds):
    with tempfile.TemporaryDirectory(prefix='pulsebridge-runtime-sanitizers-') as scratch, ThreadPoolExecutor(2) as pool:
        both = {'asan': 'address,undefined', 'tsan': 'thread'}
        controls = {kind: pool.submit(control, kind, 'thread' if kind == 'thread' else 'address,undefined', scratch)
                    for kind in CONTROLS}
        runs = {name: pool.submit(sanitizer, flags, out, scratch, rounds) for name, flags in both.items()}
        detected = {}
        for kind, future in controls.items():
            detected[kind], text = future.result()
            (out / f'control-{kind}.log').write_text(text)
        results = {name: future.result() for name, future in runs.items()}
    return dict(positive_controls_detected=detected, clean=results, rounds=rounds,
                passed=all(detected.values()) and all(all(r.values()) for r in results.values()))


def reached(directory):
    """gcov's counts for the files of native/: {file: {line: count}}, {file: {(line, number): count}}."""
    lines, branches = {}, {}
    for data in sorted(directory.glob('*.gcda')):
        text = subprocess.run(['gcov', '-b', '-c', '--json-format', '--stdout', data.name], cwd=directory, check=True,
                              capture_output=True, text=True).stdout
        for file in (file for part in text.splitlines() for file in json.loads(part)['files']):
            path = Path(file['file'])
            path = (path if path.is_absolute() else ROOT / 'native' / path).resolve()
            if not path.is_relative_to(ROOT / 'native'):
                continue
            name = str(path.relative_to(ROOT / 'native'))
            for line in file['lines']:
                number = line['line_number']
                counts = lines.setdefault(name, {})
                counts[number] = counts.get(number, 0) + line['count']
                for position, branch in enumerate(line['branches']):
                    if not branch['throw']:  # Exception edges the compiler adds to ordinary calls.
                        counts = branches.setdefault(name, {})
                        counts[number, position] = counts.get((number, position), 0) + branch['count']
    return lines, branches


def coverage(out, rounds):
    os.environ['CXX'] = 'g++ --coverage -fprofile-update=atomic'  # gcov reads GCC's format only.
    os.environ['CC'] = 'gcc'
    with tempfile.TemporaryDirectory(prefix='pulsebridge-runtime-coverage-') as scratch:
        return measure(out, rounds, work(scratch, 'build'), scratch)


def measure(out, rounds, build, scratch):
    module = fixture.builder()
    flags = ['-O0' if flag == '-O2' else flag for flag in module.runtime_flags()]
    objects = module.compile_objects(build, [*module.RUNTIME_SOURCES, 'runtime/main.cpp'], flags)
    library, _ = module.link_runtime(build, objects[:-1], objects[-1])
    plane = module._compile(build, module.DATAPLANE, [str(objects[0])], [], None, module.HERE)
    for name in ('serial_check', 'runtime_check', 'allocation_check'):
        fixture.link_runtime_check(build / name, objects[:-1], name=name)
    module.build_device(build)
    sdk, consumer = build_sdk_check(build / 'sdk_check', ROOT / 'native', library), fixture.build_consumer(build / 'consumer', library)
    with ThreadPoolExecutor(WORKERS) as pool:
        steps = {name.rpartition('.')[2]: pool.submit(tests, build, 300, [name], PB_TEST_DATAPLANE_LIBRARY=str(plane))
                 for name in (*TESTS, *SERIAL_TESTS, 'tests.test_dataplane_native')}
        steps.update({name: pool.submit(run, [build / name, work(scratch, name), rounds], timeout=300)
                      for name in ('serial_check', 'runtime_check')})
        steps.update({program.name: pool.submit(run, [program, work(scratch, program.name)], timeout=300)
                      for program in (build / 'allocation_check', sdk, consumer)})
        passed = {}
        for name, future in steps.items():
            code, text = future.result()
            (out / f'coverage-{name}.log').write_text(text)
            passed[name] = code == 0
    lines, branches = reached(build)
    files = {name: dict(lines=len(counts), lines_reached=sum(map(bool, counts.values())),
                        missed_lines=sorted(number for number, count in counts.items() if not count),
                        branches=len(branches.get(name, {})), branches_reached=sum(map(bool, branches.get(name, {}).values())))
             for name, counts in sorted(lines.items())}
    total = {key: sum(file[key] for file in files.values()) for key in ('lines', 'lines_reached', 'branches', 'branches_reached')}
    return dict(steps=passed, files=files, total=total, passed=all(passed.values()) and bool(files))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--only', choices=('sanitizers', 'defects', 'serial-defects', 'sdk-defects', 'coverage'), required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--rounds', type=int, default=60, help='rounds of the repeated and concurrent sections')
    parser.add_argument('--select', default='', help='only the planted defects whose name contains this text')
    args = parser.parse_args()
    global SELECTED
    SELECTED = args.select
    if not sys.platform.startswith('linux'):
        raise SystemExit('the runtime checks need Linux')
    args.out.mkdir(parents=True, exist_ok=True)
    checks = {'sanitizers': sanitizers, 'defects': defects, 'serial-defects': serial_defects, 'sdk-defects': sdk_defects,
              'coverage': coverage}
    result = checks[args.only](args.out.resolve(), args.rounds)
    result.update(check=args.only, compiler=shlex.join(fixture.builder().compiler()), machine=platform.machine())
    text = json.dumps(result, indent=2, sort_keys=True)
    (args.out / f'{args.only}.json').write_text(text + '\n')
    print(text)
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
