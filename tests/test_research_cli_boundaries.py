import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from pi.cli import main
from pi import research_cli


class ResearchCLIBoundaryTests(unittest.TestCase):
    def invoke(self,*argv):
        out,err=io.StringIO(),io.StringIO()
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            try:code=main(list(argv))
            except SystemExit as error:code=error.code
        return code,out.getvalue(),err.getvalue()

    def test_invalid_numeric_shapes_and_missing_fields_are_usage_errors(self):
        for argv in [('capture','record','--samples','01'),('capture','record','--samples','x'),('replay','--timeout','nan'),('replay','--timeout','x'),('capture','record','--seconds','0'),('compare',),('evidence','export'),('capture','export','--format','zip')]:
            with self.subTest(argv=argv):
                code,out,err=self.invoke(*argv);self.assertIn(code,(2,3));self.assertFalse(json.loads(out)['ok']);self.assertTrue(err)

    def test_every_new_command_help_returns_without_opening_a_transport(self):
        for command in ('metrics','capture','replay','fault','diagnostics','compare','evidence'):
            with self.subTest(command=command):
                code,out,_=self.invoke(command,'--help');self.assertEqual(code,0);self.assertIn('usage:',out)

    def test_input_size_symlink_and_nonregular_reject(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);target=root/'evidence';target.write_bytes(b'{}')
            link=root/'link';link.symlink_to(target)
            for path in (link,root):
                with self.subTest(path=path.name):
                    code,out,error=self.invoke('evidence','verify','--input',str(path));self.assertNotEqual(code,0);self.assertFalse(json.loads(out)['ok']);self.assertNotIn(d,error)
            with self.assertRaises(research_cli.CommandError):research_cli._read_bytes(target,1)

    def test_failed_fdopen_never_leaks_the_opened_input(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'file';path.write_bytes(b'{}');opened=[];real=os.open
            def track(*args,**kwargs):
                fd=real(*args,**kwargs);opened.append(fd);return fd
            with patch('os.open',track),patch('os.fdopen',side_effect=OSError('injected')):
                with self.assertRaises(OSError):research_cli._read_bytes(path)
            self.assertEqual(len(opened),1)
            with self.assertRaises(OSError):os.fstat(opened[0])


if __name__=='__main__':unittest.main()
