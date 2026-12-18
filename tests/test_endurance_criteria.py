"""tools/endurance_criteria.py on synthetic endurance logs."""
import importlib.util
import json
from pathlib import Path
import random
import tempfile
from typing import Any
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('endurance_criteria', ROOT / 'tools/endurance_criteria.py')
assert spec is not None and spec.loader is not None
criteria = importlib.util.module_from_spec(spec)
spec.loader.exec_module(criteria)


def log(hours, *, leak_mib_per_hour=0.0, noise_mib=.15, warmup_mib=6.0, step_at=None, seed=1, tick=60):
    """Interval records like capture_endurance.py writes: fast warm-up, then a linear trend plus noise."""
    choose = random.Random(seed)
    items: list[dict[str, Any]] = [dict(settings=dict(engine='native', seed=seed))]
    for number in range(1, int(hours * 3600 / tick) + 1):
        t = number * tick / 3600
        mib = 30 + warmup_mib * (1 - 2 ** (-t * 20)) + leak_mib_per_hour * t + choose.gauss(0, noise_mib)
        if step_at is not None and t >= step_at:
            mib += 3
        items.append(dict(seconds=tick, captures=10, rss_kib=round(mib * 1024)))
    return items


class EnduranceCriteriaTests(unittest.TestCase):
    def judge(self, criterion, items):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, 'log.jsonl')
            path.write_text('\n'.join(map(json.dumps, items)) + '\n')
            return criteria.judge(criterion, *criteria.read(path))

    def test_t_quantiles_match_tables(self):
        for df, expected in ((1, 6.3138), (5, 2.0150), (30, 1.6973), (1000, 1.6464)):
            self.assertAlmostEqual(criteria.t_quantile(.95, df), expected, places=3)

    def test_stable_run_passes_e1(self):
        result = self.judge('E1', log(1.05))
        self.assertEqual(result['failures'], [])
        self.assertLess(result['slope_upper_bound'], 1)

    def test_leak_fails_e1(self):
        result = self.judge('E1', log(1.05, leak_mib_per_hour=2))
        self.assertEqual(len(result['failures']), 1)
        self.assertIn('slope upper bound', result['failures'][0])

    def test_short_run_is_refused(self):
        self.assertIn('needs 1 h', self.judge('E1', log(.5))['failures'][0])
        self.assertIn('needs 6 h', self.judge('E2', log(1.05))['failures'][0])

    def test_e2_applies_growth_and_the_stricter_slope_rule(self):
        self.assertEqual(self.judge('E2', log(6.05, seed=3))['failures'], [])
        stepped = self.judge('E2', log(6.05, step_at=5, seed=3))['failures']
        self.assertTrue(any('RSS grew' in failure for failure in stepped), stepped)
        slow = self.judge('E2', log(6.05, leak_mib_per_hour=.3, noise_mib=.01, seed=3))
        self.assertEqual(slow['failures'], [], 'a 0.3 MiB/h trend over 6 h stays under both limits')

    def test_autocorrelated_noise_widens_the_bound(self):
        items, level, choose = log(1.05, noise_mib=0), 0.0, random.Random(5)
        for item in items[1:]:
            level = .9 * level + choose.gauss(0, .1)
            item['rss_kib'] += round(level * 1024)
        result = self.judge('E1', items)
        self.assertGreater(result['lag1_autocorrelation'], .5)
        self.assertLess(result['effective_records'], result['retained_records'] / 3)

    def test_failure_and_mixed_settings_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, 'log.jsonl')
            path.write_text('\n'.join(map(json.dumps, log(1.05) + [dict(failure='check failed')])))
            with self.assertRaisesRegex(ValueError, 'records a failure'):
                criteria.read(path)
            path.write_text('\n'.join(map(json.dumps, log(1.05) + [dict(settings=dict(engine='python'))])))
            with self.assertRaisesRegex(ValueError, 'exactly one setting'):
                criteria.read(path)


if __name__ == '__main__':
    unittest.main()
