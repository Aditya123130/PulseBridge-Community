from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from pi import FaultCampaign, FaultSession, ReplaySource, ReplayConfig, ReplayError
import pi.faults as faults
from replay_fixtures import capture


class FaultBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory();self.addCleanup(self.directory.cleanup)
        self.path=capture(Path(self.directory.name)/'source',tuple(range(1,11)))

    def session(self,campaign=None,**kwargs):
        s=FaultSession(ReplaySource(self.path),campaign=campaign or FaultCampaign(),**kwargs)
        self.addCleanup(s.close);return s

    def check(self,s):
        t=s.status()
        self.assertEqual(t.source_eligible,t.source_unvisited+t.source_unmodified+t.source_omitted+t.source_altered+t.source_duplicated)
        self.assertEqual(t.planned_outputs,t.not_executed+t.admitted)
        self.assertEqual(t.admitted,t.delivered+t.discarded+t.pending)

    def consume(self,s):
        s.prepare();s.start();values=[]
        while (event:=s.read(2)) is not None:values.append(event)
        self.check(s);self.assertTrue(s.status().complete);return values

    def test_fixed_seed_vectors_do_not_depend_on_runtime_random(self):
        # Independently calculated SHA-256 domain + big-endian seed/seq vectors.
        vectors={0:[2],1:[2,3,4],42:[5,7,9]}
        for seed,omitted in vectors.items():
            with self.subTest(seed=seed):
                s=self.session(FaultCampaign(model='omit',seed=seed,probability_ppm=500000))
                events=self.consume(s)
                self.assertEqual([e.original.seq for e in events],[i for i in range(1,11) if i not in omitted])
                self.assertEqual([d.source_seq for d in s.status().decisions],omitted)

    def test_ranges_targets_and_affected_cap_apply_in_source_order(self):
        c=FaultCampaign(model='omit',seed=0,target_sequences=(9,1,5),max_affected=2)
        self.assertEqual(c.target_sequences,(1,5,9))
        s=self.session(c);events=self.consume(s)
        self.assertEqual([e.original.seq for e in events],[2,3,4,6,7,8,9,10])
        s=self.session(FaultCampaign(model='omit',seed=0,first_sequence=2,last_sequence=8,first_logical_ns=3,last_logical_ns=5))
        self.assertEqual([e.original.seq for e in self.consume(s)],[1,2,6,7,8,9,10])

    def test_empty_single_and_all_omitted_outputs_have_exact_counts(self):
        for times in ((),(42,)):
            capture(self.path,times)
            for model in ('none','omit','duplicate'):
                with self.subTest(times=times,model=model):
                    s=self.session(FaultCampaign(model=model,seed=0));events=self.consume(s)
                    expected=0 if model=='omit' else len(times)*(2 if model=='duplicate' else 1)
                    self.assertEqual(len(events),expected)
                    if not events:self.assertIsNone(s.status().logical_ns)

    def test_amplification_and_source_limits_reject_before_qualification(self):
        for c in (FaultCampaign(model='duplicate',seed=0,extra_copies=4,max_outputs=49),
                  FaultCampaign(model='none',seed=0,max_source_records=9)):
            s=self.session(c)
            with self.subTest(c=c),self.assertRaises(ReplayError):s.prepare()
            self.assertEqual(s.status().admitted,0)
            self.assertFalse(s.status().complete)

    def test_maximum_supported_amplification_is_five_outputs_per_source(self):
        s=self.session(FaultCampaign(model='duplicate',seed=0,extra_copies=4,max_outputs=50))
        values=self.consume(s)
        self.assertEqual(len(values),50)
        self.assertEqual(s.status().duplicates_admitted,40)
        self.assertEqual(len({e.output_id for e in values}),50)
        self.assertEqual([e.copy_index for e in values[:5]],[0,1,2,3,4])

    def test_derived_envelope_byte_budget_is_checked_before_ready(self):
        s=self.session(config=ReplayConfig(max_pending_bytes=700))
        with self.assertRaises(ReplayError):s.prepare()
        self.assertEqual(s.status().admitted,0)
        self.assertFalse(s.status().complete)

    def test_altered_integer_overflow_rejects_without_mutating_input(self):
        original=self.path.read_bytes()
        s=self.session(FaultCampaign(model='alter',seed=0,movement_delta=-(1<<63)))
        with self.assertRaises(ReplayError):s.prepare()
        self.assertEqual(self.path.read_bytes(),original)
        self.assertEqual(s.status().admitted,0)

    def test_bounded_history_does_not_omit_complete_decision_digest(self):
        c=FaultCampaign(model='omit',seed=0,max_history=2)
        s=self.session(c);self.consume(s)
        self.assertEqual(len(s.status().decisions),2)
        digest=s.status().plan_decision_sha256
        s=self.session(FaultCampaign(model='omit',seed=0,max_history=0));self.consume(s)
        self.assertEqual(s.status().decisions,())
        self.assertEqual(s.status().plan_decision_sha256,digest)
        self.assertEqual(s.status().source_omitted,10)

    def test_campaign_mapping_is_strict_and_detached_from_input(self):
        values={'model':'omit','seed':3,'target_sequences':[1,2]}
        c=FaultCampaign.from_dict(values);values['target_sequences'].append(3)
        self.assertEqual(c.target_sequences,(1,2))
        self.assertEqual(FaultCampaign.from_dict(c.to_dict()).spec_sha256,c.spec_sha256)
        for bad in ({'rules':[]},{'expression':'1+1'},[],{'seed':float('nan')},
                    {'first_sequence':4,'last_sequence':3},{'first_logical_ns':4,'last_logical_ns':3},
                    {'campaign_id':'invalid'},{'target_sequences':list(range(1,1026))}):
            with self.subTest(bad=bad),self.assertRaises(ValueError):FaultCampaign.from_dict(bad)

    def test_owner_campaign_binding_cannot_be_reassigned_after_preparation(self):
        c=FaultCampaign(model='omit',seed=0,target_sequences=(1,))
        s=self.session(c);s.prepare()
        with self.assertRaises(AttributeError):s.campaign=FaultCampaign(model='duplicate',seed=2)
        s.start();values=[]
        while (event:=s.read(2)) is not None:values.append(event)
        self.assertTrue(all(e.campaign_id==c.campaign_id and e.spec_sha256==c.spec_sha256 for e in values))
        self.assertEqual([e.original.seq for e in values],list(range(2,11)))

    def test_preflight_failure_explicitly_closes_source_iterator(self):
        import pi.replay_source as sources
        opened=[]
        original=sources._PreparedSource.records
        class Retained:
            def __init__(self,iterator):self.iterator=iterator;self.closed=False
            def __iter__(self):return self
            def __next__(self):return next(self.iterator)
            def close(self):self.closed=True;self.iterator.close()
        def tracked(prepared,event):
            value=Retained(original(prepared,event));opened.append(value);return value
        s=self.session(config=ReplayConfig(max_pending_bytes=1))
        # Original replay validation rejects this before fault preflight. Use a
        # budget that accepts original source lines but rejects derived envelopes.
        s=self.session(config=ReplayConfig(max_pending_bytes=700))
        with patch.object(sources._PreparedSource,'records',tracked):
            with self.assertRaises(ReplayError):s.prepare()
        self.assertTrue(opened)
        self.assertTrue(all(item.closed for item in opened),'preflight must not rely on generator GC')


if __name__=='__main__':unittest.main()
