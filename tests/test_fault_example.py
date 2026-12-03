from pathlib import Path
import subprocess,sys,unittest
from contextlib import redirect_stdout
from unittest.mock import patch
import io,runpy


class FaultExampleTests(unittest.TestCase):
    def test_installed_style_example_runs_explicit_repeatable_campaign(self):
        fixture=Path(__file__).parent/'fixtures/capture-v1-golden.jsonl'
        result=subprocess.run([sys.executable,'-m','pi.fault_example',str(fixture)],capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('equivalent=True',result.stdout)
        self.assertIn('derived=True',result.stdout)
        self.assertIn('source_records=1',result.stdout)

    def test_example_main_and_module_entry_preserve_repeatability(self):
        from pi.fault_example import main
        fixture=Path(__file__).parent/'fixtures/capture-v1-golden.jsonl'
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main([str(fixture)]),0)
        self.assertIn('equivalent=True',output.getvalue())
        with patch.object(sys,'argv',['fault',str(fixture)]),redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as result:runpy.run_module('pi.fault_example',run_name='__main__')
        self.assertEqual(result.exception.code,0)


if __name__=='__main__':unittest.main()
