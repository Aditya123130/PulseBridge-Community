import contextlib
import io
import json
import unittest
from pi.cli import main


class EventCLIClosureTests(unittest.TestCase):
    def run_cli(self,*arguments):
        output,error=io.StringIO(),io.StringIO()
        with contextlib.redirect_stdout(output),contextlib.redirect_stderr(error):
            try:code=main(list(arguments))
            except SystemExit as exc:code=exc.code
        return code,output.getvalue(),error.getvalue()

    def test_actual_bounded_correlated_event_export(self):
        code,raw,error=self.run_cli('events','--backend','simulator','--boot-wait','0','--samples','2','--seconds','3')
        self.assertEqual(code,0,error);data=json.loads(raw)['data']
        self.assertEqual(data['format'],'pulsebridge.events');self.assertTrue(data['session_id']);self.assertGreaterEqual(data['generation'],1)
        self.assertEqual(data['source_kind'],'software_fixture');self.assertLessEqual(len(data['items']),16)
        for event in data['items']:self.assertEqual(event['session_id'],data['session_id'])
        self.assertIn('after_open',data['subscription_boundary'])

    def test_explicit_session_filter_never_relabels_events(self):
        code,raw,error=self.run_cli('events','--backend','simulator','--boot-wait','0','--samples','1','--seconds','3','--session-id','unrelated-session')
        self.assertEqual(code,0,error);data=json.loads(raw)['data'];self.assertEqual(data['items'],[]);self.assertEqual(data['filter_session_id'],'unrelated-session')


if __name__=='__main__':unittest.main()
