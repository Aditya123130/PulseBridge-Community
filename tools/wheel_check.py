#!/usr/bin/env python3
"""Check a built wheel, or the installed package, before it can become a release artifact.

    inspect FILE [--allow-linux-tag] [--out FILE]
        Reads a wheel or a source archive (.tar.gz) without installing it. First its members:
        only plain files and the directories that hold them, no link or device, no path that
        leaves the target directory, no two members for one path. If that fails, nothing in
        the archive is read or run. A source archive must hold the files of this checkout,
        unchanged, with everything a build needs and nothing that was built.
        For a wheel it records its identity: name, version,
        tags, and for a platform wheel the native library's sha256, required shared
        libraries, highest glibc symbol version, ELF machine and exported symbols.
        It fails when:
          - the name, the version, the file name or the start command is not the expected one;
          - a file of the package is missing, differs from pi/, or does not belong there;
          - a file that is not a program or a library is executable;
          - RECORD does not name every file with its size and sha256;
          - a pure wheel carries a native library, or a platform wheel does not carry
            exactly one;
          - the platform tag's architecture differs from the library's;
          - a manylinux tag promises an older glibc than the library needs;
          - the library needs anything but the C library and the dynamic loader;
          - the library exports anything but the functions declared in native/pb_capture.h;
          - on a matching machine, the library does not report the ABI version that
            pi/_capture_native.py expects;
          - the program pulsebridge-runtime is not executable, breaks the same rules, or does
            not report the version of the package;
          - the C and C++ headers differ from those in native/.
        A plain linux_* tag names no glibc floor, so it is not portable and is refused
        unless --allow-linux-tag is given, which is for local development builds only.

    installed --engine native|python [--out FILE]
        Run outside the source checkout, in the environment the wheel was installed into.
        Checks that the package comes from site-packages and that "auto" selects the given
        engine, then records a short simulator capture with that engine and verifies it.
        The native session engine and the program must work, or be refused in a pure package.

Needs readelf (binutils) for inspect. Results are JSON; the exit status is 0 only when
every check passed.
"""
import argparse
import base64
import configparser
import csv
import ctypes
import email.parser
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from typing import Any
import zipfile

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = 'libpulsebridge_capture.so'
DATAPLANE = 'libpulsebridge_dataplane.so'
RUNTIME = 'libpulsebridge_runtime.so'
# Every native library a platform wheel carries: its header, the Python module that
# names its ABI version, and the function that reports it.
LIBRARIES = {
    LIBRARY: dict(header='native/pb_capture.h', abi_source='pi/_capture_native.py', abi_function='pb_abi_version'),
    DATAPLANE: dict(header='native/pb_dataplane.h', abi_source='pi/_dataplane_native.py',
                    abi_function='pb_dp_abi_version'),
    RUNTIME: dict(header='native/pb_runtime.h', abi_source='pi/_runtime_native.py',
                                      abi_function='pb_rt_abi_version'),
}
PROGRAM = 'pulsebridge-runtime'
HEADERS = ('pb_capture.h', 'pb_runtime.h', 'pulsebridge.hpp')
NAME = 'pulsebridge-community'
NATIVE = {f'pulsebridge/{name}' for name in (*LIBRARIES, PROGRAM)}
# What the build backend adds to the source archive.
GENERATED = re.compile(r'PKG-INFO|setup\.cfg|pulsebridge_community\.egg-info/[\w.-]+')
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


def unsafe_members(members):
    """Why an archive must not be unpacked. members: (path, is a directory, is a plain file or directory)."""
    failures: list[str] = []
    kinds: dict[str, bool] = {}
    for path, directory, plain in members:
        if not plain:
            failures.append(f'{path!r} is a link or a special file')
        parts = (path[:-1] if directory and path.endswith('/') else path).split('/')
        if any(part in ('', '.', '..') for part in parts) or re.search(r'[\\:\x00-\x1f\x7f]', path):
            failures.append(f'{path!r} is not a plain relative path')
            continue
        # Without case: two such files are one on some systems.
        key = '/'.join(parts).casefold()
        if key in kinds:
            failures.append(f'{path!r} is there twice')
            continue
        kinds[key] = directory
    parents = {key.rsplit('/', end)[0] for key in kinds for end in range(1, key.count('/') + 1)}
    failures += [f'{key!r} is a file and a directory' for key in sorted(parents) if kinds.get(key) is False]
    # A directory without a file has no purpose in these archives.
    used = {key.rsplit('/', end)[0] for key, directory in kinds.items() if not directory for end in range(1, key.count('/') + 1)}
    return failures + [f'the directory {key!r} is empty' for key in sorted(kinds) if kinds[key] and key not in used]


def wheel_members(archive):
    for item in archive.infolist():
        directory = item.is_dir()
        kind = stat.S_IFMT(item.external_attr >> 16)  # 0: the tool that wrote it recorded no type.
        plain = kind in ((0, stat.S_IFDIR) if directory else (0, stat.S_IFREG)) and not item.flag_bits & 1
        # The PKWARE Unix field (13) names the target of a link after its 12 bytes of times and owners.
        extra = item.extra
        while len(extra) >= 4:
            size = int.from_bytes(extra[2:4], 'little')
            plain = plain and not (extra[:2] == b'\x0d\x00' and size > 12)
            extra = extra[4 + size:]
        yield item.orig_filename, directory, plain and not (directory and item.file_size)


def package_files():
    """Every file of the pure package, by its path in the wheel."""
    return {f'pulsebridge/{path.relative_to(ROOT / "pi").as_posix()}': path for pattern in
            ('*.py', 'static/*.html', 'static/*.js', 'static/*.css') for path in (ROOT / 'pi').glob(pattern)}


def check_contents(archive, wheel, report):
    """The files, their modes and the metadata of a wheel whose members are safe."""
    failures: list[str] = []
    files = {item.filename: item for item in archive.infolist() if not item.is_dir()}
    info, sources = f'pulsebridge_community-{report["version"]}.dist-info/', package_files()
    metadata = {info + name for name in ('METADATA', 'WHEEL', 'RECORD', 'entry_points.txt', 'top_level.txt', 'licenses/LICENSE')}
    sources[info + 'licenses/LICENSE'] = ROOT / 'LICENSE'
    expected = sources.keys() | metadata
    headers = {f'pulsebridge/include/{name}' for name in HEADERS}
    if missing := sorted(expected - files.keys()):
        failures.append(f'files are missing: {missing}')
    if extra := sorted(files.keys() - expected - NATIVE - headers):
        failures.append(f'files do not belong in the package: {extra}')
    if changed := sorted(name for name in sources.keys() & files.keys() if archive.read(name) != sources[name].read_bytes()):
        failures.append(f'files differ from the source: {changed}')
    if programs := sorted(name for name, item in files.items() if item.external_attr >> 16 & 0o111 and name not in NATIVE):
        failures.append(f'files must not be executable: {programs}')
    if report['name'] != NAME or not wheel.name.startswith(info.removesuffix('.dist-info/') + '-'):
        failures.append(f'the wheel {wheel.name} names itself {report["name"]} {report["version"]}')
    if metadata <= files.keys():
        commands = configparser.ConfigParser()
        commands.read_string(archive.read(info + 'entry_points.txt').decode())
        if {name: dict(commands[name]) for name in commands.sections()} != {'console_scripts': {'pulsebridge': 'pulsebridge.cli:main'}}:
            failures.append('entry_points.txt does not define exactly the pulsebridge command')
        if archive.read(info + 'top_level.txt').decode().split() != ['pulsebridge']:
            failures.append('top_level.txt does not name exactly pulsebridge')
        rows = sorted(tuple(row) for row in csv.reader(io.StringIO(archive.read(info + 'RECORD').decode())) if row)
        if rows != sorted(record_row(name, None if name == info + 'RECORD' else archive.read(name)) for name in files):
            failures.append('RECORD does not name every file with its size and sha256')
    return failures


def record_row(name, data):
    if data is None:
        return name, '', ''
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b'=').decode()
    return name, f'sha256={digest}', str(len(data))


def inspect_source(path):
    version = source_value('pi/version.py', r'^__version__ = "([^"]+)"$')
    root = f'pulsebridge_community-{version}'
    report: dict[str, Any] = dict(source_archive=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest(), version=version)
    with tarfile.open(path, 'r:gz') as archive:
        items = archive.getmembers()
        # A sparse file is one that says other sizes than it has.
        if failures := unsafe_members((i.name, i.isdir(), i.isdir() or i.isreg() and not i.issparse()) for i in items):
            return report, failures
        if path.name != f'{root}.tar.gz' or {i.name.split('/')[0] for i in items} != {root}:
            return report, [f'expected {root}.tar.gz with everything in {root}/']
        files = {i.name.removeprefix(root + '/'): i for i in items if i.isreg()}
        report['files'] = len(files)
        read = {name: reader.read() for name, item in files.items() if (reader := archive.extractfile(item)) is not None}
    metadata = email.parser.Parser().parsestr(read.get('PKG-INFO', b'').decode())
    if (metadata['Name'], metadata['Version']) != (NAME, version):
        failures.append(f'PKG-INFO names {metadata["Name"]} {metadata["Version"]}, expected {NAME} {version}')
    needed = {source.relative_to(ROOT).as_posix() for source in package_files().values()} | {'pyproject.toml', 'setup.py', 'LICENSE', 'README.md'}
    needed |= {source.relative_to(ROOT).as_posix() for source in (ROOT / 'native').rglob('*')
               if source.suffix in ('.cpp', '.h', '.hpp', '.map', '.py')}
    if missing := sorted(needed - files.keys()):
        failures.append(f'files are missing: {missing}')
    own = sorted(name for name in files if not GENERATED.fullmatch(name))
    if extra := [name for name in own if not (ROOT / name).is_file() or read[name][:4] == b'\x7fELF']:
        failures.append(f'files do not belong in the source archive: {extra}')
    if changed := [name for name in own if (ROOT / name).is_file() and read[name] != (ROOT / name).read_bytes()]:
        failures.append(f'files differ from the source: {changed}')
    if programs := sorted(name for name, item in files.items() if item.mode & 0o111 and not os.access(ROOT / name, os.X_OK)):
        failures.append(f'files must not be executable: {programs}')
    return report, failures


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
                soname=next(iter(re.findall(r'\(SONAME\)\s+Library soname: \[([^\]]+)\]', dynamic)), None),
                runpath=re.findall(r'\((?:RPATH|RUNPATH)\).*\[([^\]]*)\]', dynamic), exported=exported)
    return facts


def abi_version(path, function='pb_abi_version'):
    reported = getattr(ctypes.CDLL(str(path)), function)
    reported.restype = ctypes.c_uint32
    return int(reported())


def inspect(wheel, allow_linux_tag):
    failures: list[str] = []
    report: dict[str, Any] = dict(wheel=wheel.name, sha256=hashlib.sha256(wheel.read_bytes()).hexdigest())
    with zipfile.ZipFile(wheel) as archive:
        if failures := unsafe_members(wheel_members(archive)):
            return report, failures
        names = [item.filename for item in archive.infolist() if not item.is_dir()]
        found = [n for n in names if n.endswith('.dist-info/WHEEL')]
        if len(found) != 1 or found[0].replace('/WHEEL', '/METADATA') not in names:
            return report, [f'expected one .dist-info with WHEEL and METADATA, found {found}']
        info = found[0]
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
        if tags and not wheel.name.endswith(f'-{tags[0]}.whl'):
            failures.append(f'the wheel {wheel.name} has the tag {tags[0]}')
        failures += check_contents(archive, wheel, report)
        platform_tag = tags[0].split('-')[-1] if tags else ''
        if platform_tag == 'any':
            extra = [n for n in names if n == f'pulsebridge/{PROGRAM}' or n.startswith('pulsebridge/include/')]
            if libraries or extra:
                failures.append(f'a pure wheel carries native code: {libraries + extra}')
            return report, failures
        required = sorted(f'pulsebridge/{name}' for name in LIBRARIES)
        if sorted(libraries) != required:
            return report, failures + [f'a platform wheel must carry exactly {required}, found {libraries}']
        report['native_libraries'] = {}
        for name, contract in LIBRARIES.items():
            failures += check_library(archive, name, contract, platform_tag, allow_linux_tag, report)
        if (soname := report['native_libraries'][RUNTIME]['soname']) != RUNTIME:
            failures.append(f'the runtime library names itself {soname}: programs would record the path they were linked with')
        failures += check_program(archive, platform_tag, allow_linux_tag, report)
        headers = {n.removeprefix('pulsebridge/include/') for n in names if n.startswith('pulsebridge/include/')}
        if headers != set(HEADERS):
            failures.append(f'headers {sorted(headers)}, expected {sorted(HEADERS)}')
        failures += [f'{name} differs from native/{name}' for name in sorted(headers & set(HEADERS))
                     if archive.read(f'pulsebridge/include/{name}') != (ROOT / 'native' / name).read_bytes()]
    return report, failures


def portability(facts, platform_tag, allow_linux_tag):
    """What the platform tag promises about one ELF file."""
    failures: list[str] = []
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
    if facts['runpath']:
        failures.append(f'searches for libraries in {facts["runpath"]}')
    if extra := sorted(set(facts['needed']) - SYSTEM_LIBRARIES):
        failures.append(f'needs libraries outside the C library: {extra}')
    return failures, arch is not None and arch.group(1) == platform.machine()


def check_program(archive, platform_tag, allow_linux_tag, report):
    name = f'pulsebridge/{PROGRAM}'
    if name not in archive.namelist():
        return [f'a platform wheel must carry {name}']
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp, PROGRAM)
        path.write_bytes(archive.read(name))
        facts = report['program'] = library_facts(path)
        failures, runs_here = portability(facts, platform_tag, allow_linux_tag)
        if archive.getinfo(name).external_attr >> 16 & 0o111 != 0o111:
            failures.append('is not executable')
        if runs_here:
            path.chmod(0o755)
            shown = subprocess.run([str(path), 'version', '--json'], capture_output=True, text=True, timeout=30, env={})
            facts['version'] = json.loads(shown.stdout) if shown.returncode == 0 else None
            if facts['version'] is None or facts['version']['software_version'] != report['version']:
                failures.append(f'reports {facts["version"]}, expected version {report["version"]}')
    return [f'{PROGRAM}: {failure}' for failure in failures]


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
            found, runs_here = portability(facts, platform_tag, allow_linux_tag)
            failures += found
            expected = expected_exports(contract['header'])
            if facts['exported'] != expected:
                failures.append(f'exports {facts["exported"]}, expected {expected}')
            if contract['abi_function'] not in facts['exported']:
                failures.append(f'does not export {contract["abi_function"]}, so its ABI version is unknown')
            elif runs_here:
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
    return report, failures + session_runtime(engine, report)


def session_runtime(engine, report):
    """The native session engine and the program: both work, or both are refused."""
    from pulsebridge import Client, ClientConfig, ConfigurationError  # pyright: ignore[reportMissingImports]
    from pulsebridge import native_sdk  # pyright: ignore[reportMissingImports]
    config, failures = ClientConfig(backend='simulator', profile='fast'), []
    with Client(config) as client:  # The default is Python in both packages.
        report['default_session_engine'] = client.engine
    if client.engine != 'python':
        failures.append(f'the default session engine is {client.engine}, expected python')
    try:
        with Client(config, engine='native') as client:
            samples = client.read_samples(100, 10, min_count=100)
        report['native_session_samples'] = len(samples)
    except ConfigurationError as error:
        report['native_session_refused'] = str(error)
    if ('native_session_samples' in report) != (engine == 'native'):
        failures.append(f'engine="native": {report.get("native_session_refused", "accepted by a pure package")}')
    try:
        program = native_sdk.paths()['program']
        done = subprocess.run([str(program), 'demo', '--events', '3', '--json'], capture_output=True, text=True, timeout=60, env={})
        report['program_samples'] = done.stdout.count('"kind":"sample"')
        if done.returncode or report['program_samples'] != 3:
            failures.append(f'{PROGRAM} failed ({done.returncode}): {done.stderr[-2000:]}')
    except native_sdk.EngineUnavailable as error:
        report['program_refused'] = str(error)
    if ('program_samples' in report) != (engine == 'native'):
        failures.append(f'{PROGRAM}: {report.get("program_refused", "present in a pure package")}')
    return failures


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    one = commands.add_parser('inspect')
    one.add_argument('file', type=Path)
    one.add_argument('--allow-linux-tag', action='store_true', help='accept a non-portable linux_* tag (development only)')
    two = commands.add_parser('installed')
    two.add_argument('--engine', choices=('native', 'python'), required=True)
    for command in (one, two):
        command.add_argument('--out', type=Path, help='also write the JSON result here')
    args = parser.parse_args()
    if args.command == 'installed':
        report, failures = installed(args.engine)
    else:
        report, failures = inspect_source(args.file) if args.file.name.endswith('.tar.gz') else inspect(args.file, args.allow_linux_tag)
    result = dict(report, command=args.command, passed=not failures, failures=failures)
    text = json.dumps(result, indent=2, sort_keys=True)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + '\n')
    print(text)
    return 0 if not failures else 1


if __name__ == '__main__':
    sys.exit(main())
