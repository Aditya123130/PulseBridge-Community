"""tools/wheel_check.py on synthetic wheels around a freshly built engine library."""
import importlib.util
import io
from pathlib import Path
import platform
import shutil
import stat
import sys
import tarfile
import tempfile
import unittest
import warnings
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import capture_native_fixture as fixture  # noqa: E402
import runtime_native_fixture as runtime_fixture  # noqa: E402

spec = importlib.util.spec_from_file_location('wheel_check', ROOT / 'tools/wheel_check.py')
assert spec is not None and spec.loader is not None
wheel_check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wheel_check)
VERSION = wheel_check.source_value('pi/version.py', r'^__version__ = "([^"]+)"$')


def member(name, data=b'', mode=0o644, kind=stat.S_IFREG):
    item = zipfile.ZipInfo(name)
    item.external_attr = (kind | mode) << 16
    return item, data.encode() if isinstance(data, str) else data


class WheelCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if shutil.which('readelf') is None or platform.machine() not in wheel_check.MACHINES:
            raise unittest.SkipTest('needs readelf on x86_64 or aarch64 Linux')
        cls.library = fixture.library_path()
        cls.dataplane = fixture.dataplane_path()
        cls.runtime, cls.program = map(Path, runtime_fixture.runtime_paths())
        cls.facts = wheel_check.library_facts(cls.library)
        cls.temp = tempfile.TemporaryDirectory()

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def wheel(self, tag, *, library=True, version=VERSION, dataplane=None, program=None, mode=0o755, headers=None, change=None):
        """A complete wheel. change may alter its members: a list of (ZipInfo, data), RECORD last."""
        path = Path(self.temp.name, f'pulsebridge_community-{version}-{tag}.whl')
        info = f'pulsebridge_community-{version}.dist-info'
        members = [member(name, source.read_bytes()) for name, source in wheel_check.package_files().items()]
        if library:
            members.append(member('pulsebridge/' + wheel_check.LIBRARY, self.library.read_bytes(), 0o755))
            if dataplane is not False:
                members.append(member('pulsebridge/' + wheel_check.DATAPLANE, (dataplane or self.dataplane).read_bytes(), 0o755))
            members.append(member('pulsebridge/' + self.runtime.name, self.runtime.read_bytes(), 0o755))
            if program is not False:
                members.append(member('pulsebridge/' + wheel_check.PROGRAM, Path(program or self.program).read_bytes(), mode))
            for name in wheel_check.HEADERS:
                text = (ROOT / 'native' / name).read_text()
                members.append(member('pulsebridge/include/' + name, (headers or {}).get(name, text)))
        members += [
            member(f'{info}/WHEEL', f'Wheel-Version: 1.0\nRoot-Is-Purelib: {"false" if library else "true"}\nTag: {tag}\n'),
            member(f'{info}/METADATA', f'Metadata-Version: 2.4\nName: pulsebridge-community\nVersion: {version}\n'),
            member(f'{info}/entry_points.txt', '[console_scripts]\npulsebridge = pulsebridge.cli:main\n'),
            member(f'{info}/top_level.txt', 'pulsebridge\n'), member(f'{info}/licenses/LICENSE', (ROOT / 'LICENSE').read_bytes())]
        record = [','.join(wheel_check.record_row(item.filename, data)) for item, data in members]
        members.append(member(f'{info}/RECORD', '\n'.join([*record, f'{info}/RECORD,,']) + '\n'))
        if change is not None:
            change(members)
        with warnings.catch_warnings(), zipfile.ZipFile(path, 'w') as archive:
            warnings.simplefilter('ignore')  # A duplicate name, on purpose.
            for item, data in members:
                archive.writestr(item, data)
        return path

    def check(self, tag, **options):
        allow = options.pop('allow_linux_tag', False)
        return wheel_check.inspect(self.wheel(tag, **options), allow)

    def test_the_built_library_is_what_the_check_expects(self):
        self.assertEqual(self.facts['exported'], wheel_check.expected_exports())
        # The eight V8.4 functions plus V8.5's additive ones; ABI version unchanged.
        self.assertEqual(len(self.facts['exported']), 13)
        self.assertLessEqual({'pb_engine_set_wake', 'pb_engine_wake_stats', 'pb_engine_set_timing', 'pb_engine_stage_stats',
                              'pb_engine_progress'}, set(self.facts['exported']))
        self.assertFalse(set(self.facts['needed']) - wheel_check.SYSTEM_LIBRARIES, self.facts['needed'])
        self.assertNotIn('libstdc++.so.6', self.facts['needed'])
        self.assertEqual(wheel_check.abi_version(self.library), 2)

    def test_pure_wheel(self):
        self.assertEqual(self.check('py3-none-any', library=False)[1], [])
        self.assertIn('a pure wheel carries native code', self.check('py3-none-any')[1][0])

    def test_platform_wheel_needs_a_glibc_floor(self):
        machine = platform.machine()
        self.assertIn('names no portable glibc floor', self.check(f'py3-none-linux_{machine}')[1][0])
        report, failures = self.check(f'py3-none-linux_{machine}', allow_linux_tag=True)
        self.assertEqual(failures, [])
        self.assertEqual(report['library']['abi_version'], 2)

    def test_manylinux_tag_must_cover_the_library(self):
        # The tag must cover the newer glibc of the two libraries the wheel carries.
        floors = [tuple(map(int, facts['glibc_max'].split('.')))
                  for facts in map(wheel_check.library_facts, (self.library, self.dataplane, self.runtime, self.program))
                  if facts['glibc_max']]
        major, minor = max(floors)
        machine = platform.machine()
        self.assertEqual(self.check(f'py3-none-manylinux_{major}_{minor}_{machine}')[1], [])
        failures = self.check(f'py3-none-manylinux_{major}_{minor - 1}_{machine}')[1]
        self.assertEqual(len(failures), sum(floor == (major, minor) for floor in floors))
        self.assertTrue(all(f'promises glibc {major}.{minor - 1}' in failure for failure in failures), failures)

    def test_architecture_and_version_must_match(self):
        other = 'aarch64' if platform.machine() == 'x86_64' else 'x86_64'
        self.assertIn('does not match the library machine', self.check(f'py3-none-manylinux_2_99_{other}')[1][0])
        failures = self.check(f'py3-none-manylinux_2_99_{platform.machine()}', version='0.0.1')[1]
        self.assertEqual(failures[0], f'version 0.0.1 differs from pi/version.py {VERSION}')
        self.assertRegex(failures[1], '^pulsebridge-runtime: reports .*, expected version 0.0.1$')
        self.assertEqual(len(failures), 2)

    def test_a_platform_wheel_without_its_library_is_refused(self):
        failures = self.check(f'py3-none-manylinux_2_99_{platform.machine()}', library=False)[1]
        self.assertIn('must carry exactly', failures[0])

    def test_a_platform_wheel_carries_the_data_plane_with_its_own_contract(self):
        tag = f'py3-none-manylinux_2_99_{platform.machine()}'
        failures = self.check(tag, dataplane=False)[1]
        self.assertIn('must carry exactly', failures[0])
        self.assertIn(wheel_check.DATAPLANE, failures[0])
        report, failures = self.check(tag)
        self.assertEqual(failures, [])
        facts = report['native_libraries'][wheel_check.DATAPLANE]
        self.assertEqual(facts['abi_version'], 1)
        self.assertEqual(facts['exported'], wheel_check.expected_exports('native/pb_dataplane.h'))
        self.assertFalse(set(facts['needed']) - wheel_check.SYSTEM_LIBRARIES, facts['needed'])
        self.assertIs(report['library'], report['native_libraries'][wheel_check.LIBRARY])
        # The capture engine in the data plane slot breaks the data plane contract, and says which library.
        failures = self.check(tag, dataplane=self.library)[1]
        self.assertTrue(failures)
        self.assertTrue(all(f.startswith(wheel_check.DATAPLANE + ': ') for f in failures), failures)

    def test_a_platform_wheel_carries_the_session_runtime(self):
        tag = f'py3-none-manylinux_2_99_{platform.machine()}'
        report, failures = self.check(tag)
        self.assertEqual(failures, [])
        facts = report['native_libraries'][self.runtime.name]
        self.assertEqual((facts['abi_version'], facts['exported']), (1, wheel_check.expected_exports('native/pb_runtime.h')))
        self.assertEqual(report['program']['version']['software_version'], VERSION)
        name = wheel_check.PROGRAM
        for options, message in ((dict(program=False), f'must carry pulsebridge/{name}'),
                                 (dict(mode=0o644), f'{name}: is not executable'),
                                 (dict(program=Path('/bin/false')), f'{name}: '),
                                 (dict(headers={'pulsebridge.hpp': '// other'}), 'pulsebridge.hpp differs from native/pulsebridge.hpp')):
            with self.subTest(**options):
                failures = self.check(tag, **options)[1]
                self.assertTrue(failures)
                self.assertIn(message, failures[-1])

    def changed(self, change):
        return self.check(f'py3-none-manylinux_2_99_{platform.machine()}', change=change)

    def test_directories_that_hold_files_are_accepted(self):
        # auditwheel writes them; the published check took one for a header without a name.
        def directories(members):
            for name, mode, kind in (('pulsebridge/', 0o755, stat.S_IFDIR), ('pulsebridge/include/', 0o600, 0),
                                     ('pulsebridge/static/', 0o755, stat.S_IFDIR)):
                members.insert(0, member(name, mode=mode, kind=kind))
        self.assertEqual(self.changed(directories)[1], [])

    def test_unsafe_members_are_refused_before_anything_is_run(self):
        header = 'pulsebridge/include/pulsebridge.hpp'
        hard_link = member('pulsebridge/more.py')
        hard_link[0].extra = b'\x0d\x00\x10\x00' + bytes(12) + b'link'
        cases = {
            'parent directory': (member('../outside.py'), 'not a plain relative path'),
            'parent in the middle': (member('pulsebridge/../../outside.py'), 'not a plain relative path'),
            'parent directory entry': (member('pulsebridge/../', kind=stat.S_IFDIR), 'not a plain relative path'),
            'absolute': (member('/etc/outside'), 'not a plain relative path'),
            'drive': (member('C:/outside'), 'not a plain relative path'),
            'backslash': (member('pulsebridge\\..\\outside'), 'not a plain relative path'),
            'symbolic link': (member('pulsebridge/link.py', '/etc/passwd', 0o777, stat.S_IFLNK), 'is a link or a special file'),
            'hard link': (hard_link, 'is a link or a special file'),
            'device': (member('pulsebridge/device', kind=stat.S_IFCHR), 'is a link or a special file'),
            'pipe': (member('pulsebridge/pipe', kind=stat.S_IFIFO), 'is a link or a special file'),
            'link named like a directory': (member('pulsebridge/include/', kind=stat.S_IFLNK), 'is a link or a special file'),
            'directory with content': (member('pulsebridge/include/', 'payload', kind=stat.S_IFDIR), 'is a link or a special file'),
            'twice': (member(header, '// other'), 'is there twice'),
            'twice but for case': (member('pulsebridge/CLI.py'), 'is there twice'),
            'file and directory': (member('pulsebridge/cli.py/more.py'), "'pulsebridge/cli.py' is a file and a directory"),
            'file and directory entry': (member('pulsebridge/cli.py/', kind=stat.S_IFDIR), 'is there twice'),
            'empty directory': (member('pulsebridge/other/', kind=stat.S_IFDIR), "the directory 'pulsebridge/other' is empty"),
        }
        for name, (extra, message) in cases.items():
            with self.subTest(name):
                report, failures = self.changed(lambda members: members.append(extra))
                self.assertEqual(len(failures), 1, failures)
                self.assertIn(message, failures[0])
                self.assertNotIn('native_libraries', report)  # Nothing was loaded.

    def test_a_name_that_python_would_shorten_is_refused(self):
        # zipfile cuts a name at a zero byte: the shown name is harmless, the stored one is not.
        path = self.wheel('py3-none-any', library=False, change=lambda members: members.append(member('pulsebridge/zero_byte.py')))
        path.write_bytes(path.read_bytes().replace(b'zero_byte.py', b'zero\x00byte.py'))
        self.assertIn('not a plain relative path', wheel_check.inspect(path, False)[1][0])

    def test_the_contents_must_be_the_package(self):
        info = f'pulsebridge_community-{VERSION}.dist-info/'

        def replace(name, data=None, mode=0o644):
            def change(members):
                index = next(i for i, (item, _) in enumerate(members) if item.filename == name)
                members[index] = member(name, members[index][1] if data is None else data, mode)
            return change

        def without(name):
            return lambda members: members.remove(next(m for m in members if m[0].filename == name))
        cases = {
            'missing module': (without('pulsebridge/capture.py'), 'files are missing: '),
            'missing page': (without('pulsebridge/static/app.js'), 'files are missing: '),
            'missing license': (without(info + 'licenses/LICENSE'), 'files are missing: '),
            'missing record': (without(info + 'RECORD'), 'files are missing: '),
            'missing header': (without('pulsebridge/include/pb_runtime.h'), 'headers '),
            'no metadata': (without(info + 'METADATA'), 'expected one .dist-info'),
            'second metadata': (lambda m: m.append(member('other-1.dist-info/WHEEL')), 'expected one .dist-info'),
            'changed module': (replace('pulsebridge/cli.py', 'import os\n'), "files differ from the source: ['pulsebridge/cli.py']"),
            'program': (lambda m: m.append(member('pulsebridge/tool', b'\x7fELF', 0o755)), "files do not belong in the package: ['pulsebridge/tool']"),
            'module': (lambda m: m.append(member('sitecustomize.py')), "files do not belong in the package: ['sitecustomize.py']"),
            'install script': (lambda m: m.append(member(f'pulsebridge_community-{VERSION}.data/scripts/x')), 'files do not belong'),
            'extra header': (lambda m: m.append(member('pulsebridge/include/other.h')), 'files do not belong'),
            'executable module': (replace('pulsebridge/cli.py', mode=0o755), "files must not be executable: ['pulsebridge/cli.py']"),
            'other command': (replace(info + 'entry_points.txt', '[console_scripts]\npulsebridge = other:main\n'), 'entry_points.txt'),
            'second command': (replace(info + 'entry_points.txt', '[console_scripts]\npulsebridge = pulsebridge.cli:main\npip = x:y\n'), 'entry_points.txt'),
            'other package': (replace(info + 'top_level.txt', 'pulsebridge\nos\n'), 'top_level.txt'),
            'record': (replace(info + 'RECORD', f'{info}RECORD,,\n'), 'RECORD does not name every file'),
            'other name': (replace(info + 'METADATA', f'Name: other\nVersion: {VERSION}\n'), 'names itself other'),
            'other tag': (replace(info + 'WHEEL', 'Root-Is-Purelib: true\nTag: py3-none-any\n'), 'has the tag py3-none-any'),
        }
        for name, (change, message) in cases.items():
            with self.subTest(name):
                failures = self.changed(change)[1]
                self.assertTrue(any(failure.startswith(message) or message in failure for failure in failures), failures)

    def source_archive(self, change=None):
        """A complete source archive; change may alter its files, a dict of path: (TarInfo, data)."""
        root = f'pulsebridge_community-{VERSION}'
        names = [path.relative_to(ROOT).as_posix() for path in wheel_check.package_files().values()]
        names += [path.relative_to(ROOT).as_posix() for path in (ROOT / 'native').rglob('*')
                  if path.suffix in ('.cpp', '.h', '.hpp', '.map', '.py')]
        files = {}

        def add(name, data=b'', kind=tarfile.REGTYPE, mode=0o644, target='', path=None):
            item = tarfile.TarInfo(path or f'{root}/{name}')
            item.size, item.type, item.mode, item.linkname = len(data), kind, mode, target
            files[name] = item, data
        for name in (*names, 'pyproject.toml', 'setup.py', 'LICENSE', 'README.md'):
            add(name, (ROOT / name).read_bytes())
        add('PKG-INFO', f'Metadata-Version: 2.4\nName: pulsebridge-community\nVersion: {VERSION}\n'.encode())
        add('native', kind=tarfile.DIRTYPE, mode=0o755)
        if change is not None:
            change(add, files)
        path = Path(self.temp.name, f'{root}.tar.gz')
        with tarfile.open(path, 'w:gz') as archive:
            for item, data in files.values():
                archive.addfile(item, io.BytesIO(data))
        return wheel_check.inspect_source(path)[1]

    def test_source_archive(self):
        self.assertEqual(self.source_archive(), [])
        cases = {
            'hard link': (lambda add, _: add('link', kind=tarfile.LNKTYPE, target='setup.py'), 'is a link or a special file'),
            'symbolic link': (lambda add, _: add('link', kind=tarfile.SYMTYPE, target='/etc'), 'is a link or a special file'),
            'device': (lambda add, _: add('device', kind=tarfile.CHRTYPE), 'is a link or a special file'),
            'parent': (lambda add, _: add('x', path='../x'), 'not a plain relative path'),
            'absolute': (lambda add, _: add('x', path='/x'), 'not a plain relative path'),
            'other root': (lambda add, _: add('x', path='other/x'), 'with everything in'),
            'twice': (lambda add, files: add('again', path=files['setup.py'][0].name), 'is there twice'),
            'changed': (lambda add, _: add('setup.py', b'import os'), "files differ from the source: ['setup.py']"),
            'missing': (lambda _, files: files.pop('native/build.py'), "files are missing: ['native/build.py']"),
            'unknown': (lambda add, _: add('payload.sh'), "files do not belong in the source archive: ['payload.sh']"),
            'executable': (lambda add, _: add('setup.py', (ROOT / 'setup.py').read_bytes(), mode=0o755), 'must not be executable'),
            'metadata': (lambda add, _: add('PKG-INFO', b'Name: other\n'), 'PKG-INFO names other'),
        }
        for name, (change, message) in cases.items():
            with self.subTest(name):
                failures = self.source_archive(change)
                self.assertEqual(len(failures), 1, failures)
                self.assertIn(message, failures[0])


if __name__ == '__main__':
    unittest.main()
