"""tools/qualification_environment.py: identity, the commit guard, and no secrets in the output."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / 'tools/qualification_environment.py'


def git(*args):
    return subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()


@unittest.skipUnless(git('rev-parse', 'HEAD'), 'needs a git checkout')
class QualificationEnvironmentTests(unittest.TestCase):
    def run_tool(self, *args, env=None):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp, 'environment.json')
            result = subprocess.run([sys.executable, str(TOOL), '--out', str(out), *args], cwd=tmp,
                                    capture_output=True, text=True, timeout=120, env={**os.environ, **(env or {})})
            return result.returncode, json.loads(out.read_text()), out.read_text()

    def test_identity_matches_git(self):
        code, data, _ = self.run_tool('--expect-commit', git('rev-parse', 'HEAD'))
        self.assertEqual(code, 0, data['failures'])
        self.assertEqual(data['source']['commit'], git('rev-parse', 'HEAD'))
        self.assertEqual(data['source']['tree'], git('rev-parse', 'HEAD^{tree}'))
        self.assertIn('.github/workflows/protocol-smoke.yml', data['source']['workflows'])
        self.assertEqual(data['python']['executable'], sys.executable)

    def test_another_commit_is_refused(self):
        code, data, _ = self.run_tool('--expect-commit', '0' * 40)
        self.assertEqual(code, 1)
        self.assertFalse(data['passed'])

    def test_only_listed_variables_are_recorded(self):
        secret = 'pb-test-secret-value-4f1c'
        code, data, text = self.run_tool(env=dict(GITHUB_TOKEN=secret, ACTIONS_RUNTIME_TOKEN=secret,
                                                  GITHUB_RUN_ID='12345'))
        self.assertEqual(code, 0)
        self.assertEqual(data['ci'].get('GITHUB_RUN_ID'), '12345')
        self.assertNotIn(secret, text)


if __name__ == '__main__':
    unittest.main()
