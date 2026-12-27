"""M15 workload study: arrival generators, accounting and hypothesis checks without running a study."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
# Loaded by path: putting tools/ on sys.path would shadow pi modules of the same
# name (tools/software_benchmark.py) for every test in the run (V85-D14).
_spec = importlib.util.spec_from_file_location('workload_study', ROOT / 'tools/workload_study.py')
study = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(study)


class Arrivals(unittest.TestCase):
    def test_generators_match_the_registered_design(self):
        counts = {'sensor': 4000, 'robotics': 4200, 'burst': 4000, 'low-rate': 200, 'overload': 6000,
                  'synthetic-market': 4000}
        for workload in study.WORKLOADS:
            times = study.arrivals(workload, 7)
            self.assertEqual(times, sorted(times), workload)
            self.assertGreaterEqual(times[0], 0)
            self.assertEqual(times, study.arrivals(workload, 7), 'same seed, same arrivals')
            if workload in counts:
                self.assertEqual(len(times), counts[workload], workload)
        mixed = study.arrivals('mixed', 7)
        self.assertLess(abs(len(mixed) - 4400), 300)
        self.assertNotEqual(study.arrivals('mixed', 7), study.arrivals('mixed', 8))
        gaps = [b - a for a, b in zip(study.arrivals('synthetic-market', 3), study.arrivals('synthetic-market', 3)[1:])]
        self.assertLess(abs(sum(gaps) / len(gaps) / 500_000 - 1), .25, 'mean gap about 500 us')
        self.assertGreater(max(gaps), 20 * 500_000, 'heavy tail')

    def test_overload_limit_and_policy_come_from_the_arm(self):
        config = study.config('overload', 'adaptive:64:10000')
        self.assertEqual((config.max_pending_records, config.wake_policy, config.wake_batch_records,
                          config.wake_budget_s), (16, 'adaptive', 64, .01))
        self.assertEqual(study.config('sensor', 'immediate').max_pending_records, 1024)


def run(workload, engine, arm, round_number, **values):
    status = dict(offered=101, admitted=100, rejected=1, written=100, failed=0, discarded=0, pending=0,
                  complete=True, primary_error=None)
    base = dict(kind='run', workload=workload, engine=engine, arm=arm, round=round_number, position=0, seed=1,
                arrivals=100, refused_offers=0, late_share=0., offer_p50_ns=1, offer_p99_ns=2,
                cpu_ns_per_record=100., wakes_per_record=1., max_queue_wait_ns=1000,
                queue_wait_p50_upper_ns=1023, queue_wait_p99_upper_ns=2047, queue_wait_count=100, status=status)
    base.update(values)
    return base


class Report(unittest.TestCase):
    def report(self, runs):
        with tempfile.TemporaryDirectory() as directory:
            path, out = Path(directory) / 'runs.jsonl', Path(directory) / 'report.json'
            path.write_text(''.join(json.dumps(item) + '\n' for item in runs))
            with contextlib.redirect_stdout(io.StringIO()):
                study.main(["report", str(path), "--out", str(out)])
            return json.loads(out.read_text())

    def test_hypotheses_follow_the_registered_limits(self):
        runs = []
        for r in range(4):
            for w in study.WORKLOADS:
                runs.append(run(w, 'native', 'immediate', r))
                runs.append(run(w, 'native', 'adaptive:64:10000', r, wakes_per_record=.3 + r / 100,
                                cpu_ns_per_record=80. + r, max_queue_wait_ns=12_000_000,
                                queue_wait_p99_upper_ns=(1 << 19) - 1))
                runs.append(run(w, 'native', 'batch:64:10000', r, queue_wait_p50_upper_ns=(1 << 23) - 1))
        hypotheses = self.report(runs)['hypotheses']['native']
        self.assertTrue(all(hypotheses[h]['holds'] for h in ('H1', 'H2', 'H3', 'H4')), hypotheses)
        runs[-2]['max_queue_wait_ns'] = 15_000_001  # one adaptive run past B + 5 ms
        runs[-2]['workload'] = 'sensor'
        self.assertFalse(self.report(runs)['hypotheses']['native']['H2']['holds'])

    def test_a_record_missing_from_every_counter_fails_h4(self):
        runs = [run('sensor', 'python', arm, r) for r in range(2) for arm in ('immediate', 'adaptive:64:10000')]
        runs[1]['status'] = dict(runs[1]['status'], written=99)
        report = self.report(runs)
        self.assertFalse(report['hypotheses']['python']['H4']['holds'])
        self.assertFalse(report['groups']['sensor/python']['adaptive:64:10000']['accounting_holds'])

    def test_overload_lateness_is_not_evaluated(self):
        runs = [run('overload', 'native', arm, 0, late_share=.97) for arm in ('immediate', 'adaptive:64:10000')]
        group = self.report(runs)['groups']['overload/native']
        self.assertIsNone(group['immediate']['flagged_late'])


if __name__ == '__main__':
    unittest.main()
