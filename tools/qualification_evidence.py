"""Retain bounded, exact-source CI evidence; never publish a release."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
# The version being qualified, read rather than imported: the check is that the installed copy matches it.
VERSION = re.search(r'^__version__ = "([^"]+)"$', (ROOT / 'pi/version.py').read_text(), re.M).group(1)


def command(args, cwd):
    result = subprocess.run(args, cwd=cwd, capture_output=True, text=True,
                            timeout=120, check=False)
    if result.returncode:
        raise RuntimeError(f"command failed ({result.returncode}): {args}\n"
                           + result.stdout[-8000:] + result.stderr[-8000:])
    return result.stdout


def identity():
    return dict(commit=command(['git', 'rev-parse', 'HEAD'], ROOT).strip(),
                tree=command(['git', 'rev-parse', 'HEAD^{tree}'], ROOT).strip(),
                github_sha=os.environ.get('GITHUB_SHA'),
                architecture=platform.machine(), os=platform.platform(),
                python=sys.version)


def write_report(out, name, report):
    out.mkdir(parents=True, exist_ok=True)
    path = out / name
    path.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, sort_keys=True))
    return path


def coverage(source, out):
    totals = json.loads(source.read_text())['totals']
    values = {key: totals[key] for key in
              ('covered_lines', 'num_statements', 'covered_branches', 'num_branches')}
    if not all(type(value) is int and value >= 0 for value in values.values()):
        raise ValueError('invalid coverage counts')
    statements = values['num_statements']
    branches = values['num_branches']
    passed = (statements > 0 and branches > 0
              and values['covered_lines'] <= statements
              and values['covered_branches'] <= branches
              and values['covered_lines'] * 100 >= statements * 98
              and values['covered_branches'] * 100 >= branches * 95)
    report = dict(source=identity(), counts=values, passed=passed,
                  statement_threshold=98, branch_threshold=95)
    write_report(out, 'coverage-summary.json', report)
    shutil.copyfile(source, out / 'coverage.json')
    if not passed:
        raise ValueError('exact statement or pure branch coverage gate failed')


def research(out):
    out = out.resolve()
    if out == ROOT or ROOT in out.parents:
        raise ValueError('installed research must execute outside the checkout')
    out.mkdir(parents=True, exist_ok=True)
    cli = shutil.which('pulsebridge')
    if cli is None:
        raise ValueError('installed pulsebridge console entrypoint missing')
    origin = command([sys.executable, '-c',
                      'import json,pulsebridge; print(json.dumps(dict('
                      'origin=pulsebridge.__file__,version=pulsebridge.__version__)))'], out)
    origin = json.loads(origin)
    location = Path(origin['origin']).resolve()
    if location == ROOT or ROOT in location.parents or origin['version'] != VERSION:
        raise ValueError('incorrect installed package origin or version')
    commands = [
        ['--version'],
        ['capture', 'record', '--backend', 'simulator', '--boot-wait', '0',
         '--samples', '3', '--seconds', '5', '--output', 'capture.jsonl'],
        ['capture', 'verify', '--input', 'capture.jsonl'],
        ['replay', '--input', 'capture.jsonl', '--output', 'baseline.json'],
        ['replay', '--input', 'capture.jsonl', '--output', 'repeat.json'],
        ['fault', '--input', 'capture.jsonl', '--campaign', 'campaign.json',
         '--output', 'fault.json'],
        ['diagnostics', 'analyze', '--input', 'capture.jsonl'],
        ['compare', '--left', 'baseline.json', '--right', 'fault.json',
         '--output', 'comparison.json'],
        ['evidence', 'export', '--input', 'baseline.json', '--right', 'fault.json',
         '--comparison', 'comparison.json', '--output', 'bundle.json'],
        ['evidence', 'verify', '--input', 'bundle.json'],
    ]
    (out / 'campaign.json').write_text('{"model":"omit","seed":7}')
    for index, args in enumerate(commands):
        text = command([cli, *args], out)
        if len(text.encode()) > 1024 * 1024:
            raise ValueError('qualification output exceeds evidence bound')
        (out / f'command-{index:02}.log').write_text(text)
    validation = command([sys.executable, '-c',
        "import json; from pathlib import Path; from pulsebridge import verify_bundle; "
        "a=json.loads(Path('baseline.json').read_text()); "
        "b=json.loads(Path('repeat.json').read_text()); "
        "assert a['logical_sha256']==b['logical_sha256']; "
        "v=verify_bundle(Path('bundle.json').read_bytes()); "
        "assert v['integrity_verified'] and not v['authenticated']; "
        "print(json.dumps(dict(logical_sha256=a['logical_sha256'],verified=True)))"], out)
    report = dict(source=identity(), installed=origin, console=cli,
                  commands=commands, command_count=len(commands),
                  logical_validation=json.loads(validation), simulated=True,
                  subprocesses_completed=True, physical_hardware=False)
    write_report(out, 'research-summary.json', report)
    manifest = {p.name: dict(bytes=p.stat().st_size,
                            sha256=hashlib.sha256(p.read_bytes()).hexdigest())
                for p in sorted(out.iterdir()) if p.is_file()}
    write_report(out, 'manifest.json', manifest)


def firmware(out, profile, fqbn):
    files = sorted(p for p in out.rglob('*') if p.is_file())
    if not files or sum(p.stat().st_size for p in files) > 64 * 1024 * 1024:
        raise ValueError('missing firmware output or evidence exceeds 64 MiB')
    artifacts = {p.relative_to(out).as_posix(): dict(
        bytes=p.stat().st_size, sha256=hashlib.sha256(p.read_bytes()).hexdigest())
        for p in files}
    compilers = sorted((Path.home() / '.arduino15/packages/esp32/tools').rglob('*-g++'))
    versions = {str(p): command([str(p), '--version'], ROOT)
                for p in compilers if p.is_file() and os.access(p, os.X_OK)}
    if not versions or not any(name.endswith('.bin') for name in artifacts):
        raise ValueError('target compiler or binary evidence missing')
    source = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in (ROOT / 'firmware/PulseBridgeESP32').rglob('*') if p.is_file()}
    report = dict(source=identity(), profile=profile, fqbn=fqbn,
                  sdk='esp32:esp32@3.3.0', cli=command(['arduino-cli', 'version'], ROOT),
                  compiler_versions=versions, firmware_source_sha256=source,
                  build_flag=f'-DPB_BOARD_PROFILE={profile}', artifacts=artifacts,
                  compilation_exit_code=0, physical_hardware=False)
    write_report(out, 'firmware-manifest.json', report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind', choices=('coverage', 'research', 'firmware'))
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--source', type=Path, default=Path('coverage.json'))
    parser.add_argument('--profile', type=int, choices=range(1, 6))
    parser.add_argument('--fqbn')
    args = parser.parse_args()
    if args.kind == 'coverage':
        coverage(args.source, args.out)
    elif args.kind == 'research':
        research(args.out)
    else:
        if args.profile is None or not args.fqbn:
            parser.error('firmware requires --profile and --fqbn')
        firmware(args.out, args.profile, args.fqbn)


if __name__ == '__main__':
    main()
