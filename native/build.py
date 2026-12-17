"""Build the optional native capture engine. Standard library and a C++20 compiler only.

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
WARNINGS = ('-Wall -Wextra -Wpedantic -Wshadow -Wconversion -Wsign-conversion -Wnon-virtual-dtor '
            '-Wold-style-cast -Werror').split()
FLAGS = ['-std=c++20', '-O2', '-g0', '-fPIC', '-pthread', '-fvisibility=hidden', '-fstack-protector-strong',
         f'-ffile-prefix-map={HERE}=.']
LINK = ['-shared', '-static-libstdc++', '-static-libgcc', '-Wl,--exclude-libs,ALL', '-Wl,--no-undefined',
        '-Wl,-z,relro,-z,now', '-Wl,--version-script=exports.map', '-Wl,--build-id=none', '-Wl,-s']


def compiler():
    return shlex.split(os.environ.get('CXX', 'g++'))


def build(directory, *, sanitize=None, source=HERE):
    """Compile the engine into directory and return its path; failures raise."""
    if not sys.platform.startswith('linux'):
        raise RuntimeError('the native capture engine is only built for Linux')
    output = Path(directory) / LIBRARY
    output.parent.mkdir(parents=True, exist_ok=True)
    link = LINK if sanitize is None else ['-shared', '-g', '-fno-omit-frame-pointer', f'-fsanitize={sanitize}']
    partial = output.with_name(output.name + '.partial')
    try:
        subprocess.run([*compiler(), *FLAGS, *WARNINGS, 'capture_engine.cpp', *link,
                        '-o', str(partial.resolve())], cwd=source, check=True)
        os.replace(partial, output)  # A running process keeps its old library.
    finally:
        partial.unlink(missing_ok=True)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=Path, default=HERE.parent / 'pi')
    parser.add_argument('--sanitize', help='GCC sanitizer list, for test builds only.')
    args = parser.parse_args()
    output = build(args.out, sanitize=args.sanitize)
    print(hashlib.sha256(output.read_bytes()).hexdigest(), output)


if __name__ == '__main__':
    main()
