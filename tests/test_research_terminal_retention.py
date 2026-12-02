"""Terminal evidence retention and nested cleanup failures remain explicit."""
from types import SimpleNamespace
import unittest
from pi.exports import _CleanupGroup
from pi.research_models import ResearchError
from pi.research_studio import ResearchState
from research_reference_fixtures import three_record_result
from pi import ExperimentResult


class TerminalRetention(unittest.TestCase):
    def test_group_retries_all_pending_owners_without_reclosing_completed_owners(self):
        class Owner:
            def __init__(self, outcomes):
                self.outcomes = iter(outcomes)
                self.calls = 0
            def close(self, timeout=.5):
                self.calls += 1
                result = next(self.outcomes)
                if isinstance(result, Exception):
                    raise result
                return result
        first = Owner([OSError('injected'), True])
        second = Owner([True])
        third = Owner([False, True])
        group = _CleanupGroup(first, second, third)
        self.assertFalse(group.close())
        self.assertEqual([first.calls, second.calls, third.calls], [1, 1, 1])
        self.assertTrue(group.close())
        self.assertTrue(group.close())
        self.assertEqual([first.calls, second.calls, third.calls], [2, 1, 2])

    def test_eviction_clears_comparison_referencing_retired_result(self):
        state = ResearchState()
        class Collector:
            def finish(self, *args, **kwargs):
                return ExperimentResult.from_dict(three_record_result())
        for number in range(5):
            value = three_record_result()
            value['result_id'] = '11111111-1111-4111-8111-%012d' % number
            result = ExperimentResult.from_dict(value)
            collector = Collector()
            collector.finish = lambda *a, result=result, **k: result
            state.collector = collector
            state.archive(SimpleNamespace(source=object()), None)
            if number == 1:
                ids = list(state.results)
                state.action('compare', {'left_id': ids[0], 'right_id': ids[1]})
        self.assertEqual(len(state.results), 4)
        self.assertEqual(state.evicted, 1)
        self.assertIsNone(state.comparison)
        self.assertIsNone(state.collector)

    def test_failed_archival_exposes_error_instead_of_fabricating_a_result(self):
        state = ResearchState()
        class InvalidCollector:
            def finish(self, *args, **kwargs):
                raise ResearchError('invalid_result')
        state.archive(SimpleNamespace(source=object()), None)
        state.collector = InvalidCollector()
        state.archive(SimpleNamespace(source=object()), None)
        self.assertEqual(state.error, 'invalid_result')
        self.assertIsNone(state.collector)
        self.assertEqual(state.summary()['results'], [])


if __name__ == '__main__':
    unittest.main()
