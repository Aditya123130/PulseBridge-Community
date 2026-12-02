from pathlib import Path
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
import io
import runpy
from unittest.mock import patch


class ReplayExampleTests(unittest.TestCase):
    def test_runnable_example_replays_actual_golden_file(self):
        fixture=Path(__file__).parent/'fixtures/capture-v1-golden.jsonl'
        result=subprocess.run([sys.executable,'-m','pi.replay_example',str(fixture)],
                              capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('records=1 complete=True',result.stdout)
        self.assertIn('logical_ns=42',result.stdout)

    def test_example_public_main_and_module_entry_point(self):
        from pi.replay_example import main
        fixture=Path(__file__).parent/'fixtures/capture-v1-golden.jsonl'
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main([str(fixture)]),0)
        self.assertIn('records=1 complete=True',output.getvalue())
        with patch.object(sys,'argv',['replay',str(fixture)]),redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as result:
                runpy.run_module('pi.replay_example',run_name='__main__')
        self.assertEqual(result.exception.code,0)


if __name__=='__main__': unittest.main()
