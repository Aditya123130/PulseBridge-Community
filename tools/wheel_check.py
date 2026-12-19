#!/usr/bin/env python3
"""Check a built wheel, or the installed package, before it can become a release artifact.

    inspect WHEEL [--allow-linux-tag] [--out FILE]
        Reads the wheel without installing it and records its identity: name, version,
        tags, and for a platform wheel the native library's sha256, required shared
        libraries, highest glibc symbol version, ELF machine and exported symbols.
        It fails when:
          - the version differs from pi/version.py;
          - a pure wheel carries a native library, or a platform wheel does not carry
            exactly one;
          - the platform tag's architecture differs from the library's;
          - a manylinux tag promises an older glibc than the library needs;
          - the library needs anything but the C library and the dynamic loader;
          - the library exports anything but the functions declared in native/pb_capture.h;
          - on a matching machine, the library does not report the ABI version that
            pi/_capture_native.py expects.
        A plain linux_* tag names no glibc floor, so it is not portable and is refused
        unless --allow-linux-tag is given, which is for local development builds only.

    installed --engine native|python [--out FILE]
        Run outside the source checkout, in the environment the wheel was installed into.
        Checks that the package comes from site-packages and that "auto" selects the given
        engine, then records a short simulator capture with that engine and verifies it.

Needs readelf (binutils) for inspect. Results are JSON; the exit status is 0 only when
every check passed.
"""
import argparse
import ctypes
import email.parser
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any
import zipfile

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = 'libpulsebridge_capture.so'
DATAPLANE = 'libpulsebridge_dataplane.so'
# Every native library a platform wheel carries: its header, the Python module that
# names its ABI version, and the function that reports it.
LIBRARIES = {
    LIBRARY: dict(header='native/pb_capture.h', abi_source='pi/_capture_native.py', abi_function='pb_abi_version'),
    DATAPLANE: dict(header='native/pb_dataplane.h', abi_source='pi/_dataplane_native.py',
                    abi_function='pb_dp_abi_version'),
}
# What manylinux allows a wheel to need from the system, minus what this library never uses.
SYSTEM_LIBRARIES = {'libc.so.6', 'libpthread.so.0', 'libm.so.6', 'libdl.so.2', 'librt.so.1',
                    'ld-linux-x86-64.so.2', 'ld-linux-aarch64.so.1'}
MACHINES = {'x86_64': 'Advanced Micro Devices X86-64', 'aarch64': 'AArch64'}


def source_value(path, pattern):
    match = re.search(pattern, (ROOT / path).read_text(), re.M)
    if match is None:
        raise SystemExit(f'cannot read the expected value from {path}')
    return match.group(1)


def expected_exports(header='native/pb_capture.h'):
    return sorted(set(re.findall(r'\b(pb_\w+)\s*\(', (ROOT / header).read_text())))


def readelf(*args):
    if shutil.which('readelf') is None:
        raise SystemExit('readelf (binutils) is required')
    return subprocess.run(['readelf', '-W', *args], capture_output=True, text=True, check=True).stdout


def library_facts(path):
    dynamic, symbols, header = readelf('-d', str(path)), readelf('--dyn-syms', str(path)), readelf('-h', str(path))
    needed = sorted(re.findall(r'\(NEEDED\)\s+Shared library: \[([^\]]+)\]', dynamic))
    versions = {tuple(map(int, v.split('.'))) for v in re.findall(r'@GLIBC_([0-9.]+)', symbols)}
    exported = sorted({line.split()[-1].split('@')[0] for line in symbols.splitlines()
                       if re.search(r'\bFUNC\s+GLOBAL\s+DEFAULT\s+\d+\s', line)})
    found = re.search(r'Machine:\s+(.+)', header)
    machine = found.group(1).strip() if found else 'unknown'
    facts: dict[str, Any] = dict(sha256=hashlib.sha256(path.read_bytes()).hexdigest(), size=path.stat().st_size, needed=needed,
                glibc_max='.'.join(map(str, max(versions))) if versions else None, machine=machine,
                soname='(SONAME)' in dynamic, exported=exported)
    return facts


def abi_version(path, function='pb_abi_version'):
    reported = getattr(ctypes.CDLL(str(path)), function)
    reported.restype = ctypes.c_uint32
    return int(reported())


def inspect(wheel, allow_linux_tag):
    failures: list[str] = []
    report: dict[str, Any] = dict(wheel=wheel.name, sha256=hashlib.sha256(wheel.read_bytes()).hexdigest())
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        info = next(n for n in names if n.endswith('.dist-info/WHEEL'))
        meta = email.parser.Parser().parsestr(archive.read(info).decode())
        metadata = email.parser.Parser().parsestr(archive.read(info.replace('/WHEEL', '/METADATA')).decode())
        tags, libraries = meta.get_all('Tag') or [], [n for n in names if n.endswith('.so')]
        report.update(name=metadata['Name'], version=metadata['Version'], tags=tags,
                      root_is_purelib=meta['Root-Is-Purelib'], libraries=libraries)
        expected = source_value('pi/version.py', r'^__version__ = "([^"]+)"$')
        if metadata['Version'] != expected:
            failures.append(f'version {metadata["Version"]} differs from pi/version.py {expected}')
        if len(tags) != 1:
            failures.append(f'expected one tag, found {tags}')
        platform_tag = tags[0].split('-')[-1] if tags else ''
        if platform_tag == 'any':
            if libraries:
                failures.append(f'a pure wheel carries native code: {libraries}')
            return report, failures
        required = sorted(f'pulsebridge/{name}' for name in LIBRARIES)
        if sorted(libraries) != required:
            return report, failures + [f'a platform wheel must carry exactly {required}, found {libraries}']
        report['native_libraries'] = {}
        for name, contract in LIBRARIES.items():
            failures += check_library(archive, name, contract, platform_tag, allow_linux_tag, report)
    return report, failures


def check_library(archive, name, contract, platform_tag, allow_linux_tag, report):
    """The portability and interface checks for one library; failures name it unless it is the capture engine."""
    failures: list[str] = []
    prefix = '' if name == LIBRARY else f'{name}: '
    with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, name)
            path.write_bytes(archive.read(f'pulsebridge/{name}'))
            facts = report['native_libraries'][name] = library_facts(path)
            if name == LIBRARY:
                report['library'] = facts  # the V8.4 report field
            arch = re.search(r'(x86_64|aarch64)$', platform_tag)
            if arch is None or facts['machine'] != MACHINES[arch.group(1)]:
                failures.append(f'tag {platform_tag} does not match the library machine {facts["machine"]}')
            floor = re.match(r'manylinux_(\d+)_(\d+)_', platform_tag)
            if floor:
                if facts['glibc_max'] and tuple(map(int, facts['glibc_max'].split('.'))) > tuple(map(int, floor.groups())):
                    failures.append(f'tag {platform_tag} promises glibc {".".join(floor.groups())}, '
                                    f'the library needs {facts["glibc_max"]}')
            elif not (platform_tag.startswith('linux_') and allow_linux_tag):
                failures.append(f'tag {platform_tag} names no portable glibc floor')
            if extra := sorted(set(facts['needed']) - SYSTEM_LIBRARIES):
                failures.append(f'needs libraries outside the C library: {extra}')
            expected = expected_exports(contract['header'])
            if facts['exported'] != expected:
                failures.append(f'exports {facts["exported"]}, expected {expected}')
            if contract['abi_function'] not in facts['exported']:
                failures.append(f'does not export {contract["abi_function"]}, so its ABI version is unknown')
            elif arch and arch.group(1) == platform.machine():
                wanted = int(source_value(contract['abi_source'], r'^ABI_VERSION = (\d+)$'))
                facts['abi_version'] = abi_version(path, contract['abi_function'])
                if facts['abi_version'] != wanted:
                    failures.append(f'ABI version {facts["abi_version"]}, expected {wanted}')
    return [prefix + failure for failure in failures]


def installed(engine):
    failures: list[str] = []
    if Path.cwd().resolve() == ROOT or ROOT in Path.cwd().resolve().parents:
        raise SystemExit('run this outside the source checkout, so the installed package is imported')
    sys.path[:] = [p for p in sys.path if Path(p or '.').resolve() != ROOT]
    import pulsebridge  # pyright: ignore[reportMissingImports]  (the installed package)
    from pulsebridge import capture_engines  # pyright: ignore[reportMissingImports]
    from pulsebridge.version import __version__  # pyright: ignore[reportMissingImports]
    location = Path(str(pulsebridge.__file__)).resolve().parent
    engines = capture_engines()
    report: dict[str, Any] = dict(package=str(location), version=__version__, engines=engines, python=platform.python_version(),
                  machine=platform.machine(), library_present=(location / LIBRARY).exists())
    expected = source_value('pi/version.py', r'^__version__ = "([^"]+)"$')
    if __version__ != expected:
        failures.append(f'installed version {__version__} differs from pi/version.py {expected}')
    if 'site-packages' not in location.parts and 'dist-packages' not in location.parts:
        failures.append(f'the package was imported from {location}, not an installed location')
    if engines['auto'] != engine:
        failures.append(f'auto selects {engines["auto"]}, expected {engine} ({engines["native_unavailable"]})')
    cli = shutil.which('pulsebridge', path=str(Path(sys.executable).parent))
    if cli is None:
        return report, failures + ['the pulsebridge command is not installed next to this Python']
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp, 'capture.jsonl')
        record = subprocess.run([cli, 'capture', 'record', '--backend', 'simulator', '--profile', 'fast', '--boot-wait', '0',
                                 '--samples', '200', '--output', str(output), '--engine', engine],
                                capture_output=True, text=True, timeout=120, cwd=tmp)
        verify = subprocess.run([cli, 'capture', 'verify', '--input', str(output)],
                                capture_output=True, text=True, timeout=120, cwd=tmp)
    for name, result in (('record', record), ('verify', verify)):
        try:
            data = json.loads(result.stdout)['data']
        except (ValueError, KeyError):
            failures.append(f'capture {name} failed ({result.returncode}): {result.stderr[-2000:]}')
            continue
        report[name] = data
        if result.returncode or not data.get('complete'):
            failures.append(f'capture {name} did not complete: {data}')
    if 'verify' in report and not report['verify'].get('integrity_verified'):
        failures.append('the capture file failed its integrity check')
    return report, failures


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    one = commands.add_parser('inspect')
    one.add_argument('wheel', type=Path)
    one.add_argument('--allow-linux-tag', action='store_true', help='accept a non-portable linux_* tag (development only)')
    two = commands.add_parser('installed')
    two.add_argument('--engine', choices=('native', 'python'), required=True)
    for command in (one, two):
        command.add_argument('--out', type=Path, help='also write the JSON result here')
    args = parser.parse_args()
    report, failures = inspect(args.wheel, args.allow_linux_tag) if args.command == 'inspect' else installed(args.engine)
    result = dict(report, command=args.command, passed=not failures, failures=failures)
    text = json.dumps(result, indent=2, sort_keys=True)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + '\n')
    print(text)
    return 0 if not failures else 1


if __name__ == '__main__':
    sys.exit(main())
