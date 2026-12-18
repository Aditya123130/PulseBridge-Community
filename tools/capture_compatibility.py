#!/usr/bin/env python3
"""Check capture-file compatibility between two installed PulseBridge versions.

Usage:
    capture_compatibility.py --old-cli PATH --new-cli PATH [--engines python,native] [--out FILE]

Each CLI is the `pulsebridge` command of its own environment. Every file written by one version
must be verified, complete and intact, by both, and both must count the same records:

* the new version writes one file per engine (`--engine`); the old version verifies it;
* the old version writes a file (it has no `--engine`); the new version verifies it.

Standard library only; the CLIs run in a temporary directory outside any checkout.
"""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
from typing import Any

RECORD = ['capture', 'record', '--backend', 'simulator', '--profile', 'fast', '--boot-wait', '0']


def run(cli: str, args: list[str], cwd: str) -> tuple[dict[str, Any] | None, str]:
    """Run one CLI command; return its JSON data, or None and the reason."""
    result = subprocess.run([cli, *args], capture_output=True, text=True, timeout=300, cwd=cwd)
    try:
        data = json.loads(result.stdout)['data']
    except (ValueError, KeyError, TypeError):
        return None, f'{" ".join(args[:2])} exited {result.returncode}: {result.stderr[-1500:]}'
    if result.returncode:
        return None, f'{" ".join(args[:2])} exited {result.returncode}: {data}'
    return data, ''


def version(cli: str, cwd: str) -> str:
    result = subprocess.run([cli, '--version'], capture_output=True, text=True, timeout=60, cwd=cwd)
    return (result.stdout or result.stderr).strip()


def summary(data: dict[str, Any]) -> dict[str, Any]:
    keys = ('state', 'complete', 'integrity_verified', 'records', 'written')
    return {key: data[key] for key in keys if key in data}


def check(writer: str, writer_args: list[str], readers: dict[str, str], name: str, tmp: str,
          samples: int) -> tuple[dict[str, Any], list[str]]:
    failures: list[str] = []
    path = str(Path(tmp, f'{name}.jsonl'))
    entry: dict[str, Any] = {'file': f'{name}.jsonl'}
    record, why = run(writer, [*RECORD, '--samples', str(samples), '--output', path, *writer_args], tmp)
    if record is None:
        return entry, [f'{name}: {why}']
    entry['record'] = summary(record)
    if not record.get('complete'):
        failures.append(f'{name}: the writer did not complete: {summary(record)}')
    counts = {}
    for reader, cli in readers.items():
        data, why = run(cli, ['capture', 'verify', '--input', path], tmp)
        if data is None:
            failures.append(f'{name} read by {reader}: {why}')
            continue
        entry[f'verify_{reader}'] = summary(data)
        if not (data.get('complete') and data.get('integrity_verified')):
            failures.append(f'{name} read by {reader}: not complete and intact: {summary(data)}')
        counts[reader] = data.get('records')
    if len(set(counts.values())) > 1:
        failures.append(f'{name}: the versions count different records: {counts}')
    return entry, failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--old-cli', required=True)
    parser.add_argument('--new-cli', required=True)
    parser.add_argument('--engines', default='python,native', help='engines the new version writes with')
    parser.add_argument('--samples', type=int, default=500)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    failures: list[str] = []
    report: dict[str, Any] = {'files': []}
    with tempfile.TemporaryDirectory() as tmp:
        readers = {'old': args.old_cli, 'new': args.new_cli}
        report['versions'] = {name: version(cli, tmp) for name, cli in readers.items()}
        if report['versions']['old'] == report['versions']['new']:
            failures.append(f'both CLIs report the same version: {report["versions"]}')
        for engine in [e for e in args.engines.split(',') if e]:
            entry, problems = check(args.new_cli, ['--engine', engine], readers, f'new-{engine}', tmp, args.samples)
            report['files'].append(entry)
            failures += problems
        entry, problems = check(args.old_cli, [], readers, 'old', tmp, args.samples)
        report['files'].append(entry)
        failures += problems
    report.update(passed=not failures, failures=failures)
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + '\n')
    print(text)
    return 0 if not failures else 1


if __name__ == '__main__':
    raise SystemExit(main())
