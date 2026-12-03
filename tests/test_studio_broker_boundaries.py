"""Independent boundary and cleanup outcomes around real local SDK owners."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from pi import Client, ClientConfig, ReplaySession, ReplayTimeout
from pi.studio_broker import StudioBroker
from pi.studio_models import StudioError
from replay_fixtures import capture


class StudioBrokerBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory();self.addCleanup(self.folder.cleanup)
        self.root=Path(self.folder.name);capture(self.root/'golden',(1,2))
        self.client=Client(ClientConfig(backend='simulator',boot_wait=0));self.client.open();self.addCleanup(self.client.close)
        self.now=10
        self.broker=StudioBroker(self.client,self.root,clock=lambda:self.now);self.addCleanup(self.broker.shutdown)
        self.token=self.broker.open_session()['session_token'];self.number=0
        self.key=self.broker.status(self.token)['captures'][0]['id']

    def act(self,action,args):
        self.number+=1;return self.broker.act(self.token,str(self.number),action,args)

    def test_decimal_extremes_canonical_form_and_campaign_bounds(self):
        for seed in ('18446744073709551615',0):
            result=self.act('prepare',{'capture_id':self.key,'campaign':{'model':'alter','seed':seed,'movement_delta':'-9223372036854775808','probability_ppm':0}})
            self.assertEqual(result['experiment']['campaign']['seed'],seed)
            self.assertEqual(result['experiment']['campaign']['movement_delta'],'-9223372036854775808')
            self.act('close',{'experiment_id':result['experiment']['id']})
        for values in ([],{str(i):0 for i in range(21)}, {'seed':''},{'seed':'00'}, {'seed':'١'},
                       {'seed':'1'*21},{'seed':'--1'},{'seed':1.0},{'seed':'18446744073709551616'},
                       {'model':'alter','movement_delta':'--1'},{'model':'alter','movement_delta':'-0'},{'model':'alter','movement_delta':'9223372036854775808'},
                       {'model':'alter','movement_delta':'-9223372036854775809'},
                       {'target_sequences':list(range(1,258))},{'max_source_records':10001},{'max_affected':10001}):
            with self.subTest(values=values),self.assertRaises(StudioError):
                self.act('prepare',{'capture_id':self.key,'campaign':values})
        self.assertIsNone(self.broker.status(self.token)['experiment'])

    def test_campaign_exact_target_and_population_limits_are_preserved(self):
        result=self.act('prepare',{'capture_id':self.key,'campaign':dict(model='omit',target_sequences=list(range(1,257)),max_outputs=50000,max_affected=10000,max_source_records=10000)})
        campaign=result['experiment']['campaign']
        self.assertEqual((len(campaign['target_sequences']),campaign['max_outputs'],campaign['max_source_records'],campaign['max_affected']),(256,50000,10000,10000))

    def test_invalid_request_shapes_never_acquire_or_create_experiment(self):
        for request,action,args in ((True,'prepare',{}),('x'*129,'prepare',{}),('é','prepare',{}),('\n','prepare',{}),
                                   ('x',[],{}),('x','prepare',[]),('x','prepare',{'capture_id':object()}),('x','prepare',{'x':float('nan')})):
            with self.subTest(request=request,action=action),self.assertRaises(StudioError):self.broker.act(self.token,request,action,args)
        for action,args in (('logout',{'extra':1}),('prepare',{}),('inspect',{'capture_id':self.key,'extra':1}),
                            ('start',{}),('advance',{'experiment_id':'stale'}),('close',{'experiment_id':'stale','x':1})):
            with self.subTest(action=action,args=args),self.assertRaises(StudioError):self.act(action,args)
        for offset in (-1,1025,1.0):
            with self.assertRaises(StudioError):self.broker.status(self.token,offset)
        self.assertIsNone(self.broker.status(self.token)['experiment'])

    def test_observation_failure_preserves_findings_as_unknown_and_recovers(self):
        original=self.client.observability()
        pressured=replace(original,queue=replace(original.queue,capacity=1,occupancy=1))
        with patch.object(self.client,'observability',return_value=pressured):
            first=self.broker.status(self.token)
        self.assertIn(('queue_pressure','active'),[(f['rule_id'],f['state']) for f in first['diagnostics']['findings']])
        with patch.object(self.client,'observability',side_effect=OSError('private/observation')):
            missing=self.broker.status(self.token)
        self.assertEqual(missing['acquisition_error'],'observation_unavailable');self.assertIsNone(missing['acquisition'])
        self.assertIn(('queue_pressure','unknown'),[(f['rule_id'],f['state']) for f in missing['diagnostics']['findings']])
        self.assertEqual(self.broker.status(self.token)['acquisition_error'],None)

    def test_event_subscription_failure_is_explicitly_unavailable(self):
        with patch.object(self.client,'events',side_effect=RuntimeError('unavailable')):
            token=self.broker.open_session()['session_token']
        status=self.broker.status(token)
        self.assertEqual(status['events'],{'items':[],'status':None,'availability':'unavailable'})
        self.assertEqual(status['acquisition']['source_kind'],'software_fixture')

    def test_busy_session_expiry_defers_retirement_until_operation_finishes(self):
        entered=threading.Event();release=threading.Event();original=self.client.observability
        def observe():
            entered.set()
            if not release.wait(2):raise AssertionError('barrier timeout')
            return original()
        with ThreadPoolExecutor(max_workers=1) as pool,patch.object(self.client,'observability',observe):
            future=pool.submit(self.broker.status,self.token)
            try:
                self.assertTrue(entered.wait(2))
                with self.assertRaises(StudioError) as error:self.broker.status(self.token)
                self.assertEqual(error.exception.code,'request_in_progress')
                self.now+=121;self.broker.sweep()
                self.assertEqual(self.broker.shutdown(timeout=0)['pending_sessions'],1)
            finally:release.set()
            future.result(2)
        report=self.broker.shutdown();self.assertEqual((report['incomplete'],report['pending_sessions']),(False,0))

    def test_replay_close_timeout_retains_owner_and_retries_without_false_success(self):
        result=self.act('prepare',{'capture_id':self.key});run=result['experiment']['id']
        with patch.object(ReplaySession,'close',side_effect=ReplayTimeout('injected')):
            pending=self.act('close',{'experiment_id':run})
            self.assertTrue(pending['pending']);self.assertEqual(pending['experiment']['id'],run)
            report=self.broker.shutdown(timeout=0)
            self.assertTrue(report['incomplete']);self.assertEqual(report['pending_sessions'],1)
        self.assertFalse(self.broker.shutdown()['incomplete'])

    def test_invalid_lifecycle_and_logical_integer_do_not_advance_replay(self):
        result=self.act('prepare',{'capture_id':self.key});run=result['experiment']['id']
        for logical in ('01',str(1<<64),True):
            with self.assertRaises(StudioError):self.act('advance',{'experiment_id':run,'logical_ns':logical})
        ready=self.broker.status(self.token)['experiment']['status']
        self.assertEqual((ready['state'],ready['delivered']),('ready',0))
        self.act('close',{'experiment_id':run})
        with self.assertRaises(StudioError) as error:self.act('step',{'experiment_id':run})
        self.assertEqual(error.exception.code,'stale_experiment')



    def test_output_projection_bounds_text_and_keys(self):
        root=self.root/'payload-case';root.mkdir()
        def payload(bodies):
            bodies[1]['payload'].update(symbol='x'*129)
        capture(root/'large',(1,),bad=payload)
        broker=StudioBroker(self.client,root);self.addCleanup(broker.shutdown)
        token=broker.open_session()['session_token'];key=broker.status(token)['captures'][0]['id']
        prepared=broker.act(token,'prepare','prepare',{'capture_id':key});run=prepared['experiment']['id']
        broker.act(token,'step','step',{'experiment_id':run})
        output=broker.act(token,'read','read',{'experiment_id':run})['outputs'][0]
        self.assertTrue(output['truncated']);self.assertEqual(output['payload']['symbol'],'x'*128)
        self.assertEqual(len(output['payload']),8)
        self.assertEqual(output['original_sequence'],1);self.assertFalse(output['derived'])


    def test_first_observation_unavailable_creates_no_healthy_or_unknown_finding(self):
        with patch.object(self.client,'observability',side_effect=OSError('unavailable')):
            token=self.broker.open_session()['session_token'];status=self.broker.status(token)
        self.assertEqual((status['acquisition'],status['acquisition_error']),(None,'observation_unavailable'))
        self.assertEqual(status['diagnostics']['findings'],[])
        self.assertEqual(status['diagnostics']['accounting']['live']['received'],0)
        self.assertEqual(self.broker.status(token)['acquisition']['source_kind'],'software_fixture')

    def test_full_ordinary_request_budget_rejects_new_work_but_allows_logout(self):
        result=self.act('prepare',{'capture_id':self.key});run=result['experiment']['id']
        for _ in range(255):self.act('pause',{'experiment_id':run})
        with self.assertRaises(StudioError) as error:self.act('step',{'experiment_id':run})
        self.assertEqual((error.exception.code,error.exception.status),('request_budget_reopen_session',429))
        self.assertEqual(self.broker.status(self.token)['experiment']['status']['delivered'],0)
        self.act('logout',{})
        with self.assertRaises(StudioError):self.broker.status(self.token)

    def test_incomparable_observation_does_not_overwrite_known_diagnostic_evidence(self):
        original=self.client.observability()
        pressured=replace(original,queue=replace(original.queue,capacity=1,occupancy=1))
        with patch.object(self.client,'observability',return_value=pressured):first=self.broker.status(self.token)
        changed=replace(pressured,source_kind='custom')
        with patch.object(self.client,'observability',return_value=changed):second=self.broker.status(self.token)
        self.assertEqual(second['diagnostics']['findings'],first['diagnostics']['findings'])
        self.assertEqual(second['diagnostics']['accounting']['live']['rejected'],1)
        self.assertEqual(second['acquisition']['source_kind'],'custom')
