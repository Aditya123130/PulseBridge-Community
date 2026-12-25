"""Build the optional native libraries. Standard library and a C++20 compiler only.

libpulsebridge_capture.so is the capture engine (pb_capture.h, ABI 2) and
libpulsebridge_dataplane.so the V8.5 data plane (pb_dataplane.h, ABI 1).
--runtime builds the V8.5 native runtime instead: libpulsebridge_runtime.so
(pb_runtime.h, ABI 1) and the program pulsebridge-runtime.
--package builds what a native wheel contains: all of these and the public headers.
--sdk builds the runtime as a directory to install for C and C++ programs: bin, lib
with a pkg-config file, include and the licence. It can be moved after the build.
--device builds pulsebridge-pty-device, a software device behind a pseudo-terminal
for tests and for the demonstration without hardware.

    python native/build.py               # into pi/, for a source checkout
    python native/build.py --package     # the same with the session runtime
    python native/build.py --out DIR     # somewhere else
    python native/build.py --sanitize address,undefined --out DIR
    python native/build.py --runtime --device --out DIR
    python native/build.py --sdk --out DIR

The output depends only on the sources, compiler and flags: no path or time is
embedded, so two builds with the same toolchain are byte-identical.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
LIBRARY = 'libpulsebridge_capture.so'
DATAPLANE = 'libpulsebridge_dataplane.so'
RUNTIME = 'libpulsebridge_runtime.so'
PROGRAM = 'pulsebridge-runtime'
DEVICE = 'pulsebridge-pty-device'
HEADERS = ('pb_capture.h', 'pb_runtime.h', 'pulsebridge.hpp')
PKG_CONFIG = """prefix=${pcfiledir}/../..
Name: pulsebridge-runtime
Description: PulseBridge Community native runtime, C ABI 1 and C++20 header
Version: %s
Cflags: -I${prefix}/include
Libs: -L${prefix}/lib -lpulsebridge_runtime
"""
RUNTIME_SOURCES = ['dataplane.cpp', 'capture_engine.cpp', *(f'runtime/{name}.cpp' for name in (
    'support', 'config', 'synthetic_transport', 'serial_transport', 'capture_sink', 'session', 'runtime', 'c_api'))]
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


def _compile(directory, name, sources, extra, sanitize, source, link=None):
    output = Path(directory) / name
    output.parent.mkdir(parents=True, exist_ok=True)
    link = LINK if link is None else link
    if sanitize is not None:
        link = [flag for flag in link if flag == '-shared'] + ['-g', '-fno-omit-frame-pointer', f'-fsanitize={sanitize}']
    partial = output.with_name(output.name + '.partial')
    try:
        subprocess.run([*compiler(), *FLAGS, *extra, *WARNINGS, *sources, *link,
                        '-o', str(partial.resolve())], cwd=source, check=True)
        partial.chmod(0o755)  # Whatever the umask, others can run what a wheel or an SDK contains.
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


def compile_objects(directory, sources, flags, source=HERE):
    """Compile each source to an object in directory, a few at a time; return the objects in order."""
    def one(name):
        output = Path(directory).resolve() / (name.replace('/', '-') + '.o')
        subprocess.run([*compiler(), *flags, '-c', name, '-o', str(output)], cwd=source, check=True)
        return output
    with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        return list(pool.map(one, sources))


def software_version():
    version = re.search(r'^__version__ = "([\w.+-]+)"$', (HERE.parent / 'pi/version.py').read_text(encoding='utf-8'), re.M)
    if version is None:
        raise RuntimeError('pi/version.py has no readable version')
    return version.group(1)


def runtime_flags(sanitize=None):
    """The compiler flags of the runtime's objects."""
    checked = [] if sanitize is None else ['-g', '-fno-omit-frame-pointer', f'-fsanitize={sanitize}']
    return [*FLAGS, *DATAPLANE_FLAGS, f'-DPB_SOFTWARE_VERSION="{software_version()}"', *WARNINGS, *checked]


def link_runtime(directory, objects, main, *, sanitize=None, source=HERE):
    """Link the library from objects and the program from objects and main; return both paths."""
    library = [flag.replace('exports.map', 'runtime/exports.map') for flag in LINK] + [f'-Wl,-soname,{RUNTIME}']
    program = [flag for flag in LINK if flag != '-shared' and 'exports.map' not in flag] + ['-pie']
    objects = [str(path) for path in objects]
    return (_compile(directory, RUNTIME, objects, [], sanitize, source, library),
            _compile(directory, PROGRAM, [*objects, str(main)], [], sanitize, source, program))


def build_runtime(directory, *, sanitize=None, source=HERE):
    """Compile the native runtime library and program into directory; return both paths."""
    if not sys.platform.startswith('linux'):
        raise RuntimeError('the native runtime is only built for Linux')
    with tempfile.TemporaryDirectory(prefix='pulsebridge-runtime-') as scratch:
        *objects, main = compile_objects(scratch, [*RUNTIME_SOURCES, 'runtime/main.cpp'], runtime_flags(sanitize), source)
        return link_runtime(directory, objects, main, sanitize=sanitize, source=source)


def _replace(source, output):
    """Copy a file into place under a new inode. A running process keeps the old one."""
    scratch = output.with_name(f'.{output.name}.{os.getpid()}')
    try:
        shutil.copy(source, scratch)
        os.replace(scratch, output)
    finally:
        scratch.unlink(missing_ok=True)


def install_headers(directory):
    """Copy the public headers into directory; return their paths."""
    Path(directory).mkdir(parents=True, exist_ok=True)
    return [Path(shutil.copyfile(HERE / name, Path(directory) / name)) for name in HEADERS]


def build_package(directory, *, sanitize=None):
    """Build everything native that a wheel contains; return every file."""
    output = build(directory, sanitize=sanitize)
    return [output, output.with_name(DATAPLANE), *build_runtime(directory, sanitize=sanitize),
            *install_headers(Path(directory) / 'include')]


def build_sdk(directory, *, sanitize=None):
    """Build the runtime in an installable layout; return every file."""
    directory = Path(directory)
    with tempfile.TemporaryDirectory(prefix='pulsebridge-sdk-') as scratch:
        built = build_runtime(scratch, sanitize=sanitize)
        outputs = [directory / 'lib' / RUNTIME, directory / 'bin' / PROGRAM]
        for source, output in zip(built, outputs):
            output.parent.mkdir(parents=True, exist_ok=True)
            _replace(source, output)
    package, licence = directory / 'lib/pkgconfig/pulsebridge-runtime.pc', directory / 'share/licenses/pulsebridge/LICENSE'
    for path in (package, licence):
        path.parent.mkdir(parents=True, exist_ok=True)
    package.write_text(PKG_CONFIG % software_version(), encoding='utf-8')
    shutil.copyfile(HERE.parent / 'LICENSE', licence)
    return [*outputs, *install_headers(directory / 'include'), package, licence]


def build_device(directory, *, sanitize=None, source=HERE):
    """Compile the pseudo-terminal device into directory and return its path."""
    if not sys.platform.startswith('linux'):
        raise RuntimeError('the pseudo-terminal device is only built for Linux')
    program = [flag for flag in LINK if flag != '-shared' and 'exports.map' not in flag] + ['-pie']
    return _compile(directory, DEVICE, ['fixture/main.cpp', 'dataplane.cpp'], DATAPLANE_FLAGS, sanitize, source, program)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=Path, default=HERE.parent / 'pi')
    parser.add_argument('--sanitize', help='GCC sanitizer list, for test builds only.')
    parser.add_argument('--runtime', action='store_true', help='Build the native runtime instead; needs --out.')
    parser.add_argument('--device', action='store_true', help='Build the pseudo-terminal device instead; needs --out.')
    parser.add_argument('--sdk', action='store_true', help='Build an installable directory for C and C++; needs --out.')
    parser.add_argument('--package', action='store_true', help='Build the contents of a native wheel.')
    args = parser.parse_args()
    if args.package and (args.runtime or args.device or args.sdk):
        parser.error('--package is a build of its own')
    if args.runtime or args.device or args.sdk:
        if args.out == HERE.parent / 'pi':
            parser.error('--runtime, --device and --sdk need --out')
        if args.sdk and (args.runtime or args.device):
            parser.error('--sdk is a build of its own')
        if args.sdk:
            outputs = build_sdk(args.out, sanitize=args.sanitize)
        else:
            outputs = build_runtime(args.out, sanitize=args.sanitize) if args.runtime else ()
            if args.device:
                outputs = (*outputs, build_device(args.out, sanitize=args.sanitize))
    elif args.package:
        outputs = build_package(args.out, sanitize=args.sanitize)
    else:
        output = build(args.out, sanitize=args.sanitize)
        outputs = (output, output.with_name(DATAPLANE))
    for path in outputs:
        print(hashlib.sha256(path.read_bytes()).hexdigest(), path)


if __name__ == '__main__':
    main()
