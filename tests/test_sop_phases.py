import hashlib,json,unittest
from unittest.mock import patch
from tests.test_doubao_sentence_asr import SentenceASRTests
from liveclip.clipping_sop import StepJournal,REQUIRED_CHECKS
import liveclip.doubao_clips as pipeline


class PhasedExecutionTests(unittest.TestCase):
    def setUp(self):
        self.f=SentenceASRTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.sha=hashlib.sha256(self.f.source.read_bytes()).hexdigest()
        proof=self.f.root/'source_proof.json';proof.write_text(json.dumps({'source_sha256':self.sha}))
        self.j=StepJournal(self.f.root/'steps.json')
        for step in range(1,7):self.j.record(step,{key:True for key in REQUIRED_CHECKS[step]},[proof])

    def choices(self,complete=True):
        return {'clips':[{'start':1,'end':19,'reason':'完整商品讲解','first_words':'面料柔软','last_words':'版型宽松',
                          'semantic_complete':complete,'semantic_evidence':'面料柔软，版型宽松构成完整说明'}]}

    def detection(self):
        return type('Result',(),{'stderr':'silence_start: 0.8\nsilence_end: 1.1\nsilence_start: 18.8\nsilence_end: 19.5\n'})()

    def test_semantic_phase_stops_before_crop_and_review_needs_step_seven(self):
        with self.f.transport([self.f.transcript(),self.choices()]) as calls:
            with patch.object(pipeline.subprocess,'run',return_value=self.detection()):
                result=pipeline.run(self.f.source,self.f.output,registry=self.f.registry,phase='semantic',sop_state=self.j.path)
            self.assertEqual(result['status'],'semantic_ready');self.assertEqual(len(calls),2)
            self.assertFalse((self.f.output/'candidate_00').exists())
            with self.assertRaisesRegex(RuntimeError,'Previous SOP step'):
                pipeline.run(self.f.source,self.f.output,registry=self.f.registry,phase='review',sop_state=self.j.path)
            self.assertEqual(len(calls),2)
        # A source-bound step-seven result admits the next phase, but does not
        # admit exporting before the independent step-eight checkpoint.
        self.j.record(7,{key:True for key in REQUIRED_CHECKS[7]},[self.f.output/'semantic_result.json'])
        with self.assertRaises(RuntimeError):
            pipeline.run(self.f.source,self.f.output,registry=self.f.registry,phase='export',sop_state=self.j.path)

    def test_missing_semantic_fields_is_incomplete_not_unsuitable(self):
        choices=self.choices();choices['clips'][0].pop('semantic_complete')
        with self.f.transport([self.f.transcript(),choices]) as calls:
            with patch.object(pipeline.subprocess,'run',return_value=self.detection()):
                result=pipeline.run(self.f.source,self.f.output,registry=self.f.registry,phase='semantic',sop_state=self.j.path)
            self.assertEqual(result['status'],'review_incomplete');self.assertEqual(len(calls),2)
            self.assertEqual(result['rejected'],[])

    def test_bad_timing_rejects_only_that_candidate_and_gate_rechecks_it(self):
        from liveclip.temporal_pilot.gates import semantic_gate
        choices=self.choices();valid=choices['clips'][0]
        choices['clips']=[{**valid,'last_words':'不存在的原文'},valid]
        with self.f.transport([self.f.transcript(),choices]) as calls:
            with patch.object(pipeline.subprocess,'run',return_value=self.detection()):
                result=pipeline.run(self.f.source,self.f.output,registry=self.f.registry,phase='semantic',sop_state=self.j.path)
            self.assertEqual(result['status'],'semantic_ready')
            self.assertEqual([c['candidate_index'] for c in result['semantic_candidates']],[1])
            self.assertEqual(result['semantic_candidates'][0]['start'],1.06)
            self.assertEqual(result['rejected'][0]['candidate_index'],0)
            self.assertEqual(len(calls),2)
        job={'output':str(self.f.output),'sop_state':str(self.j.path),'source_sha256':self.sha}
        semantic_gate(job)
        # Forging admission of the rejected interval must still be blocked.
        p=self.f.output/'semantic_result.json';v=json.loads(p.read_text())
        v['candidates'].append({**choices['clips'][0],'candidate_index':0})
        p.write_text(json.dumps(v));result['semantic_candidates']=v['candidates']
        (self.f.output/'review_report.json').write_text(json.dumps(result))
        with self.assertRaises(ValueError):semantic_gate(job)

    def test_all_bad_timings_produce_no_qualifying_clips(self):
        choices=self.choices();choices['clips'][0].update(last_words='不存在的原文')
        with self.f.transport([self.f.transcript(),choices]):
            with patch.object(pipeline.subprocess,'run',return_value=self.detection()):
                result=pipeline.run(self.f.source,self.f.output,registry=self.f.registry,phase='semantic',sop_state=self.j.path)
        self.assertEqual(result['status'],'no_qualifying_clips')
        self.assertEqual(result['semantic_candidates'],[])
        self.assertEqual(len(result['rejected']),1)

    def test_zero_quota_report_is_versioned_and_can_resume_without_rebilling(self):
        from liveclip.daily_clip_limit import DailyClipLimit
        q=DailyClipLimit(self.f.registry.parent/'daily_clip_exports.sqlite3');r=q.reserve('other',50)
        with self.f.transport([]) as calls:
            result=pipeline.run(self.f.source,self.f.output,registry=self.f.registry,phase='semantic',sop_state=self.j.path)
            self.assertEqual(result['status'],'daily_limit_reached');self.assertEqual(calls,[])
            self.assertEqual(result['pipeline_revision'],pipeline.PIPELINE_REVISION)
        q.complete('other',r['day'],[])
        with self.f.transport([self.f.transcript(),{'clips':[]}]) as calls:
            result=pipeline.run(self.f.source,self.f.output,registry=self.f.registry,phase='semantic',sop_state=self.j.path)
            self.assertEqual(result['status'],'no_qualifying_clips');self.assertEqual(len(calls),2)

class QuoteRejectionTests(PhasedExecutionTests):
    def test_mismatched_quote_rejects_only_candidate_and_requires_rejection_proof(self):
        from liveclip.temporal_pilot.gates import semantic_gate
        choices=self.choices();valid=choices['clips'][0]
        choices['clips']=[{**valid,'last_words':'不存在的原文'},valid]
        with self.f.transport([self.f.transcript(),choices]):
            with patch.object(pipeline.subprocess,'run',return_value=self.detection()):
                result=pipeline.run(self.f.source,self.f.output,registry=self.f.registry,phase='semantic',sop_state=self.j.path)
        self.assertEqual(result['status'],'semantic_ready')
        self.assertEqual([c['candidate_index'] for c in result['semantic_candidates']],[1])
        self.assertEqual(result['rejected'][0]['candidate'],choices['clips'][0])
        job={'output':str(self.f.output),'sop_state':str(self.j.path),'source_sha256':self.sha}
        semantic_gate(job)
        result['rejected']=[]
        (self.f.output/'review_report.json').write_text(json.dumps(result))
        with self.assertRaises(ValueError):semantic_gate(job)
