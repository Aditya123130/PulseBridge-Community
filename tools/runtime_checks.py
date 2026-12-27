#!/usr/bin/env python3
"""Sanitizer runs and planted defects for the V8.5 native runtime.

    python tools/runtime_checks.py --only sanitizers --out DIR [--rounds 60]
    python tools/runtime_checks.py --only defects --out DIR

sanitizers: builds the runtime, its C++ check and the C consumer with ASan+UBSan
and with TSan. Each build must first report a planted fault of its kind (positive
control). Then the C++ check, the C consumer and the program must run clean; with
GCC's ASan+UBSan the Python tests also run against the library.

defects: each planted defect is one exact replacement in a temporary copy of
native/. The Python tests or the C++ check must fail for every one, and both must
pass for the unchanged copy. A defect whose site is not unique, or that does not
build, fails the check: it would otherwise prove nothing.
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

TESTS = [f'tests.test_runtime_native.{name}Tests' for name in ('ABI', 'Lifecycle', 'Conformance', 'Program')]
WORKERS = min(6, max(2, (os.cpu_count() or 1) // 2))  # Bounded memory, and timing tests are not starved.
TIMEOUT = 60  # A planted defect may hang; unchanged code needs about ten seconds.

# name: (file in native/runtime, original text, planted defect)
DEFECTS = {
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
    'cancel_after_stop_ignored': ('runtime.cpp', '        capture_.request_stop(true);\n        queue_.discard();\n', ''),
    'file_left_behind': ('runtime.cpp', '        created.abandon(config_.capture_path);\n', ''),
    'stop_not_signalled': ('runtime.cpp', '    stop_.signal();\n', ''),
    'index_from_zero': ('runtime.cpp', 'sample.index = ++samples_;', 'sample.index = samples_++;'),
    'start_reports_wrong_code': ('runtime.cpp', 'outcome == PB_RT_CANCELLED ? ECANCELED : EIO', 'EIO'),
    'failure_reported_complete': ('runtime.cpp', '    if (is_failure(reason_)) {', '    if (is_failure(reason_) && !ran) {'),
    'second_start_accepted': ('runtime.cpp', '    if (!unstarted()) return EPERM;\n    starting_ = true;',
                              '    starting_ = true;'),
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
    'output_error_hidden': ('main.cpp', 'std::fflush(stdout) != 0 || !output_ok', 'false'),
    'second_signal_ignored': ('main.cpp', '    while (pb_rt_wait(runtime, 50\'000\'000) == ETIMEDOUT) {\n        const timespec '
                              'poll{};\n        if (::sigtimedwait(&stop_signals, nullptr, &poll) > 0) '
                              'pb_rt_request_stop(runtime, stops++ != 0);\n    }',
                              '    while (pb_rt_wait(runtime, 50\'000\'000) == ETIMEDOUT) {\n    }'),
}

# Planted faults that prove a sanitizer build reports.
CONTROLS = {
    'address': ('c_api.cpp', '    runtime->runtime.status(*out);\n',
                '    runtime->runtime.status(*out);\n    volatile std::size_t end = 1;\n    volatile char* volatile p = new char[1];\n    p[end] = 1;\n    delete[] p;\n',
                'heap-buffer-overflow'),
    'undefined': ('c_api.cpp', '    runtime->runtime.status(*out);\n',
                  '    runtime->runtime.status(*out);\n    volatile int n = 0x7fffffff;\n    n = n + 1;\n',
                  'signed integer overflow'),
    'thread': ('runtime.cpp', '    const Lock lock(mutex_);\n    out.state = state_;', '    out.state = state_;', 'data race'),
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


def tests(build, timeout=TIMEOUT, **environment):
    return run([sys.executable, '-m', 'unittest', *TESTS], cwd=ROOT,
               env=dict(os.environ, PB_TEST_RUNTIME_DIRECTORY=str(build), PB_TEST_REQUIRE_NATIVE='1',
                        PB_TEST_RUNTIME_SEEDS='4', **environment), timeout=timeout)


def work(directory, name):
    path = Path(directory) / name
    path.mkdir()
    return path


# Planted defects.
def defect(name, scratch, unchanged):
    """Build one planted defect, reusing every object it does not change, and test it."""
    module, directory = fixture.builder(), work(scratch, name)
    sources = [*module.RUNTIME_SOURCES, 'runtime/main.cpp']
    file, old, new = DEFECTS.get(name, ('', '', ''))
    objects = list(unchanged)
    source = ROOT / 'native'
    if file:
        source = plant(directory, file, old, new)
        if source is None:
            return dict(outcome='site_not_unique', detected=False)
        changed = [s for s in sources if s.startswith('runtime/')] if file.endswith('.h') else [f'runtime/{file}']
        try:
            built = module.compile_objects(directory, changed, module.runtime_flags(), source)
        except subprocess.CalledProcessError:
            return dict(outcome='build_failed', detected=False)
        for s, path in zip(changed, built):
            objects[sources.index(s)] = path
    build = directory / 'build'
    module.link_runtime(build, objects[:-1], objects[-1], source=source)
    fixture.link_runtime_check(build / 'check', objects[:-1], source=source)
    consumer = fixture.build_consumer(build / 'consumer', build / module.RUNTIME)
    with ThreadPoolExecutor(3) as pool:
        python = pool.submit(tests, build)
        programs = {'check': pool.submit(run, [build / 'check', work(directory, 'check-work'), 20]),
                    'consumer': pool.submit(run, [consumer, work(directory, 'consumer-work')])}
        code, out = python.result()
        ends = {program: future.result() for program, future in programs.items()}
    failing = [line for line in out.splitlines() if line.startswith(('FAIL:', 'ERROR:'))]
    if code != 0 and not failing:
        failing = [f'the tests ended with {code}']
    failing += [f'{program} ended with {end}: ' + (text.strip().splitlines() or [''])[-1]
                for program, (end, text) in ends.items() if end != 0]
    shutil.rmtree(directory)
    return dict(outcome='detected' if failing else 'survived', detected=bool(failing), failing_tests=failing)


def defects(out, _rounds):
    module = fixture.builder()
    with tempfile.TemporaryDirectory(prefix='pulsebridge-runtime-defects-') as scratch:
        unchanged = module.compile_objects(scratch, [*module.RUNTIME_SOURCES, 'runtime/main.cpp'], module.runtime_flags())

        def one(name):
            result = defect(name, scratch, unchanged)
            print(name, result['outcome'], len(result.get('failing_tests', ())), flush=True)
            return name, result
        with ThreadPoolExecutor(WORKERS) as pool:
            results = dict(pool.map(one, ['unchanged', *DEFECTS]))
    baseline = results.pop('unchanged')
    return dict(unchanged_passes=baseline['outcome'] == 'survived', unchanged=baseline, defects=results,
                passed=baseline['outcome'] == 'survived' and all(r['detected'] for r in results.values()))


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
    consumer = fixture.build_consumer(build / 'consumer', library, sanitize=sanitize)
    capture = work(scratch, f'{name}-program') / 'capture'
    commands = dict(check=[check, work(scratch, f'{name}-check'), rounds],
                    consumer=[consumer, work(scratch, f'{name}-consumer')],
                    # Both queues hold the whole session: a slow machine must not end the capture by its limit.
                    program=[program, '--events', 3000, '--samples', '--queue', 4096, '--capture-queue', 4096,
                             '--capture', capture, '--drop-every', 1000, '--timeout-ms', 5])
    result = {}
    for step, command in commands.items():
        code, text = run(command, env=environment, timeout=600)
        (out / f'{name}-{step}.log').write_text(text)
        result[step] = code == 0 and 'Sanitizer' not in text and 'runtime error' not in text
    if name == 'asan' and 'clang' not in module.compiler()[0]:
        # clang links ASan into the program itself, which cannot run under a preloaded copy.
        # Python itself keeps memory until exit, so only here leaks are not looked for; the check above does.
        code, text = tests(build, 600, LD_PRELOAD=preload(), ASAN_OPTIONS='detect_leaks=0:halt_on_error=1',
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


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--only', choices=('sanitizers', 'defects'), required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--rounds', type=int, default=60, help='rounds of the repeated and concurrent sections')
    args = parser.parse_args()
    if not sys.platform.startswith('linux'):
        raise SystemExit('the runtime checks need Linux')
    args.out.mkdir(parents=True, exist_ok=True)
    result = (sanitizers if args.only == 'sanitizers' else defects)(args.out.resolve(), args.rounds)
    result.update(check=args.only, compiler=shlex.join(fixture.builder().compiler()), machine=platform.machine())
    text = json.dumps(result, indent=2, sort_keys=True)
    (args.out / f'{args.only}.json').write_text(text + '\n')
    print(text)
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
