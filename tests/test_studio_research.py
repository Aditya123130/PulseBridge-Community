"""Actual SDK result retention, comparison and export through scoped Studio."""
import base64
import hashlib
from pathlib import Path
import tempfile
import unittest
from pi import Client, ClientConfig
from pi.studio_broker import StudioBroker
from pi.studio_models import StudioError
from pi.evidence import verify_bundle
from replay_fixtures import capture


class StudioResearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name); capture(self.root/'source.jsonl',(1,2,3))
        self.client = Client(ClientConfig(backend='simulator',boot_wait=0));self.client.open();self.addCleanup(self.client.close)
        self.broker = StudioBroker(self.client,self.root);self.addCleanup(self.broker.shutdown)
        self.token=self.broker.open_session()['session_token'];self.number=0
        self.capture_id=self.broker.status(self.token)['captures'][0]['id']

    def act(self,action,args=None,token=None):
        self.number+=1;return self.broker.act(token or self.token,str(self.number),action,args or {})

    def result(self,model='none'):
        self.act('prepare',dict(capture_id=self.capture_id,campaign=dict(model=model,seed=7)))
        run=self.broker.status(self.token)['experiment']['id']
        self.act('advance',dict(experiment_id=run,logical_ns='3'))
        if model!='omit':self.act('read',dict(experiment_id=run))
        self.assertTrue(self.broker.status(self.token)['experiment']['status']['complete'])
        self.act('close',dict(experiment_id=run))
        state=self.broker.status(self.token)
        self.assertIn('research',state,'research result retention missing')
        self.assertIsNone(state['experiment'])
        return state['research']['results'][-1]['result_id']

    def test_real_results_comparison_and_downloadable_bundle(self):
        left,right=self.result(),self.result('omit')
        data=self.act('compare',dict(left_id=left,right_id=right))['comparison']
        self.assertEqual(data['source_omission']['right'],dict(numerator=3,denominator=3))
        self.assertEqual(data['output_counts']['delivered']['right'],0)
        exported=self.act('export_result',dict(result_ids=[left,right],format='bundle'))['artifact']
        raw=base64.b64decode(exported['content'],validate=True)
        self.assertEqual(len(raw),exported['bytes']);self.assertEqual(hashlib.sha256(raw).hexdigest(),exported['sha256'])
        self.assertTrue(verify_bundle(raw)['integrity_verified'])
        self.assertEqual(list(self.root.iterdir()),[self.root/'source.jsonl'])

    def test_result_ids_cannot_cross_browser_owners(self):
        result=self.result();other=self.broker.open_session()['session_token']
        for action,args in [('compare',dict(left_id=result,right_id=result)),('export_result',dict(result_ids=[result],format='json'))]:
            with self.subTest(action=action),self.assertRaises(StudioError):self.act(action,args,token=other)
        self.assertEqual(self.broker.status(other)['research']['results'],[])

    def test_retention_evicts_old_results_and_rejects_stale_export(self):
        first=self.result()
        for _ in range(4):self.result()
        state=self.broker.status(self.token)['research'];self.assertEqual(len(state['results']),4);self.assertEqual(state['evicted'],1)
        with self.assertRaises(StudioError):self.act('export_result',dict(result_ids=[first],format='json'))

    def test_results_never_contain_credentials_or_filesystem_paths(self):
        self.result();state=self.broker.status(self.token)['research']
        self.assertNotIn(self.token,str(state));self.assertNotIn(str(self.root),str(state))
        for args in (dict(result_ids=[],format='json'),dict(result_ids=['unknown'],format='zip')):
            with self.assertRaises(StudioError):self.act('export_result',args)


if __name__=='__main__':unittest.main()
