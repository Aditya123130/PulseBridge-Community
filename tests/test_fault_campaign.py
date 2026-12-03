"""Literal decoded fault-model expectations, independent of implementation."""
from pathlib import Path
import random
import tempfile
import unittest
from pi import FaultCampaign, FaultSession, ReplaySource, ReplayConfig
from replay_fixtures import capture


class FaultCampaignTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory();self.addCleanup(self.folder.cleanup)
        self.path=capture(Path(self.folder.name)/'source',(42,42,100))

    def run_campaign(self,campaign,config=None):
        session=FaultSession(ReplaySource(self.path),campaign=campaign,config=config)
        self.addCleanup(session.close)
        session.prepare();session.start();events=[]
        while (event:=session.read(2)) is not None:events.append(event)
        return session,events

    def test_no_fault_campaign_preserves_original_projection(self):
        state=random.getstate()
        session,events=self.run_campaign(FaultCampaign(model='none',seed=7))
        self.assertEqual([(e.original.seq,e.effective_ns,e.payload['symbol']) for e in events],
                         [(1,42,'event-1'),(2,42,'event-2'),(3,100,'event-3')])
        self.assertEqual([e.elapsed_ns for e in events],[0,0,58])
        self.assertTrue(all(e.derived for e in events))
        self.assertEqual(random.getstate(),state)
        status=session.status()
        self.assertEqual((status.source_eligible,status.source_unmodified,status.source_omitted),(3,3,0))
        self.assertEqual((status.eligible,status.admitted,status.delivered,status.pending),(3,3,3,0))
        self.assertTrue(status.complete)

    def test_omission_keeps_explicit_source_disposition(self):
        session,events=self.run_campaign(FaultCampaign(model='omit',seed=0,target_sequences=(1,3)))
        self.assertEqual([e.original.seq for e in events],[2])
        status=session.status()
        self.assertEqual((status.source_unmodified,status.source_omitted,status.source_unvisited),(1,2,0))
        self.assertEqual((status.planned_outputs,status.delivered,status.not_executed),(1,1,0))
        self.assertEqual([d.source_seq for d in status.decisions],[1,3])

    def test_duplicates_have_distinct_output_identity_and_original_provenance(self):
        session,events=self.run_campaign(FaultCampaign(model='duplicate',seed=8,target_sequences=(2,),extra_copies=2))
        self.assertEqual([(e.original.seq,e.copy_index,e.output_sequence) for e in events],
                         [(1,0,1),(2,0,2),(2,1,3),(2,2,4),(3,0,5)])
        self.assertEqual(len({e.output_id for e in events}),5)
        self.assertEqual([e.original.logical_ns for e in events],[42,42,42,42,100])
        self.assertEqual(session.status().source_duplicated,1)
        self.assertEqual(session.status().duplicates_admitted,2)
        self.assertEqual(session.status().planned_duplicates,2)

    def test_alteration_retains_original_value_and_immutable_derived_payload(self):
        campaign=FaultCampaign(model='alter',seed=0,target_sequences=(1,),movement_delta=250000)
        session,events=self.run_campaign(campaign)
        self.assertEqual([e.payload['movement_micro_pct'] for e in events],[-1000000,-1250000,-1250000])
        self.assertEqual(events[0].original.payload['movement_micro_pct'],-1250000)
        self.assertEqual(session.status().source_altered,1)
        with self.assertRaises(TypeError):events[0].payload['movement_micro_pct']=0

    def test_invalid_and_unsupported_configuration_is_rejected(self):
        for values in ({'model':'delay'},{'model':'reorder'},{'seed':True},{'seed':-1},
                       {'probability_ppm':1000001},{'max_outputs':0},{'extra_copies':5},
                       {'model':'none','movement_delta':1},{'target_sequences':(1,1)},
                       {'target_sequences':(True,)},{'max_history':1025},{'version':2}):
            with self.subTest(values=values),self.assertRaises(ValueError):FaultCampaign(**values)

    def test_zero_probability_and_zero_affected_budget_are_no_fault_controls(self):
        for campaign in (FaultCampaign(model='omit',seed=1,probability_ppm=0),
                         FaultCampaign(model='omit',seed=1,max_affected=0)):
            with self.subTest(campaign=campaign):
                session,events=self.run_campaign(campaign)
                self.assertEqual([e.original.seq for e in events],[1,2,3])
                self.assertEqual(session.status().source_omitted,0)

    def test_public_derived_event_detaches_mutable_payload_constructor_input(self):
        from dataclasses import replace
        _,events=self.run_campaign(FaultCampaign(model='none',seed=0))
        payload={'nested':{'values':[1,2]}}
        value=replace(events[0],payload=payload)
        payload['nested']['values'].append(3)
        self.assertEqual(value.payload['nested']['values'],(1,2))
        with self.assertRaises(TypeError):value.payload['nested']['changed']=True
        with self.assertRaises(TypeError):replace(events[0],payload=[])


if __name__=='__main__':unittest.main()
