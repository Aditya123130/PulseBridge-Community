import contextlib
from dataclasses import replace
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from pi import Client,ReplaySession,SampleTimeout,ShutdownError
from pi.cli import main
from replay_fixtures import capture


class CLIResourceFailureTests(unittest.TestCase):
    def invoke(self,*argv):
        out,err=io.StringIO(),io.StringIO()
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):code=main(list(argv))
        return code,json.loads(out.getvalue()),err.getvalue()

    def test_interrupt_during_cleanup_remains_interrupt_after_successful_retry(self):
        real=ReplaySession.close;calls=[]
        def close(run,timeout=5):
            calls.append(run)
            if len(calls)==1:raise KeyboardInterrupt
            return real(run,timeout=timeout)
        with tempfile.TemporaryDirectory() as d:
            source=capture(Path(d)/'source',(1,2))
            with patch.object(ReplaySession,'close',close):code,response,_=self.invoke('replay','--input',str(source))
            self.assertEqual(code,130);self.assertFalse(response['ok']);self.assertGreaterEqual(len(calls),2)
            self.assertFalse(calls[-1].status().worker_alive)

    def test_no_samples_is_explicit_incomplete_after_sdk_cleanup(self):
        with patch.object(Client,'read_sample',side_effect=SampleTimeout('fixture timeout')):
            code,response,_=self.invoke('metrics','--backend','simulator','--boot-wait','0','--samples','1','--seconds','.01')
        self.assertEqual(code,4);self.assertEqual(response['error']['code'],'acquisition_incomplete')

    def test_repeated_shutdown_retains_actual_client_until_retry(self):
        real=Client.close;closed=[]
        def close(client,timeout=5):
            if not closed:
                closed.append(client);raise ShutdownError('fixture pending')
            return real(client,timeout=timeout)
        with patch.object(Client,'close',close):code,response,error=self.invoke('metrics','--backend','simulator','--boot-wait','0','--samples','1','--seconds','2')
        self.assertEqual(code,130);self.assertFalse(response['ok']);self.assertIn('cleanup_pending',error)
        self.assertEqual(closed[0].status.state,'closed')

    def test_invalid_campaign_and_preparation_failure_have_nonzero_json(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=capture(root/'source',(1,));campaign=root/'campaign';campaign.write_text('{"model":"unknown"}')
            code,response,error=self.invoke('fault','--input',str(source),'--campaign',str(campaign))
            self.assertEqual(code,2);self.assertFalse(response['ok']);self.assertNotIn(d,error)
            code,response,_=self.invoke('replay','--input',str(root/'missing'))
            self.assertNotEqual(code,0);self.assertFalse(response['ok'])


if __name__=='__main__':unittest.main()
