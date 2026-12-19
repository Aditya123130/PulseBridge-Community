#!/usr/bin/env python3
"""Sanitizer runs and planted defects for the V8.5 native data plane.

    python tools/dataplane_checks.py --only sanitizers --out DIR
    python tools/dataplane_checks.py --only defects --out DIR [--seeds 300]

sanitizers: builds the data plane with ASan+UBSan, proves the build reports a
planted heap overflow (positive control), then runs tests.test_dataplane_native
against it with the runtimes preloaded.

defects: each planted defect is one exact replacement in a temporary copy of
native/; the differential tests must fail for every one, so a passing suite is
known to be able to fail. A defect whose site is not unique, or that does not
build, fails the check: it would otherwise prove nothing.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
TESTS = 'tests.test_dataplane_native'

# name: (original text in native/dataplane.cpp, planted defect)
DEFECTS = {
    'sequence_wrap_boundary': ('difference >= 0x80000000u', 'difference > 0x80000000u'),
    'gap_off_by_one': ('r.sequence_gap = difference - 1;', 'r.sequence_gap = difference - 2;'),
    'std_floor_strict': ('std_pct >= 0.0001', 'std_pct > 0.0001'),
    'threshold_strict': ('std::fabs(z) >= threshold', 'std::fabs(z) > threshold'),
    'drop_trailing_p': ("const std::size_t keep = buffer[end - 1] == 'P' ? 1 : 0;", 'const std::size_t keep = 0;'),
    'skip_count_off_by_one': ('if (start > offset) feed.error', 'if (start > offset + 1) feed.error'),
    'ratio_ignores_sticky': ('const bool sticky = scaled % denominator != 0;', 'const bool sticky = false;'),
    'ready_strict': ('const bool ready = n >= ready_n;', 'const bool ready = n > ready_n;'),
    'no_ppm_range_check': ('f[31] != 0 || ppm > kMaxPpm || ppm < -kMaxPpm)', 'f[31] != 0)'),
    'crc_counted_as_format': ('feed.error(PB_DP_CRC_ERRORS);', 'feed.error(PB_DP_FORMAT_ERRORS);'),
    'overflow_not_counted': ('        feed.error(PB_DP_PARSER_OVERFLOWS);\n', ''),
}

CONTROL = r'''
import ctypes, sys
lib = ctypes.CDLL(sys.argv[1])
lib.pb_dp_create.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
lib.pb_dp_window_append.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int32]
lib.pb_dp_window_values.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]
libc = ctypes.CDLL(None)
libc.malloc.restype = ctypes.c_void_p
libc.malloc.argtypes = [ctypes.c_size_t]
class Config(ctypes.Structure):
    _fields_ = [('threshold', ctypes.c_double), ('ready_n', ctypes.c_uint32), ('reserved', ctypes.c_uint32)]
config, plane = Config(2.0, 128, 0), ctypes.c_void_p()
assert lib.pb_dp_create(ctypes.byref(config), ctypes.byref(plane)) == 0
for value in (1, 2, 3):
    lib.pb_dp_window_append(plane, 0, value)
one = libc.malloc(4)  # room for one value; the call is told there are 128
lib.pb_dp_window_values(plane, 0, one, 128)
print('the overflow was not reported')
'''


def builder():
    spec = importlib.util.spec_from_file_location('pulsebridge_native_build', ROOT / 'native/build.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def runtime(name):
    found = subprocess.run([*builder().compiler(), f'-print-file-name={name}'], capture_output=True, text=True,
                           check=True).stdout.strip()
    if not found or not Path(found).is_file():
        raise SystemExit(f'the compiler has no {name}')
    return str(Path(found).resolve())


def preload():
    """The sanitizer runtimes, which must be loaded before Python itself."""
    names = ('libclang_rt.asan-x86_64.so',) if 'clang' in ' '.join(builder().compiler()) else ('libasan.so', 'libubsan.so')
    if 'clang' in ' '.join(builder().compiler()) and platform.machine() != 'x86_64':
        names = (f'libclang_rt.asan-{platform.machine()}.so',)
    return ':'.join(runtime(name) for name in names)


def unittest(library, seeds, extra=None):
    environment = dict(os.environ, PB_TEST_DATAPLANE_LIBRARY=str(library), PB_TEST_DIFFERENTIAL_SEEDS=str(seeds),
                       PB_TEST_REQUIRE_NATIVE='1', **(extra or {}))
    return subprocess.run([sys.executable, '-m', 'unittest', TESTS], cwd=ROOT, env=environment,
                          capture_output=True, text=True)


def sanitizers(out, seeds):
    library = builder().build_dataplane(out / 'asan', sanitize='address,undefined')
    environment = dict(LD_PRELOAD=preload(), ASAN_OPTIONS='detect_leaks=0:halt_on_error=1:abort_on_error=0',
                       UBSAN_OPTIONS='halt_on_error=1:print_stacktrace=1')
    control = subprocess.run([sys.executable, '-c', CONTROL, str(library)], env=dict(os.environ, **environment),
                             capture_output=True, text=True)
    detected = control.returncode != 0 and 'heap-buffer-overflow' in control.stderr
    (out / 'asan-control.txt').write_text(control.stdout + control.stderr)
    run = unittest(library, seeds, environment)
    (out / 'asan-tests.log').write_text(run.stdout + run.stderr)
    clean = run.returncode == 0 and 'runtime error' not in run.stderr and 'ERROR: AddressSanitizer' not in run.stderr
    return dict(positive_control_detected=detected, tests_passed=clean, seeds=seeds,
                tests_returncode=run.returncode, passed=detected and clean)


def defects(out, seeds):
    results, module = {}, builder()
    original = (ROOT / 'native/dataplane.cpp').read_text()
    with tempfile.TemporaryDirectory(prefix='pulsebridge-dataplane-defects-') as scratch:
        for name, (old, new) in DEFECTS.items():
            source = Path(scratch, name, 'native')
            shutil.copytree(ROOT / 'native', source, ignore=shutil.ignore_patterns('*.so', '__pycache__'))
            if original.count(old) != 1:
                results[name] = dict(outcome='site_not_unique', detected=False)
                continue
            (source / 'dataplane.cpp').write_text(original.replace(old, new))
            try:
                library = module.build_dataplane(source.parent / 'lib', source=source)
            except subprocess.CalledProcessError:
                results[name] = dict(outcome='build_failed', detected=False)
                continue
            run = unittest(library, seeds)
            failing = [line for line in run.stderr.splitlines() if line.startswith(('FAIL:', 'ERROR:'))]
            results[name] = dict(outcome='detected' if run.returncode else 'survived',
                                 detected=run.returncode != 0, failing_tests=failing)
            print(name, results[name]['outcome'], len(failing), flush=True)
            shutil.rmtree(source.parent)
    return dict(defects=results, seeds=seeds, passed=all(r['detected'] for r in results.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--only', choices=('sanitizers', 'defects'), required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--seeds', type=int, default=300)
    args = parser.parse_args()
    if not sys.platform.startswith('linux'):
        raise SystemExit('the data plane checks need Linux')
    args.out.mkdir(parents=True, exist_ok=True)
    result = (sanitizers if args.only == 'sanitizers' else defects)(args.out.resolve(), args.seeds)
    result.update(check=args.only, compiler=shlex.join(builder().compiler()), machine=platform.machine())
    text = json.dumps(result, indent=2, sort_keys=True)
    (args.out / f'{args.only}.json').write_text(text + '\n')
    print(text)
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
