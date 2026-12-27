"""Builds the native capture engine and its C++ check for the tests.

PB_TEST_CAPTURE_LIBRARY names a prebuilt library instead, which is how
the sanitizer and defect-injection runs reuse the ordinary tests.

The test switches are named outside PULSEBRIDGE_*: the client reads every
PULSEBRIDGE_* variable as its configuration and refuses unknown names, so a
switch with such a name broke every test that runs a command.
"""
import atexit
from functools import lru_cache
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from pi import CaptureConfig
from pi._capture_native import load
from pi.capture_format import _canonical_body, make_header

ROOT = Path(__file__).resolve().parents[1]
IDENTITY = '12345678-1234-5678-1234-567812345678'
RENAMED = {'PULSEBRIDGE_REQUIRE_NATIVE': 'PB_TEST_REQUIRE_NATIVE', 'PULSEBRIDGE_DIFFERENTIAL': 'PB_TEST_DIFFERENTIAL',
           'PULSEBRIDGE_TEST_CAPTURE_LIBRARY': 'PB_TEST_CAPTURE_LIBRARY'}
for old, new in RENAMED.items():
    if old in os.environ:  # Fail loudly: ignoring it could quietly skip the native engine.
        raise RuntimeError(f'The test switch {old} is now called {new}')


# Calls the check program replaces (tests/native/capture_engine_check.cpp); every build of it wraps all of them.
WRAPPED_CALLS = ('write', 'fsync', 'close', 'mmap', 'munmap', 'pthread_create', 'pthread_join', 'pthread_mutex_lock')

def builder():
    spec = importlib.util.spec_from_file_location('pulsebridge_native_build', ROOT / 'native/build.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not sys.platform.startswith('linux') or not shutil.which(module.compiler()[0]):
        if os.environ.get('PB_TEST_REQUIRE_NATIVE') == '1':
            raise RuntimeError('This run must test the native capture engine, but there is no compiler for it')
        raise unittest.SkipTest('Building the native capture engine needs Linux and a C++20 compiler')
    return module


@lru_cache(maxsize=1)
def library_path():
    ready = os.environ.get('PB_TEST_CAPTURE_LIBRARY')
    if ready:
        return Path(ready)
    module = builder()
    directory = tempfile.mkdtemp(prefix='pulsebridge-native-')
    atexit.register(shutil.rmtree, directory, True)
    return module.build(directory)


@lru_cache(maxsize=1)
def dataplane_path():
    """The V8.5 data plane library built next to the capture engine (native/build.py builds both)."""
    ready = os.environ.get('PB_TEST_DATAPLANE_LIBRARY')
    if ready:
        return Path(ready)
    return library_path().parent / builder().DATAPLANE


@lru_cache(maxsize=1)
def library():
    return load(library_path())


def build_check(output, *, sanitize=None, source=ROOT / 'native'):
    # A static libstdc++ lets --wrap reach the pthread calls in std::thread and std::mutex.
    flags = ['-static-libstdc++']
    if sanitize is not None:
        flags += [f'-fsanitize={sanitize}', '-fno-omit-frame-pointer']
    subprocess.run([*builder().compiler(), '-std=c++20', '-O1', '-g', '-Wall', '-Wextra', '-pthread', *flags, f'-I{source}',
                    str(ROOT / 'tests/native/capture_engine_check.cpp'), '-o', str(output),
                    *(f'-Wl,--wrap={name}' for name in WRAPPED_CALLS)], check=True)
    return output


def run_check(program, directory, env=None):
    directory.mkdir()
    header = directory / 'header.json'
    header.write_bytes(_canonical_body(make_header(IDENTITY, IDENTITY, 3, CaptureConfig())))
    return subprocess.run([str(program), str(directory), str(header)], capture_output=True, text=True,
                          timeout=300, env=env)
