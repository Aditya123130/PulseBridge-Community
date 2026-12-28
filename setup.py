"""Adds an explicitly requested native build; everything else is in pyproject.toml.

By default this produces the pure Python package and needs no compiler. With
PULSEBRIDGE_BUILD_NATIVE=1 it also compiles the native libraries (the capture
engine, the data plane and the session runtime with its program and headers) into a
platform wheel. A requested native build that
fails stops the build, so a wheel never silently lacks what was asked for.
"""
import importlib.util
import os
from pathlib import Path

from setuptools import Distribution, setup
from setuptools.command.bdist_wheel import bdist_wheel
from setuptools.command.build_py import build_py

choice = os.environ.get('PULSEBRIDGE_BUILD_NATIVE', '0')
if choice not in ('0', '1'):
    raise SystemExit('PULSEBRIDGE_BUILD_NATIVE must be 0 or 1')
options = {}

if choice == '1':
    class NativeDistribution(Distribution):
        def has_ext_modules(self):
            return True

    class NativeBuild(build_py):
        def run(self):
            super().run()
            path = Path(__file__).resolve().parent / 'native/build.py'
            spec = importlib.util.spec_from_file_location('pulsebridge_native_build', path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            module.build_package(Path(self.build_lib) / 'pulsebridge')

    class NativeWheel(bdist_wheel):
        def get_tag(self):
            # The library uses no Python API, so one wheel serves every version.
            return 'py3', 'none', super().get_tag()[2]

    options = dict(distclass=NativeDistribution, cmdclass={'build_py': NativeBuild, 'bdist_wheel': NativeWheel})

setup(**options)
