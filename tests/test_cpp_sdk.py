"""The installed C++ SDK (V8.5 A6): built and used from outside the checkout, without Python."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from pi import CaptureReader, __version__
from tests.runtime_native_fixture import ROOT, builder, c_compiler

LINUX = sys.platform.startswith('linux') and shutil.which(builder().compiler()[0]) is not None
STRICT = ['-std=c++20', '-O1', '-Wall', '-Wextra', '-Wpedantic', '-Wshadow', '-Wconversion', '-Wsign-conversion',
          '-Wold-style-cast', '-Werror', '-pthread']
EXAMPLES = sorted(path.stem for path in (ROOT / 'examples/cpp').glob('*.cpp'))
if os.environ.get('PB_TEST_REQUIRE_NATIVE') and not LINUX:
    raise RuntimeError('PB_TEST_REQUIRE_NATIVE is set, but there is no compiler')


@unittest.skipUnless(LINUX, 'the native runtime needs Linux and a C++20 compiler')
class InstalledSDKTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory(prefix='pulsebridge-cpp-sdk-')
        cls.addClassCleanup(temporary.cleanup)
        cls.directory = Path(temporary.name)
        cls.files = [path.relative_to(cls.directory / 'built') for path in builder().build_sdk(cls.directory / 'built')]
        cls.sdk = (cls.directory / 'built').rename(cls.directory / 'moved sdk')  # It does not know where it was built.
        sources = {name: cls.directory / f'{name}.cpp' for name in EXAMPLES}
        for name, path in sources.items():
            shutil.copyfile(ROOT / 'examples/cpp' / path.name, path)
        sources['sdk_check'] = shutil.copyfile(ROOT / 'tests/native/sdk_check.cpp', cls.directory / 'sdk_check.cpp')
        with ThreadPoolExecutor(4) as pool:
            cls.built = dict(zip(sources, pool.map(cls.compile, sources.values())))

    @classmethod
    def compile(cls, source):
        done = subprocess.run([*builder().compiler(), *STRICT, str(source), f'-I{cls.sdk / "include"}', f'-L{cls.sdk / "lib"}',
                               '-lpulsebridge_runtime', f'-Wl,-rpath,{cls.sdk / "lib"}', '-o', str(source.with_suffix(''))],
                              cwd=cls.directory, capture_output=True, text=True)
        return done.stderr if done.returncode else source.with_suffix('')

    def run_program(self, name, *arguments):
        program = self.built[name]
        self.assertIsInstance(program, Path, program)
        done = subprocess.run([program, *map(str, arguments)], cwd=self.directory, env={}, capture_output=True, text=True,
                              timeout=60)
        self.assertEqual((done.returncode, done.stderr), (0, ''), done.stdout)
        return done.stdout

    def test_what_is_installed(self):
        self.assertEqual({path.as_posix() for path in self.files}, {
            'bin/pulsebridge-runtime', 'lib/libpulsebridge_runtime.so', 'lib/pkgconfig/pulsebridge-runtime.pc',
            'include/pb_capture.h', 'include/pb_runtime.h', 'include/pulsebridge.hpp',
            'share/licenses/pulsebridge/LICENSE'})
        self.assertEqual({path.relative_to(self.sdk) for path in self.sdk.rglob('*') if path.is_file()}, set(self.files))
        for path in self.files:
            data = (self.sdk / path).read_bytes()
            for private in (str(ROOT), str(self.directory), str(Path.home())):
                self.assertNotIn(private.encode(), data, path)
        package = (self.sdk / 'lib/pkgconfig/pulsebridge-runtime.pc').read_text()
        self.assertIn(f'\nVersion: {__version__}\n', package)
        done = subprocess.run([self.sdk / 'bin/pulsebridge-runtime', 'version', '--json'], env={}, capture_output=True, text=True)
        self.assertEqual(json.loads(done.stdout)['software_version'], __version__)

    def test_a_new_build_leaves_running_programs_alone(self):
        """Written over in place, a library that is in use would crash its programs."""
        module, sdk, version = builder(), self.directory / 'rebuilt', iter(('old', 'new'))

        def build(scratch, **_):  # Stands in for the compiler.
            text, files = next(version), [Path(scratch) / name for name in (module.RUNTIME, module.PROGRAM)]
            for file in files:
                file.write_text(text)
            return files
        with patch.object(module, 'build_runtime', build):
            installed = module.build_sdk(sdk)[:2]
            with installed[0].open() as library, installed[1].open() as program:
                module.build_sdk(sdk)
                self.assertEqual([library.read(), program.read()], ['old', 'old'])
        self.assertEqual([path.read_text() for path in installed], ['new', 'new'])
        self.assertEqual(list(sdk.rglob('.*')), [])

    @unittest.skipUnless(shutil.which('pkg-config'), 'pkg-config is not installed')
    def test_pkg_config_finds_the_moved_sdk(self):
        environment = dict(os.environ, PKG_CONFIG_PATH=str(self.sdk / 'lib/pkgconfig'))
        flags = subprocess.run(['pkg-config', '--cflags', '--libs', 'pulsebridge-runtime'], env=environment,
                               capture_output=True, text=True, check=True).stdout
        output = self.directory / 'pkg-config-program'
        subprocess.run([*builder().compiler(), '-std=c++20', str(ROOT / 'examples/cpp/software_device.cpp'), *shlex.split(flags),
                        '-o', str(output)], check=True)
        done = subprocess.run([output], env=dict(LD_LIBRARY_PATH=str(self.sdk / 'lib')), capture_output=True, text=True)
        self.assertEqual((done.returncode, len(done.stdout.splitlines())), (0, 10))

    def test_the_c_header_is_enough_for_a_c_program(self):
        source = self.directory / 'host.c'
        source.write_text('#include <pb_runtime.h>\nint main(void) { return pb_rt_abi_version() != PB_RT_ABI_VERSION; }\n')
        subprocess.run([*c_compiler(), '-std=c11', '-Wall', '-Wextra', '-Wpedantic', '-Werror', str(source),
                        f'-I{self.sdk / "include"}', f'-L{self.sdk / "lib"}', '-lpulsebridge_runtime',
                        f'-Wl,-rpath,{self.sdk / "lib"}', '-o', str(source.with_suffix(''))], check=True)
        self.assertEqual(subprocess.run([source.with_suffix('')], env={}).returncode, 0)

    def test_the_contract_of_the_header(self):
        work = self.directory / 'work'
        work.mkdir()
        self.assertEqual(self.run_program('sdk_check', work), 'ok\n')
        for name in ('two', 'a', 'b'):
            self.assertTrue(CaptureReader(work / name).verify().complete, name)

    def test_programs_need_no_python(self):
        for name, program in self.built.items():
            self.assertIsInstance(program, Path, program)
            linked = subprocess.run(['ldd', str(program)], capture_output=True, text=True, check=True).stdout
            self.assertIn('libpulsebridge_runtime.so', linked, name)
            self.assertNotRegex(linked, r'(?i)python|not found', name)

    def test_every_example_is_tested(self):
        source = Path(__file__).read_text(encoding='utf-8')
        self.assertEqual(len(EXAMPLES), 7)
        for name in EXAMPLES:
            self.assertIn(f"run_program('{name}'", source)

    def test_live_session_example(self):
        self.assertRegex(self.run_program('live_session'), r'^(1\d|2[01]) samples\n$')  # Every 50 ms for a second.

    def test_software_device_example(self):
        self.assertRegex(self.run_program('software_device'), r'^1 \w+ [+-][\d.]+ %\n(?:\d+ \w+ [+-][\d.]+ %\n){9}$')

    def test_bulk_read_example(self):
        match = re.fullmatch(r'(\d+) samples in (\d+) reads, (\d+) dropped\n', self.run_program('bulk_read'))
        self.assertIsNotNone(match)
        samples, reads, dropped = map(int, match.groups())
        self.assertEqual(samples + dropped, 20000)
        self.assertLess(reads, samples / 8)

    def test_recording_example(self):
        path = self.directory / 'recording.jsonl'
        records = int(re.fullmatch(r'complete: (\d+) records\n', self.run_program('recording', path)).group(1))
        report = CaptureReader(path).verify()
        self.assertTrue(report.complete and report.integrity_verified)
        self.assertEqual(report.records, records)

    def test_statistics_example(self):
        out = self.run_program('statistics')
        self.assertIn('requests 200, replies 200, timeouts 0\n', out)
        self.assertRegex(out, r'exchange: mean \d+ ns, longest \d+ ns\n')
        self.assertRegex(out, r'event 1 created\n(.*\n)*event \d+ terminal\n$')

    def test_cancellation_example(self):
        self.assertEqual(self.run_program('cancellation'), 'cancelled after 1 sample(s)\n')

    def test_error_handling_example(self):
        lines = self.run_program('error_handling').splitlines()
        self.assertEqual([lines[1], lines[3]], ['without an exception: open_failed', 'ended: link_lost'])
        self.assertRegex(lines[0], r'^start failed: open_failed.*\(system error 2, reason 6\)$')
        self.assertRegex(lines[2], '^refused: invalid session configuration')


if __name__ == '__main__':
    unittest.main()
