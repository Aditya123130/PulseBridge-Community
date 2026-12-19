"""Build the optional native libraries. Standard library and a C++20 compiler only.

libpulsebridge_capture.so is the capture engine (pb_capture.h, ABI 2) and
libpulsebridge_dataplane.so the V8.5 data plane (pb_dataplane.h, ABI 1).

    python native/build.py               # into pi/, for a source checkout
    python native/build.py --out DIR     # somewhere else
    python native/build.py --sanitize address,undefined --out DIR

The output depends only on the sources, compiler and flags: no path or time is
embedded, so two builds with the same toolchain are byte-identical.
"""
import argparse
import hashlib
import os
from pathlib import Path
import shlex
import subprocess
import sys

HERE = Path(__file__).resolve().parent
LIBRARY = 'libpulsebridge_capture.so'
DATAPLANE = 'libpulsebridge_dataplane.so'
# Bit-identical results with the Python reference need unfused multiply-add.
DATAPLANE_FLAGS = ['-ffp-contract=off', '-fno-fast-math']
WARNINGS = ('-Wall -Wextra -Wpedantic -Wshadow -Wconversion -Wsign-conversion -Wnon-virtual-dtor '
            '-Wold-style-cast -Werror').split()
FLAGS = ['-std=c++20', '-O2', '-g0', '-fPIC', '-pthread', '-fvisibility=hidden', '-fstack-protector-strong',
         f'-ffile-prefix-map={HERE}=.']
LINK = ['-shared', '-static-libstdc++', '-static-libgcc', '-Wl,--no-undefined',
        '-Wl,-z,relro,-z,now', '-Wl,--version-script=exports.map', '-Wl,--build-id=none', '-Wl,-s']


def compiler():
    return shlex.split(os.environ.get('CXX', 'g++'))


def _compile(directory, name, sources, extra, sanitize, source):
    output = Path(directory) / name
    output.parent.mkdir(parents=True, exist_ok=True)
    link = LINK if sanitize is None else ['-shared', '-g', '-fno-omit-frame-pointer', f'-fsanitize={sanitize}']
    partial = output.with_name(output.name + '.partial')
    try:
        subprocess.run([*compiler(), *FLAGS, *extra, *WARNINGS, *sources, *link,
                        '-o', str(partial.resolve())], cwd=source, check=True)
        os.replace(partial, output)  # A running process keeps its old library.
    finally:
        partial.unlink(missing_ok=True)
    return output


def build_dataplane(directory, *, sanitize=None, source=HERE):
    """Compile only the data plane into directory and return its path."""
    if not sys.platform.startswith('linux'):
        raise RuntimeError('the native data plane is only built for Linux')
    return _compile(directory, DATAPLANE, ['dataplane.cpp'], DATAPLANE_FLAGS, sanitize, source)


def build(directory, *, sanitize=None, source=HERE):
    """Compile both libraries into directory; return the capture engine's path.

    Failures raise. The capture engine's command line is unchanged from V8.4.
    """
    if not sys.platform.startswith('linux'):
        raise RuntimeError('the native capture engine is only built for Linux')
    output = _compile(directory, LIBRARY, ['capture_engine.cpp'], [], sanitize, source)
    build_dataplane(directory, sanitize=sanitize, source=source)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=Path, default=HERE.parent / 'pi')
    parser.add_argument('--sanitize', help='GCC sanitizer list, for test builds only.')
    args = parser.parse_args()
    output = build(args.out, sanitize=args.sanitize)
    for path in (output, output.with_name(DATAPLANE)):
        print(hashlib.sha256(path.read_bytes()).hexdigest(), path)


if __name__ == '__main__':
    main()
