"""Repeatable host-software measurements; no physical USB or target claims."""
import argparse
import binascii
import cProfile
import hashlib
import json
from pathlib import Path
import platform
import resource
import statistics
import struct
import subprocess
import sys
import time

if __package__:
    from .protocol import BinaryFrames, RESPONSE, encode, parse_response
else:
    from protocol import BinaryFrames, RESPONSE, encode, parse_response
if __package__:
    from .engine import Analyzer, State
    from .models import Sample
else:
    from engine import Analyzer, State
    from models import Sample


def run(out, samples=20000, repeats=5):
    raw = RESPONSE.pack(b"PB", 3, 2, 1, 1, 1, 1, 1, 25, 0, 1, 0)
    wire = raw + struct.pack("<H", binascii.crc_hqx(raw, 0xffff))
    ascii_ = encode("D,3,00000001,1,00000001,1,1,0,25,1,0")
    parser = BinaryFrames()
    state, analyzer = State(), Analyzer()
    row = parse_response(ascii_)
    analysis = analyzer.process(row["symbol"], row["movement_pct"])
    row: Sample = {**row, **analysis, "latency_us": 10.}
    for _ in range(2000):
        state.add(dict(row), {symbol: 128 for symbol in analyzer.windows})

    def binary():
        packets, errors = parser.feed(wire)
        if len(packets) != 1 or errors:
            raise ValueError("Parser benchmark validation failed")

    timings = {}
    for name, operation, count in [
        ("binary_parser", binary, samples),
        ("ascii_parser", lambda: parse_response(ascii_), samples),
        ("snapshot_json", lambda: json.dumps(state.snapshot(), allow_nan=False), min(samples, 200)),
    ]:
        durations = []
        for _ in range(repeats):
            start = time.perf_counter_ns()
            for _ in range(count):
                operation()
            durations.append((time.perf_counter_ns() - start) / count)
        timings[name] = dict(samples_per_repeat=count, repeats=repeats,
                             ns_per_operation=durations, median_ns=statistics.median(durations))
    try:
        source = subprocess.run(["git", "-C", str(Path(__file__).resolve().parents[1]),
                                 "rev-parse", "HEAD"], capture_output=True, text=True,
                                timeout=2, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        source = None
    source_root = Path(__file__).resolve().parent
    digest = hashlib.sha256()
    for path in sorted(source_root.rglob("*")):
        if path.is_file() and path.suffix in {".py", ".js", ".css", ".html"}:
            digest.update(path.relative_to(source_root).as_posix().encode())
            digest.update(b"\0")
            digest.update(path.read_bytes())
    dirty = None
    if source is not None:
        try:
            dirty = bool(subprocess.run(["git", "-C", str(source_root), "status", "--porcelain"],
                                       capture_output=True, text=True, timeout=2, check=True).stdout)
        except (OSError, subprocess.SubprocessError):
            dirty = None
    report = dict(kind="HOST_SOFTWARE_BENCHMARK", source_commit=source,
                  source_dirty=dirty, source_digest=digest.hexdigest(),
                  python=sys.version, platform=platform.platform(),
                  measurements=timings, peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                  physical_hardware_tested=False,
                  limitations=["Host process timings only; no ESP32/USB/Pi performance claim.",
                               "Quantiles and means in dashboard describe different labelled populations.",
                               "No hardware warmup, power or thermal qualification."])
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=20000)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--profile-output", type=Path)
    args = parser.parse_args(argv)
    if not 100 <= args.samples <= 1000000 or not 1 <= args.repeats <= 30:
        parser.error("samples=100..1000000 and repeats=1..30")
    if args.profile_output:
        profiler = cProfile.Profile()
        result = profiler.runcall(run, args.out, args.samples, args.repeats)
        profiler.dump_stats(args.profile_output)
    else:
        result = run(args.out, args.samples, args.repeats)
    print(json.dumps(result, indent=2))
    return 0
