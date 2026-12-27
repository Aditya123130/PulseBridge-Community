#!/usr/bin/env python3
"""Cost and quality of the clock and of the V8.5 A5 timing instrumentation on this host.

    python tools/timing_calibration.py [--rounds 7] [--out FILE]

Measures the clock (resolution, cost of a read, steps between back-to-back reads, order across
threads) and the cost of one histogram update, of one snapshot and of a sampled or disabled record.
Each cost is the median of the rounds, in nanoseconds per operation, with the lowest and highest
round. The values describe this host only. They are reported beside latencies and are never
subtracted from them. Exit status 1 if the clock ever goes back. Needs a C++20 compiler.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import shlex
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SOURCE = r'''
#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <ctime>
#include <thread>
#include <vector>
#include "runtime/observability.h"
namespace {
using u64 = std::uint64_t;
u64 now() { return static_cast<u64>(std::chrono::steady_clock::now().time_since_epoch().count()); }
template <class F> double cost(int n, F f) {
    const u64 begin = now();
    for (int i = 0; i < n; ++i) f(i);
    return static_cast<double>(now() - begin) / n;
}
}
int main() {
    constexpr int kN = 2'000'000;
    timespec r{};
    clock_getres(CLOCK_MONOTONIC, &r);
    volatile u64 sink = 0;
    const double read = cost(kN, [&](int) { sink = now(); });
    pb_rt_stage stage{};
    u64 anomalies = 0, seed = 1;
    const auto next = [&] { return seed = seed * 6364136223846793005ULL + 1442695040888963407ULL; };
    const double base = cost(kN, [&](int) { sink = next() >> 44; });
    const double update = cost(kN, [&](int) { pbrt::record_stage(stage, 0, next() >> 44, anomalies); });
    const double copy = cost(kN / 10, [&](int) { volatile pb_rt_stage out = stage; (void)out; });
    // Steps between back-to-back reads of one thread.
    std::vector<u64> steps(kN / 4);
    u64 last = now(), back = 0, zero = 0;
    for (auto& step : steps) {
        const u64 t = now();
        if (t < last) ++back;
        step = t < last ? 0 : t - last;
        zero += t == last;
        last = t;
    }
    std::sort(steps.begin(), steps.end());
    // Two threads take turns; each must read a time at or after the other's.
    std::atomic<u64> turn{0};
    u64 stamp = 0, cross = 0;
    constexpr u64 kTurns = 200'000;
    const auto play = [&](u64 who) {
        for (u64 i = who; i < kTurns; i += 2) {
            for (int spins = 0; turn.load(std::memory_order_acquire) != i;)
                if (++spins % 4096 == 0) std::this_thread::yield();
            const u64 t = now();
            if (t < stamp) ++cross;
            stamp = t;
            turn.store(i + 1, std::memory_order_release);
        }
    };
    std::thread other(play, 1);
    play(0);
    other.join();
    std::printf("{\"resolution_ns\":%ld,\"clock_read_ns\":%.2f,\"histogram_update_ns\":%.2f,\"stage_copy_ns\":%.2f,"
                "\"step_min_ns\":%llu,\"step_p50_ns\":%llu,\"step_p999_ns\":%llu,\"steps_of_zero\":%llu,"
                "\"backward_steps\":%llu,\"backward_across_threads\":%llu,\"anomalies\":%llu}\n",
                r.tv_sec * 1'000'000'000L + r.tv_nsec, read, update - base, copy,
                (unsigned long long)steps.front(), (unsigned long long)steps[steps.size() / 2],
                (unsigned long long)steps[steps.size() / 1000 * 999], (unsigned long long)zero, (unsigned long long)back,
                (unsigned long long)cross, (unsigned long long)anomalies);
}
'''


def cost(number, call):
    start = time.perf_counter_ns()
    for _ in range(number):
        call()
    return (time.perf_counter_ns() - start) / number


def python_round():
    from pi.runtime_observation import StageTimes
    number = 100_000
    empty = cost(number, lambda: None)
    result = dict(monotonic_read_ns=cost(number, time.monotonic_ns) - empty,
                  perf_counter_read_ns=cost(number, time.perf_counter_ns) - empty)
    for name, every in (('record_every_1_ns', 1), ('record_every_16_ns', 16), ('record_off_ns', 0)):
        times = StageTimes(every)
        result[name] = cost(number, lambda: times.record(1000, 2000, 30000, 31000)) - empty
    times = StageTimes()
    times.record(1000, 2000, 30000, 31000)
    result['snapshot_ns'] = cost(number // 20, times.snapshot) - empty
    return result


def summary(rounds):
    return {name: dict(median=round(statistics.median(values), 2), low=round(min(values), 2), high=round(max(values), 2))
            for name in rounds[0] for values in [[row[name] for row in rounds]]}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--rounds', type=int, default=7)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error('--rounds must be positive')
    compiler = shlex.split(os.environ.get('CXX', 'g++'))
    with tempfile.TemporaryDirectory() as directory:
        source, program = Path(directory, 'calibration.cpp'), Path(directory, 'calibration')
        source.write_text(SOURCE)
        subprocess.run([*compiler, '-std=c++20', '-O2', '-pthread', f'-I{ROOT / "native"}', str(source), '-o', str(program)],
                       check=True)
        native = [json.loads(subprocess.check_output([str(program)])) for _ in range(args.rounds)]
    clocks = {name: vars(time.get_clock_info(name)) for name in ('monotonic', 'perf_counter')}
    result = dict(schema=1, rounds=args.rounds, machine=platform.machine(), kernel=platform.release(),
                  python=platform.python_version(), clocksource=clocksource(),
                  compiler=subprocess.check_output([*compiler, '--version'], text=True).splitlines()[0],
                  native=summary(native), python_clocks=clocks, python_costs=summary([python_round() for _ in range(args.rounds)]))
    backward = sum(row[name] for row in native for name in ('backward_steps', 'backward_across_threads'))
    result['passed'] = backward == 0
    text = json.dumps(result, indent=1)
    print(text)
    if args.out:
        args.out.write_text(text + '\n')
    return 0 if result['passed'] else 1


def clocksource():
    path = Path('/sys/devices/system/clocksource/clocksource0/current_clocksource')
    return path.read_text().strip() if path.is_file() else None


if __name__ == '__main__':
    raise SystemExit(main())
