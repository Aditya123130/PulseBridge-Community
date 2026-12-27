"""The capture queue model (tools/capture_queue_model.py) and its planted defects."""
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
# Loaded by path so tools/ never goes on sys.path (V85-D14).
_spec = importlib.util.spec_from_file_location('capture_queue_model', ROOT / 'tools/capture_queue_model.py')
model = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(model)


class CaptureQueueModelTests(unittest.TestCase):
    def test_invariants_hold_in_every_reachable_state(self):
        for offers, bound in ((4, 2), (6, 3), (8, 1)):
            with self.subTest(offers=offers, max_pending=bound):
                result = model.explore(dict(offers=offers, max_pending=bound))
                self.assertEqual(result['violations'], [])
                # Every final state the model can produce is reached, so none is vacuous.
                self.assertEqual(set(result['terminal_states']), {'complete', 'cancelled', 'failed'})

    def test_every_planted_defect_is_found(self):
        expected = {
            'discard_keeps_record': 'ownership',
            'admit_at_capacity': 'occupancy',
            'admit_after_close': 'admission',
            'cancel_after_decided': 'terminal',
            'fail_without_discard': 'terminal',
        }
        self.assertEqual(set(expected), set(model.MUTATIONS))
        for name, rule in expected.items():
            with self.subTest(mutation=name):
                found = model.explore(dict(offers=4, max_pending=2), name)['violations']
                self.assertTrue(found, name)
                self.assertTrue(found[0]['rule'].startswith(rule + ':'), found[0]['rule'])
                self.assertTrue(found[0]['trace'], 'a counterexample has steps')

    def test_command_line_exit_codes(self):
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(model.main(['--controls']), 0)
            # With a planted defect, success means the defect was found.
            self.assertEqual(model.main(['--mutation', 'admit_at_capacity']), 0)

    def test_the_transcribed_rules_are_still_the_engine_rules(self):
        """If one of these lines changes, re-derive the model before trusting it."""
        source = (ROOT / 'pi/capture.py').read_text(encoding='utf-8')
        for line in (
            # A5 counts the two refusals apart; together they are still the model's one refusal.
            'if generation != self.generation:\n                self._refused_generation += 1\n                return False',
            'if self._closed:\n                self._refused_closed += 1\n                return False',
            'elif self._pending >= self.config.max_pending_records:',
            "self._cancelled = self._cancelled or (cancel and not self._decided)",
            'if self._cancelled or self._primary is not None:\n                        self._discard_locked()',
            "complete=not (self._primary or self._cancelled or self._rejected or self._discarded or self._failed)",
            'self._fail_locked(stage)\n                self._discard_locked()',
        ):
            with self.subTest(line=line.splitlines()[0]):
                self.assertIn(line, source)


if __name__ == '__main__':
    unittest.main()
