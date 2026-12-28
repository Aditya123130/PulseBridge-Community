"""tools/engine_check.py, which CI runs before a suite, must fail when the engines are other ones than it says."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pi import session_engines  # noqa: E402

PRESENT, ABSENT = ('native', 'python') if session_engines()['native'] else ('python', 'native')


class EngineCheckTests(unittest.TestCase):
    def check(self, expected):
        done = subprocess.run([sys.executable, str(ROOT / 'tools/engine_check.py'), expected], capture_output=True,
                              text=True, timeout=60)
        return done.returncode, json.loads(done.stdout)

    def test_the_engines_that_are_here_pass(self):
        code, report = self.check(PRESENT)
        self.assertEqual((code, report['problems']), (0, []))
        self.assertEqual(set(report['mapped'].values()), {PRESENT == 'native'})

    def test_other_engines_fail_with_their_reasons(self):
        code, report = self.check(ABSENT)
        self.assertEqual(code, 1)
        self.assertGreaterEqual(len(report['problems']), 4)


if __name__ == '__main__':
    unittest.main()
