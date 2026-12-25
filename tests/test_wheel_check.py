"""tools/wheel_check.py on synthetic wheels around a freshly built engine library."""
import importlib.util
from pathlib import Path
import platform
import shutil
import sys
import tempfile
import unittest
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

    def wheel(self, tag, *, library=True, version=VERSION, dataplane=None, program=None, mode=0o755, headers=None):
        path = Path(self.temp.name, f'pulsebridge_community-{version}-{tag}.whl')
        info = f'pulsebridge_community-{version}.dist-info'
        with zipfile.ZipFile(path, 'w') as archive:
            archive.writestr('pulsebridge/__init__.py', '')
            if library:
                archive.write(self.library, 'pulsebridge/' + wheel_check.LIBRARY)
                if dataplane is not False:
                    archive.write(dataplane or self.dataplane, 'pulsebridge/' + wheel_check.DATAPLANE)
                archive.write(self.runtime, 'pulsebridge/' + self.runtime.name)
                if program is not False:
                    entry = zipfile.ZipInfo('pulsebridge/' + wheel_check.PROGRAM)
                    entry.external_attr = (0o100000 | mode) << 16
                    archive.writestr(entry, Path(program or self.program).read_bytes())
                for name in wheel_check.HEADERS:
                    text = (ROOT / 'native' / name).read_text()
                    archive.writestr('pulsebridge/include/' + name, (headers or {}).get(name, text))
            archive.writestr(f'{info}/WHEEL', f'Wheel-Version: 1.0\nRoot-Is-Purelib: {"false" if library else "true"}\nTag: {tag}\n')
            archive.writestr(f'{info}/METADATA', f'Metadata-Version: 2.4\nName: pulsebridge-community\nVersion: {version}\n')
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


if __name__ == '__main__':
    unittest.main()
