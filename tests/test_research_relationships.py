"""Actual SDK relationship comparisons; simulated acquisition is never physical."""
from pathlib import Path
import tempfile
import unittest

from pi import Client, ClientConfig, CaptureReader
from pi.experiment import execute_experiment, result_from_observation
from pi.comparison import compare_results


class ResearchRelationshipTests(unittest.TestCase):
    def assert_descriptive(self, left, right):
        report = compare_results(left, right)
        self.assertEqual(report['classification'], 'descriptive')
        self.assertIn('configuration_unknown_or_differs', report['reasons'])
        self.assertFalse(report['configuration_equal'])
        self.assertIsNone(report['output_equivalent'])
        self.assertIsNone(report['source_omission']['left'])
        return report

    def assert_snapshot_preserved(self, result, snapshot):
        data = result.to_dict()
        self.assertEqual(data['source']['device_provenance'], 'simulated')
        self.assertEqual(data['source']['clock_domain'], 'host_monotonic')
        self.assertIsNone(data['configuration'])
        self.assertIsNone(data['source_counts']['eligible'])
        self.assertIsNone(data['source_counts']['omitted'])
        self.assertEqual(data['measurements']['delivered']['value'], snapshot.metrics.delivered)
        self.assertEqual(data['output_counts']['delivered'], snapshot.metrics.delivered)
        self.assertFalse(data['output']['complete'])

    def test_actual_acquisition_versus_its_recorded_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'source.jsonl'
            with Client(ClientConfig(backend='simulator', profile='fast', boot_wait=0)) as client:
                handle = client.start_capture(path)
                cutoff = client.metrics().accepted
                for _ in range(1000):
                    if client.read_sample(2).index > cutoff + 1:
                        break
                else:
                    self.fail('No sample created after capture attachment')
                self.assertTrue(handle.stop(timeout=2).complete)
                snapshot = client.observability()
                acquisition = result_from_observation(snapshot)
            summary = CaptureReader(path).verify()
            self.assertGreater(summary.records, 0)
            replay = execute_experiment(path)
            self.assert_snapshot_preserved(acquisition, snapshot)
            report = self.assert_descriptive(acquisition, replay)
            self.assertIn('source_clock_domain_differs', report['reasons'])
            self.assertIn('experiment_kind_differs', report['reasons'])
            self.assertEqual(replay.to_dict()['output_counts']['delivered'], summary.records)
            self.assertEqual(report['output_counts']['delivered']['delta'], summary.records - snapshot.metrics.delivered)
            self.assertFalse(report['measurements']['wall_ns']['compatible'])
            self.assertIsNone(report['measurements']['wall_ns']['delta'])

    def test_actual_capture_disabled_and_enabled_observations(self):
        with tempfile.TemporaryDirectory() as directory:
            with Client(ClientConfig(backend='simulator', profile='fast', boot_wait=0)) as client:
                client.read_sample(2)
                before = client.observability()
                handle = client.start_capture(Path(directory) / 'source.jsonl')
                try:
                    client.read_sample(2)
                    during = client.observability()
                    left, right = result_from_observation(before), result_from_observation(during)
                    self.assert_snapshot_preserved(left, before)
                    self.assert_snapshot_preserved(right, during)
                    report = self.assert_descriptive(left, right)
                    metric = report['measurements']['delivered']
                    self.assertTrue(metric['compatible'])
                    self.assertEqual(metric['delta'], during.metrics.delivered - before.metrics.delivered)
                    self.assertEqual(metric['left_definition']['unit'], 'records')
                    self.assertEqual(metric['left_definition']['population'], 'generation_sample_dispositions')
                finally:
                    self.assertTrue(handle.stop(timeout=2).complete)

    def test_actual_different_supported_client_profiles_preserve_unknown_configuration(self):
        snapshots = []
        for profile in ('compat', 'fast'):
            with Client(ClientConfig(backend='simulator', profile=profile, boot_wait=0)) as client:
                client.read_sample(2)
                snapshots.append(client.observability())
        left, right = [result_from_observation(snapshot) for snapshot in snapshots]
        for result, snapshot in zip((left, right), snapshots):
            self.assert_snapshot_preserved(result, snapshot)
        report = self.assert_descriptive(left, right)
        self.assertIn('source_session_id_differs', report['reasons'])
        self.assertEqual(report['measurements']['delivered']['delta'], snapshots[1].metrics.delivered - snapshots[0].metrics.delivered)
        self.assertTrue(report['measurements']['delivered']['compatible'])
        self.assertIsNone(report['source_counts']['eligible']['delta'])


if __name__ == '__main__':
    unittest.main()
