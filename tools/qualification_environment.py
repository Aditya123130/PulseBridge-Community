#!/usr/bin/env python3
"""Record the source identity and environment of a qualification job as JSON.

    python tools/qualification_environment.py --out evidence/environment.json [--expect-commit SHA]

Records:
  - the commit, tree, branch, and whether the checkout is clean;
  - the sha256 of every workflow file;
  - the OS, architecture, kernel, glibc, CPU count and memory;
  - Python and the installed distributions;
  - compiler, CMake, readelf and git versions;
  - the sha256 of the native engine library, when one is present.
From the environment it copies only the GitHub and runner variables listed in
CI_VARIABLES, so no token or secret can reach the evidence. With --expect-commit it
fails unless HEAD is that commit, so a job cannot qualify a different source than the
one requested.
"""
import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CI_VARIABLES = ('GITHUB_REPOSITORY', 'GITHUB_REF', 'GITHUB_SHA', 'GITHUB_WORKFLOW', 'GITHUB_WORKFLOW_REF',
                'GITHUB_WORKFLOW_SHA', 'GITHUB_RUN_ID', 'GITHUB_RUN_NUMBER', 'GITHUB_RUN_ATTEMPT', 'GITHUB_JOB',
                'GITHUB_EVENT_NAME', 'RUNNER_OS', 'RUNNER_ARCH', 'RUNNER_ENVIRONMENT', 'ImageOS', 'ImageVersion')
TOOLS = (('g++', '--version'), ('clang++', '--version'), ('gcc', '--version'), ('cmake', '--version'),
         ('readelf', '--version'), ('git', '--version'))
LIBRARY = 'libpulsebridge_capture.so'


def run(*command):
    try:
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def os_release():
    try:
        lines = Path('/etc/os-release').read_text().splitlines()
    except OSError:
        return None
    values = dict(line.split('=', 1) for line in lines if '=' in line)
    return values.get('PRETTY_NAME', '').strip('"') or None


def memory_bytes():
    try:
        for line in Path('/proc/meminfo').read_text().splitlines():
            if line.startswith('MemTotal:'):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError):
        pass
    return None


def glibc():
    try:
        return os.confstr('CS_GNU_LIBC_VERSION')
    except (AttributeError, ValueError, OSError):
        return None


def report(libraries) -> dict[str, Any]:
    status = run('git', 'status', '--porcelain', '--untracked-files=no')
    workflows = sorted((ROOT / '.github/workflows').glob('*.yml'))
    found = [Path(p) for p in libraries] + [p for p in (ROOT / 'pi' / LIBRARY,) if p.exists()]
    return dict(
        source=dict(commit=run('git', 'rev-parse', 'HEAD'), tree=run('git', 'rev-parse', 'HEAD^{tree}'),
                    branch=run('git', 'rev-parse', '--abbrev-ref', 'HEAD'),
                    clean=None if status is None else status == '',
                    workflows={str(p.relative_to(ROOT)): sha256(p) for p in workflows}),
        ci={name: os.environ[name] for name in CI_VARIABLES if name in os.environ},
        system=dict(os=os_release(), platform=platform.platform(), machine=platform.machine(),
                    kernel=platform.release(), glibc=glibc(), cpus=os.cpu_count(), memory_bytes=memory_bytes()),
        python=dict(version=platform.python_version(), implementation=platform.python_implementation(),
                    executable=sys.executable,
                    distributions=sorted(f'{d.metadata["Name"]}=={d.version}'
                                         for d in importlib.metadata.distributions() if d.metadata['Name'])),
        tools={name: (run(name, flag) or '').splitlines()[0] if shutil.which(name) and run(name, flag) else None
               for name, flag in TOOLS},
        native_libraries={str(p): sha256(p) for p in found},
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--expect-commit', help='fail unless HEAD is this full commit SHA')
    parser.add_argument('--library', action='append', default=[], help='also hash this native library')
    args = parser.parse_args()
    result = report(args.library)
    failures = []
    if args.expect_commit is not None and result['source']['commit'] != args.expect_commit:
        failures.append(f'HEAD is {result["source"]["commit"]}, expected {args.expect_commit}')
    result.update(expected_commit=args.expect_commit, failures=failures, passed=not failures)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
    print(json.dumps(dict(source=result['source'], system=result['system'], failures=failures), indent=2))
    return 0 if not failures else 1


if __name__ == '__main__':
    sys.exit(main())
