import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from pi.cli import main
from replay_fixtures import capture


class ResearchCLIClosureTests(unittest.TestCase):
    def invoke(self,*args):
        out,err=io.StringIO(),io.StringIO()
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):code=main(list(args))
        return code,json.loads(out.getvalue()),err.getvalue()

    def test_incomplete_inspection_reports_incomplete_and_nonzero(self):
        with tempfile.TemporaryDirectory() as d:
            source=capture(Path(d)/'incomplete',complete=False)
            code,response,_=self.invoke('capture','inspect','--input',str(source))
            self.assertEqual(code,4);self.assertFalse(response['ok']);self.assertFalse(response['data']['complete'])

    def test_missing_capture_reports_io_not_success_or_integrity(self):
        with tempfile.TemporaryDirectory() as d:
            code,response,error=self.invoke('capture','inspect','--input',str(Path(d)/'missing'))
            self.assertEqual(code,5);self.assertFalse(response['ok']);self.assertNotIn(d,error)


if __name__=='__main__':unittest.main()
