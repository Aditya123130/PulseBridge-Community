#!/usr/bin/env python3
"""Judge an endurance log (tools/capture_endurance.py run --out) against the RSS criteria.

    python tools/endurance_criteria.py E1 endurance-native.jsonl [--out result.json]

The criteria, provisionally approved by the owner for V8.4:
  - The first 20% of the interval records are warm-up and are not judged.
  - E1 (at least 1 hour): the one-sided 95% upper bound of the least-squares RSS slope is
    below 1 MiB/h. The bound uses Student's t with the residuals' lag-1 autocorrelation taken
    into account through the effective sample size n(1 - r)/(1 + r), with r floored at 0.
  - E2 (at least 6 hours) and E3 (at least 24 hours): RSS after warm-up grows by less than
    2 MiB, measured as the highest retained RSS minus the first retained RSS.
    Whether the slope bound also applies to E2 and E3 has not been decided. Until it is,
    this tool applies both, which is the stricter reading.
The log must hold one setting, no failure, and enough records for the bound.

Standard library only. The result is JSON; the exit status is 0 only if the criterion passed.
"""
import argparse
import json
import math
from pathlib import Path
import sys
from typing import Any

HOURS = {'E1': 1, 'E2': 6, 'E3': 24}
SLOPE_LIMIT_MIB_PER_HOUR = 1.0
GROWTH_LIMIT_MIB = 2.0
WARMUP_FRACTION = .2
CONFIDENCE = .95


def _beta_fraction(a, b, x):
    """Continued fraction for the regularized incomplete beta function."""
    tiny, c, d = 1e-300, 1.0, 1 - (a + b) * x / (a + 1)
    d = 1 / (d if abs(d) > tiny else tiny)
    result = d
    for m in range(1, 300):
        for numerator in (m * (b - m) * x / ((a + 2 * m - 1) * (a + 2 * m)),
                          -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 2 * m + 1))):
            d = 1 + numerator * d
            d = 1 / (d if abs(d) > tiny else tiny)
            c = 1 + numerator / c
            c = c if abs(c) > tiny else tiny
            result *= d * c
        if abs(d * c - 1) < 1e-15:
            break
    return result


def _incomplete_beta(a, b, x):
    if x <= 0 or x >= 1:
        return 0.0 if x <= 0 else 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1 - x))
    if x < (a + 1) / (a + b + 2):
        return front * _beta_fraction(a, b, x) / a
    return 1 - front * _beta_fraction(b, a, 1 - x) / b


def t_cdf(t, df):
    tail = _incomplete_beta(df / 2, .5, df / (df + t * t)) / 2
    return 1 - tail if t > 0 else tail


def t_quantile(p, df):
    """Quantile of Student's t for p in (0.5, 1), by bisection."""
    low, high = 0.0, 1e3
    for _ in range(200):
        middle = (low + high) / 2
        low, high = (middle, high) if t_cdf(middle, df) < p else (low, middle)
    return (low + high) / 2


def read(path):
    items, settings = [], []
    for line in Path(path).read_text().splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue  # A killed run can leave a torn line.
        if 'failure' in item:
            raise ValueError(f'the log records a failure: {item["failure"]}')
        if 'settings' in item:
            settings.append(item['settings'])
        elif 'seconds' in item and 'rss_kib' in item:
            items.append(item)
    if len({json.dumps(s, sort_keys=True) for s in settings}) != 1:
        raise ValueError('the log must hold exactly one setting')
    return settings[0], items


def judge(criterion, settings, items):
    elapsed, times = 0.0, []
    for item in items:
        elapsed += item['seconds']
        times.append(elapsed)
    rss = [item['rss_kib'] / 1024 for item in items]
    result: dict[str, Any] = dict(criterion=criterion, engine=settings.get('engine'), records=len(items), hours=elapsed / 3600,
                  required_hours=HOURS[criterion], warmup_fraction=WARMUP_FRACTION, confidence=CONFIDENCE,
                  slope_limit_mib_per_hour=SLOPE_LIMIT_MIB_PER_HOUR, failures=[])
    failures: list[str] = result['failures']
    if elapsed < HOURS[criterion] * 3600:
        failures.append(f'the run lasted {elapsed / 3600:.2f} h; {criterion} needs {HOURS[criterion]} h')
    cut = len(items) // 5
    x, y = [t / 3600 for t in times[cut:]], rss[cut:]
    if len(x) < 8:
        return dict(result, failures=failures + [f'{len(x)} records after warm-up; at least 8 are needed'])
    n = len(x)
    mx, my = sum(x) / n, sum(y) / n
    sxx = sum((a - mx) ** 2 for a in x)
    slope = sum((a - mx) * (b - my) for a, b in zip(x, y)) / sxx
    residuals = [b - (my + slope * (a - mx)) for a, b in zip(x, y)]
    squares = sum(r * r for r in residuals)
    lag1 = sum(a * b for a, b in zip(residuals, residuals[1:])) / squares if squares else 0.0
    r = max(0.0, lag1)
    effective = max(3.0, n * (1 - r) / (1 + r))
    standard_error = math.sqrt(squares / (n - 2) / sxx) * math.sqrt((n - 2) / (effective - 2)) if squares else 0.0
    quantile = t_quantile(CONFIDENCE, effective - 2)
    upper = slope + quantile * standard_error
    growth = max(y) - y[0]
    result.update(rss_first_mib=rss[0], rss_peak_mib=max(rss), rss_last_mib=rss[-1], retained_records=n,
                  slope_mib_per_hour=slope, lag1_autocorrelation=lag1, effective_records=effective,
                  slope_standard_error=standard_error, t_quantile=quantile, slope_upper_bound=upper,
                  growth_after_warmup_mib=growth)
    if upper >= SLOPE_LIMIT_MIB_PER_HOUR:
        failures.append(f'slope upper bound {upper:.3f} MiB/h is not below {SLOPE_LIMIT_MIB_PER_HOUR} MiB/h')
    if criterion != 'E1':
        result['growth_limit_mib'] = GROWTH_LIMIT_MIB
        result['note'] = 'slope bound also applied to E2/E3 until the owner decides (stricter reading)'
        if growth >= GROWTH_LIMIT_MIB:
            failures.append(f'RSS grew {growth:.3f} MiB after warm-up; the limit is {GROWTH_LIMIT_MIB} MiB')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('criterion', choices=sorted(HOURS))
    parser.add_argument('log', type=Path)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    try:
        settings, items = read(args.log)
        result = judge(args.criterion, settings, items)
    except ValueError as error:
        result: dict[str, Any] = dict(criterion=args.criterion, failures=[str(error)])
    result.update(log=str(args.log), passed=not result['failures'])
    text = json.dumps(result, indent=2, sort_keys=True)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + '\n')
    print(text)
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
