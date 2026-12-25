"""The default package stays pure Python; a native wheel is explicit and complete."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]

import capture_native_fixture as fixture  # noqa: E402

LIBRARY = 'pulsebridge/libpulsebridge_capture.so'


class CapturePackagingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix='pulsebridge-package-')
        cls.addClassCleanup(temp.cleanup)
        cls.directory = Path(temp.name)
        cls.source = cls.directory / 'source'
        ignore = shutil.ignore_patterns('.git', '.venv', 'build', 'dist', '*.egg-info', '__pycache__', 'prototypes')
        shutil.copytree(ROOT, cls.source, ignore=ignore)

    def build(self, kind, name, **env):
        output = self.directory / name
        result = subprocess.run([sys.executable, '-m', 'build', f'--{kind}', '--outdir', str(output)], cwd=self.source,
                                env={**os.environ, **env}, capture_output=True, text=True)
        return result, sorted(output.glob('*')) if output.exists() else []

    def install_and_report(self, wheel, name):
        target = self.directory / name
        subprocess.run([sys.executable, '-m', 'pip', 'install', '--no-deps', '--no-compile', '--target', str(target),
                        str(wheel)], check=True, capture_output=True)
        code = 'import json, pulsebridge; print(json.dumps([pulsebridge.__file__, pulsebridge.capture_engines()]))'
        environment = {key: value for key, value in os.environ.items() if key != 'PYTHONPATH'}
        result = subprocess.run([sys.executable, '-c', code], cwd=target, env=environment, check=True,
                                capture_output=True, text=True)
        file, report = json.loads(result.stdout)
        self.assertTrue(Path(file).is_relative_to(target))
        return report

    def test_default_wheel_is_pure_and_needs_no_compiler(self):
        # A stray development build must not leak into it either.
        stray = self.source / 'pi/libpulsebridge_capture.so'
        stray.write_bytes(b'stray')
        self.addCleanup(stray.unlink)
        result, files = self.build('wheel', 'pure', CXX='/nonexistent/compiler')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(files[0].name.endswith('-py3-none-any.whl'), files)
        with zipfile.ZipFile(files[0]) as archive:
            self.assertFalse([name for name in archive.namelist() if name.endswith('.so')])
        report = self.install_and_report(files[0], 'pure-installed')
        self.assertEqual((report['auto'], report['native_unavailable']), ('python', 'not_installed'))

    def test_native_wheel_is_tagged_loadable_and_reproducible(self):
        fixture.builder()
        contents = []
        for name in ('native-1', 'native-2'):
            result, files = self.build('wheel', name, PULSEBRIDGE_BUILD_NATIVE='1')
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('-py3-none-linux_', files[0].name)
            with zipfile.ZipFile(files[0]) as archive:
                # Everything native, and nothing else besides the Python files and Studio's page.
                native = sorted(n for n in archive.namelist() if not n.endswith('.py') and 'static/' not in n
                                and '.dist-info/' not in n)
                self.assertEqual(native, sorted(f'pulsebridge/{n}' for n in (
                    'libpulsebridge_capture.so', 'libpulsebridge_dataplane.so', 'libpulsebridge_runtime.so',
                    'pulsebridge-runtime', 'include/pb_capture.h', 'include/pb_runtime.h', 'include/pulsebridge.hpp')))
                contents.append([archive.read(n) for n in native])
                for data in contents[-1]:  # Nothing tells where it was built.
                    self.assertNotIn(str(self.directory).encode(), data)
                    self.assertNotIn(str(Path.home()).encode(), data)
                self.assertIn('Root-Is-Purelib: false', archive.read(
                    next(n for n in archive.namelist() if n.endswith('/WHEEL'))).decode())
        self.assertEqual(*contents)
        library = self.directory / 'exports.so'
        with zipfile.ZipFile(files[0]) as archive:
            library.write_bytes(archive.read(LIBRARY))
        listed = subprocess.run(['nm', '-D', '--defined-only', str(library)], check=True, capture_output=True, text=True)
        header = (ROOT / 'native/pb_capture.h').read_text()
        self.assertEqual({line.split()[-1] for line in listed.stdout.splitlines()},
                         set(re.findall(r'(pb_\w+)\([^;]*\) PB_NOEXCEPT;', header)))
        report = self.install_and_report(files[0], 'native-installed')
        self.assertEqual((report['auto'], report['native_unavailable']), ('native', None))
        checked = subprocess.run([sys.executable, str(ROOT / 'tools/wheel_check.py'), 'inspect', '--allow-linux-tag', str(files[0])],
                                 capture_output=True, text=True)
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        self.use_the_installed_sdk(self.directory / 'native-installed')
        # A pure wheel built afterwards in the same tree must still be pure.
        result, files = self.build('wheel', 'pure-after-native')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        with zipfile.ZipFile(files[0]) as archive:
            self.assertNotIn(LIBRARY, archive.namelist())

    def use_the_installed_sdk(self, target):
        """A C++ program built with nothing but the files of the wheel."""
        environment = {key: value for key, value in os.environ.items() if key != 'PYTHONPATH'}
        shown = subprocess.run([sys.executable, '-m', 'pulsebridge.native_sdk'], cwd=target, env=environment, check=True,
                               capture_output=True, text=True).stdout
        paths = {name: Path(path) for name, path in json.loads(shown).items()}
        self.assertTrue(all(path.is_relative_to(target) for path in paths.values()), paths)
        program = self.directory / 'software_device'
        subprocess.run([*fixture.builder().compiler(), '-std=c++20', str(ROOT / 'examples/cpp/software_device.cpp'),
                        f'-I{paths["include"]}', str(paths['library']), f'-Wl,-rpath,{paths["library"].parent}', '-o', str(program)],
                       check=True)
        self.assertEqual(len(subprocess.run([program], env={}, check=True, capture_output=True, text=True).stdout.splitlines()), 10)
        doctor = subprocess.run([paths['program'], 'doctor'], env={}, capture_output=True, text=True)
        self.assertEqual(doctor.returncode, 0, doctor.stdout)

    def test_requested_native_build_never_degrades_silently(self):
        fixture.builder()
        for name, env in (('broken', dict(PULSEBRIDGE_BUILD_NATIVE='1', CXX='false')),
                          ('missing', dict(PULSEBRIDGE_BUILD_NATIVE='1', CXX='/nonexistent/compiler')),
                          ('typo', dict(PULSEBRIDGE_BUILD_NATIVE='yes'))):
            with self.subTest(name=name):
                result, files = self.build('wheel', name, **env)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(files, [])

    def test_source_distribution_can_build_the_native_engine(self):
        result, files = self.build('sdist', 'source-dist')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        with tarfile.open(files[0]) as archive:
            names = {name.partition('/')[2] for name in archive.getnames()}
            archive.extractall(self.directory / 'unpacked', filter='data')
        expected = {str(path.relative_to(ROOT)) for folder in ('native', 'tests/native') for path in (ROOT / folder).rglob('*')
                    if path.is_file() and '__pycache__' not in path.parts and path.suffix != '.so'}
        self.assertLessEqual(expected | {'setup.py'}, names)
        self.assertFalse([name for name in names if name.endswith('.so')])
        module = fixture.builder()
        source = next((self.directory / 'unpacked').iterdir())
        built = self.directory / 'runtime'
        subprocess.run([sys.executable, 'native/build.py', '--runtime', '--out', str(built)], cwd=source, check=True,
                       capture_output=True)
        shown = subprocess.run([built / module.PROGRAM, '--version'], check=True, capture_output=True, text=True).stdout
        self.assertIn(re.search(r'__version__ = "(.+)"', (ROOT / 'pi/version.py').read_text())[1], shown)


if __name__ == '__main__':
    unittest.main()
