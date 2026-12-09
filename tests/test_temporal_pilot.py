import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest


class PilotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_identity_does_not_change_with_policy_version(self):
        from liveclip.temporal_pilot.contracts import identity
        self.assertEqual(identity('a'*64, 'model'), identity('a'*64, 'model'))
        self.assertNotEqual(identity('a'*64, 'model'), identity('b'*64, 'model'))
        with self.assertRaises(ValueError): identity('../oops', 'model')

    def test_owner_blocks_legacy_even_with_same_output(self):
        from liveclip.source_runs import claim_owner, assert_owner, bind_source_run
        db = self.root/'runs.db'; output = self.root/'out'
        claim_owner(db, 'a'*64, 'model', output, 'pilot-1')
        claim_owner(db, 'a'*64, 'model', output, 'pilot-1')
        with self.assertRaises(RuntimeError): assert_owner(db, 'a'*64, 'model', None)
        with self.assertRaises(RuntimeError): bind_source_run(db, 'a'*64, 'model', output)
        bind_source_run(db, 'a'*64, 'model', output, owner='pilot-1')
        with self.assertRaises(RuntimeError): claim_owner(db, 'a'*64, 'model', output, 'pilot-2')

    def test_cannot_claim_existing_paid_run(self):
        from liveclip.source_runs import claim_owner, bind_source_run
        db = self.root/'runs.db'; output = self.root/'out'
        bind_source_run(db, 'a'*64, 'model', output)
        with self.assertRaises(RuntimeError): claim_owner(db, 'a'*64, 'model', output, 'pilot-1')

    def test_unknown_cache_blocks_but_complete_cache_can_resume(self):
        from liveclip.temporal_pilot.gates import check_caches
        cache = self.root/'model_cache'; cache.mkdir()
        p = cache/'request.json'
        p.write_text(json.dumps({'status':'sending'}))
        with self.assertRaisesRegex(ValueError, 'reconciliation'): check_caches(self.root)
        p.write_text(json.dumps({'status':'complete','decision':{'clips':[]}}))
        check_caches(self.root)

    def test_journal_replay_idempotent_and_changes_block(self):
        from liveclip.temporal_pilot.gates import append_gate
        from liveclip.clipping_sop import REQUIRED_CHECKS
        proof = self.root/'proof.json'; proof.write_text('{}')
        journal = self.root/'steps.json'
        append_gate(journal, 1, [proof])
        before = journal.read_bytes()
        append_gate(journal, 1, [proof])
        self.assertEqual(before, journal.read_bytes())
        proof.write_text('{"changed":true}')
        with self.assertRaises(ValueError): append_gate(journal, 1, [proof])
        self.assertEqual(json.loads(journal.read_text())['status'], 'running')

    def test_missing_files_and_symlinks_rejected(self):
        from liveclip.temporal_pilot.contracts import local_file
        with self.assertRaises(ValueError): local_file(self.root/'missing', self.root)
        real=self.root/'real'; real.write_text('x')
        link=self.root/'link'; link.symlink_to(real)
        with self.assertRaises(ValueError): local_file(link,self.root)

    def test_unrecorded_publication_is_not_guessed(self):
        from liveclip.temporal_pilot.gates import reconcile_exports
        output=self.root/'out'; (output/'clips').mkdir(parents=True)
        final=output/'clips/clip_01.mp4'; final.write_bytes(b'published')
        sha=hashlib.sha256(final.read_bytes()).hexdigest()
        report={'accepted':[{'publish_intent':{'sha256':sha,'day':'2026-12-02','path':str(final)}}]}
        with self.assertRaisesRegex(ValueError,'publication'): reconcile_exports(report, output, self.root/'quota.db')
        self.assertNotIn('sha256',report['accepted'][0])

    def test_job_requires_manifest_paths_and_fixed_model(self):
        from liveclip.temporal_pilot.contracts import parse_job
        with self.assertRaises(ValueError): parse_job({'source':'/tmp/nope'}, self.root)

if __name__ == '__main__': unittest.main()

class SemanticGateTests(unittest.TestCase):
    def test_real_cached_semantic_result_passes_and_tampering_fails(self):
        from tests.test_sop_phases import PhasedExecutionTests
        from liveclip.temporal_pilot.gates import semantic_gate
        import liveclip.doubao_clips as pipeline
        f=PhasedExecutionTests();f.setUp();self.addCleanup(f.doCleanups)
        with f.f.transport([f.f.transcript(),{'clips':[]}]):
            pipeline.run(f.f.source,f.f.output,registry=f.f.registry,phase='semantic',sop_state=f.j.path)
        job={'output':str(f.f.output),'sop_state':str(f.j.path),'source_sha256':f.sha}
        semantic_gate(job);semantic_gate(job)
        p=f.f.output/'source_transcript.json';v=json.loads(p.read_text());v['transcript']='changed';p.write_text(json.dumps(v))
        with self.assertRaises(ValueError):semantic_gate(job)

    def test_completed_business_task_cannot_be_reset_by_admission(self):
        from liveclip.temporal_pilot.store import Store
        with tempfile.TemporaryDirectory() as d:
            store=Store(d);job={'id':'task'};store.register(job);store.update('task','complete',{'result':'proof'})
            store.update('task','ok',{'step':'admit'})
            self.assertEqual(store.get('task')['status'],'complete')

class PauseRecoveryTests(unittest.TestCase):
    def test_pause_before_network_is_resumable_and_not_charged(self):
        from tests.test_doubao_sentence_asr import SentenceASRTests
        from liveclip.doubao_audio import review_cached
        from liveclip.model import Client
        from liveclip.workflow_locks import WorkflowHeld
        from liveclip.temporal_pilot.gates import check_caches
        f=SentenceASRTests();f.setUp();self.addCleanup(f.doCleanups)
        checks=[]
        def pause_after_queue():
            checks.append(1)
            if len(checks)==2:raise WorkflowHeld('pause')
        cache=f.output/'model_cache'
        with f.transport([{'clips':[]}]) as calls:
            with self.assertRaises(WorkflowHeld):review_cached(Client('doubao'),'p',None,cache,before_submit=pause_after_queue)
            self.assertEqual(calls,[])
            check_caches(f.output)
            self.assertEqual(review_cached(Client('doubao'),'p',None,cache),{'clips':[]})
            self.assertEqual(len(calls),1)

    def test_pipeline_pause_does_not_mark_failed(self):
        from tests.test_sop_phases import PhasedExecutionTests
        from liveclip.workflow_locks import WorkflowHeld
        from unittest.mock import patch
        import liveclip.doubao_clips as pipeline
        f=PhasedExecutionTests();f.setUp();self.addCleanup(f.doCleanups)
        with patch.object(pipeline,'_semantic_phase',side_effect=WorkflowHeld('pause')):
            with self.assertRaises(WorkflowHeld):pipeline.run(f.f.source,f.f.output,registry=f.f.registry,phase='semantic',sop_state=f.j.path)
        self.assertNotEqual(json.loads((f.f.output/'review_report.json').read_text())['status'],'failed')

class ReviewFixTests(unittest.TestCase):
    def test_parent_traversal_rejected(self):
        from liveclip.temporal_pilot.contracts import local_file
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'root';root.mkdir();outside=Path(d)/'outside';outside.write_text('x')
            with self.assertRaises(ValueError):local_file(root/'..'/'outside',root)

    def test_empty_review_without_candidate_receipts_is_not_success(self):
        from liveclip.temporal_pilot.gates import review_gate,append_gate
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);proof=root/'proof.json';proof.write_text('{}');journal=root/'steps.json'
            for step in range(1,8):append_gate(journal,step,[proof])
            report={'source_sha256':'a'*64,'accepted':[],'rejected':[],'semantic_candidates':[{'candidate_index':0,'start':1,'end':19}]}
            (root/'review_report.json').write_text(json.dumps(report))
            (root/'review_result.json').write_text(json.dumps({'source_sha256':'a'*64,'accepted':[],'rejected':[]}))
            with self.assertRaises(ValueError):review_gate({'output':str(root),'sop_state':str(journal),'source_sha256':'a'*64})
            self.assertEqual(len(json.loads(journal.read_text())['steps']),7)

class CachedResponseRecoveryTests(unittest.TestCase):
    def test_completed_response_recovers_without_network(self):
        from liveclip.temporal_pilot.gates import check_caches
        from liveclip.temporal_pilot.contracts import MODEL
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);cache=root/'model_cache';cache.mkdir();p=cache/'key.json'
            original={'status':'sending','model':MODEL,'response':{'status':'completed','model':MODEL,'output':[{'content':[{'type':'output_text','text':'{"clips":[]}'}]}]}}
            p.write_text(json.dumps(original));check_caches(root)
            self.assertEqual(json.loads(p.read_text())['decision'],{'clips':[]})
            self.assertEqual(json.loads(p.read_text())['status'],'complete')

class FullGateAdapterTests(unittest.TestCase):
    def test_real_pipeline_evidence_passes_review_gate(self):
        from tests.test_sop_phases import PhasedExecutionTests
        from liveclip.temporal_pilot.gates import semantic_gate,review_gate
        import liveclip.doubao_clips as pipeline
        from unittest.mock import patch
        f=PhasedExecutionTests();f.setUp();self.addCleanup(f.doCleanups)
        job={'output':str(f.f.output),'sop_state':str(f.j.path),'source_sha256':f.sha}
        with f.f.transport([f.f.transcript(),f.choices()]):
            with patch.object(pipeline.subprocess,'run',return_value=f.detection()):
                pipeline.run(f.f.source,f.f.output,registry=f.f.registry,phase='semantic',sop_state=f.j.path)
        semantic_gate(job)
        folder=f.f.output/'candidate_00';folder.mkdir();(folder/'audio.wav').write_bytes(b'audio')
        for i in range(19):(folder/f'{i:03d}.jpg').write_bytes(b'image')
        exact={'transcript':'这件衣服的面料柔软，版型宽松。','accept':True,'boundary_complete':True,
               'boundary_reason':'完整','reason':'完整商品讲解','candidate':{'first_id':0,'last_id':0,'kind':'product_explanation',
               'complete':True,'product':'衣服','facts':[{'type':'material','quote':'面料柔软'},{'type':'fit','quote':'版型宽松'}],
               'information_score':4,'completeness_score':5,'filler_ratio':0,'reason':'两个商品事实'},
               'visual_review':{'matches_product':True,'complete':True,'product_visible_ratio':1,'empty_ratio':0,'reason':'商品清晰'}}
        with f.f.transport([exact]):
            result=pipeline.run(f.f.source,f.f.output,registry=f.f.registry,phase='review',sop_state=f.j.path)
        self.assertEqual(result['status'],'review_ready')
        review_gate(job);review_gate(job)
        self.assertEqual(len(json.loads(f.j.path.read_text())['steps']),8)
        (folder/'audio.wav').write_bytes(b'changed')
        with self.assertRaises(ValueError):review_gate(job)
