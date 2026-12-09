import unittest
from liveclip import quality_pipeline as q
from liveclip.policy import validate_candidate

class QualityTests(unittest.TestCase):
    def test_windows_cover_tail_and_overlap(self):
        self.assertEqual(q.windows(125),[(0,75),(60,125),(120,125)])
    def test_ids_determine_time_not_model_seconds(self):
        words=[{'id':0,'start':100.,'end':101.,'word':'面料'},{'id':1,'start':101.,'end':102.,'word':'柔软。'}]
        c=q.resolve({'first_id':0,'last_id':1,'reason':'明确面料','semantic_complete':True},words,130)
        self.assertEqual(c['start'],99.9);self.assertEqual(c['end'],102.15)
        with self.assertRaises(ValueError):q.resolve({'first_id':0,'last_id':2,'semantic_complete':True},words,130)
    def test_dedup_does_not_let_front_of_source_fill_every_slot(self):
        rows=[{'start':i,'end':i+10,'window':0} for i in (0,1,20)]+[{'start':300,'end':312,'window':5}]
        chosen=q.choose(rows,2)
        self.assertEqual([c['start'] for c in chosen],[0,300])
    def test_repair_is_bounded_and_must_change_media(self):
        c={'start':10.,'end':20.}
        r=q.repair_bounds(c,[(9,9.5),(22,23)],40)
        self.assertLessEqual(r['end']-r['start'],30)
        self.assertGreater(r['end'],20)
        with self.assertRaises(ValueError):q.repair_bounds(c,[],40)
    def test_single_fact_explicit_policy_keeps_legacy_strict(self):
        c={'kind':'product_explanation','complete':True,'product':'外套','first_id':0,'last_id':0,'facts':[{'type':'material','quote':'面料柔软亲肤'}],'information_score':4,'completeness_score':5,'filler_ratio':0}
        segments=[{'id':0,'start':0,'end':10,'text':'这件外套面料柔软亲肤。'}]
        with self.assertRaises(ValueError):validate_candidate(c,segments,20)
        self.assertEqual(validate_candidate(c,segments,20,min_facts=1)['end'],10)
        with self.assertRaises(ValueError):validate_candidate({**c,'facts':[]},segments,20,min_facts=1)

class ReviewSafetyTests(unittest.TestCase):
    def test_missing_boundary_evidence_cannot_be_repaired_as_content(self):
        from liveclip.quality_run import assess
        from liveclip.doubao_clips import ReviewIncomplete
        with self.assertRaises(ReviewIncomplete):assess({'transcript':'这件衣服很柔软'}, {'start':0,'end':10},20)
    def test_repair_cannot_exceed_thirty_seconds(self):
        with self.assertRaises(ValueError):q.repair_bounds({'start':10,'end':39},[(8,9),(41,42)],60)
    def test_invalid_word_time_rejected(self):
        with self.assertRaises(ValueError):q.resolve({'first_id':0,'last_id':0,'semantic_complete':True},[{'id':0,'word':'衣服','start':float('nan'),'end':10}],20)

class EvidenceTests(unittest.TestCase):
    def test_each_window_requires_its_own_prompt_receipt(self):
        import tempfile,json,hashlib
        from pathlib import Path
        from liveclip.quality_run import selection_receipt
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'model_cache').mkdir()
            decision={'clips':[]}
            (p/'model_cache/r.json').write_text(json.dumps({'status':'complete','decision':decision,'audio_sha256':None,'prompt_sha256':hashlib.sha256(b'window A').hexdigest()}))
            self.assertEqual(selection_receipt(p,decision,'window A').name,'r.json')
            with self.assertRaises(ValueError):selection_receipt(p,decision,'window B')
    def test_missing_tail_window_cannot_be_reported_as_full_coverage(self):
        from liveclip.quality_run import verify_selection
        from pathlib import Path
        with self.assertRaises(ValueError):verify_selection({'duration':125,'coverage':[{'start':0,'end':75}]},[],Path('/unused'),{'duration':125})
    def test_processor_is_frozen_in_job_contract(self):
        import tempfile
        from pathlib import Path
        from liveclip.temporal_pilot.contracts import parse_job,MODEL,REVISION
        with tempfile.TemporaryDirectory() as d:
            p=Path(d).resolve();(p/'s.mp4').write_bytes(b'x');(p/'s.json').write_text('{}')
            v={'source':str(p/'s.mp4'),'sop_state':str(p/'s.json'),'source_sha256':'a'*64,'model':MODEL,'pipeline_revision':REVISION}
            self.assertNotIn('processor',parse_job(v,p))
            self.assertEqual(parse_job({**v,'processor':'audio_grounded_v1'},p)['processor'],'audio_grounded_v1')
            with self.assertRaises(ValueError):parse_job({**v,'processor':'unknown'},p)

class TemporalQualityGateTests(unittest.TestCase):
    def test_missing_phase_evidence_stops_review_and_export(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from liveclip.temporal_pilot.quality_adapter import execute
        with tempfile.TemporaryDirectory() as d:
            job={'output':d,'sop_state':str(Path(d)/'missing.json'),'source_sha256':'a'*64}
            for phase in ('review','export'):
                with patch('liveclip.quality_run.'+phase,side_effect=AssertionError('Phase must not start')):
                    with self.assertRaises(FileNotFoundError):execute(job,phase)
    def test_json_list_evidence_is_hashed_without_claiming_source_identity(self):
        import tempfile,json
        from pathlib import Path
        from liveclip.clipping_sop import StepJournal,REQUIRED_CHECKS,require_phase_gate
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);proof=p/'proof.json';proof.write_text(json.dumps({'source_sha256':'a'*64}));gaps=p/'gaps.json';gaps.write_text('[[1,2]]');journal=p/'steps.json'
            for step in range(1,8):StepJournal(journal).record(step,{k:True for k in REQUIRED_CHECKS[step]},[proof,gaps])
            self.assertTrue(require_phase_gate(journal,'review','a'*64))
            gaps.write_text('[[3,4]]')
            with self.assertRaises(RuntimeError):require_phase_gate(journal,'review','a'*64)

class PauseTests(unittest.TestCase):
    def test_runtime_check_respects_detector_pause(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from liveclip.temporal_pilot.discovery import Discovery
        from liveclip.quality_run import check_runtime
        from liveclip.workflow_locks import WorkflowHeld
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);Discovery(root).set_mode('paused')
            with patch('liveclip.quality_run.ROOT',root):
                with self.assertRaises(WorkflowHeld):check_runtime()

class ReviewResumeTests(unittest.TestCase):
    def test_terminal_report_without_snapshot_recovers_without_model_requests(self):
        import tempfile,json
        from pathlib import Path
        from unittest.mock import patch
        from liveclip import quality_run as run
        with tempfile.TemporaryDirectory() as d:
            out=Path(d);selected={'source':'source.mp4','source_sha256':'a'*64,'model':'model','duration':360,'candidates':[]}
            report={'status':'no_qualifying_clips','source':'source.mp4','source_sha256':'a'*64,'model':'model','quality_version':q.VERSION,'source_duration':360,'accepted':[],'rejected':[],'attempts':[],'processed':[]}
            for name,value in [('selection.json',selected),('quiet_gaps.json',[]),('review_report.json',report)]: (out/name).write_text(json.dumps(value))
            with patch.object(run,'selection',return_value=selected),patch.object(run,'review_cached',side_effect=AssertionError('No repeat payment')):
                self.assertEqual(run.review(out,out,out)['status'],'no_qualifying_clips')
            self.assertEqual(json.loads((out/'review_result.json').read_text()),report)
            report['model']='wrong'
            with self.assertRaises(ValueError):run.verify_reviews(out,report)

class AdapterIntegrationTests(unittest.TestCase):
    def test_historical_cached_empty_selection_advances_gates_and_replays_without_requests(self):
        import json,wave
        from contextlib import nullcontext
        from unittest.mock import patch
        from tests.test_doubao_sentence_asr import SentenceASRTests
        from liveclip.temporal_pilot.quality_adapter import execute
        from liveclip.clipping_sop import StepJournal,REQUIRED_CHECKS,digest,require_phase_gate
        from liveclip import quality_run as run
        f=SentenceASRTests();f.setUp();self.addCleanup(f.doCleanups)
        wav=f.output/'source_audio.wav'
        with wave.open(str(wav),'wb') as w:
            w.setnchannels(1);w.setsampwidth(2);w.setframerate(16000);w.writeframes(b'\0'*(360*16000*2))
        sha=digest(f.source);journal=f.root/'steps.json';proof=f.root/'proof.json';proof.write_text(json.dumps({'source_sha256':sha}))
        for step in range(1,7):StepJournal(journal).record(step,{k:True for k in REQUIRED_CHECKS[step]},[proof])
        (f.output/'local_words.json').write_text(json.dumps({'status':'complete','source_sha256':sha,'audio_sha256':digest(wav),'words':[{'start':1,'end':2,'word':'衣服'}]}))
        job={'output':str(f.output),'source':str(f.source),'source_sha256':sha,'model':'doubao-seed-2-0-mini-260428','sop_state':str(journal),'root':str(f.root)}
        with f.transport([{'clips':[]}]),patch.object(run,'ROOT',f.root),patch('liveclip.doubao_audio.request_slot',side_effect=lambda *a,**k:nullcontext()):
            # Freeze a legacy selection first; the adapter may replay it but must not create new Whisper selections.
            from liveclip.temporal_pilot.quality_adapter import prepare_audio
            prepare_audio(job);run.selection(f.output,f.output/'local_words.json',f.output/'quality_v1')
            for step in ('semantic','verify_semantic','review'):self.assertEqual(execute(job,step)['status'],'ok')
            self.assertEqual(execute(job,'verify_review')['status'],'no_qualifying_clips')
            require_phase_gate(journal,'export',sha)
            self.assertEqual(execute(job,'verify_review')['status'],'no_qualifying_clips')
        from liveclip import llm_prompts
        identity=json.loads((f.output/'quality_v1/identity.json').read_text())
        self.assertEqual(identity['llm_system_policy'],llm_prompts.POLICY)
        receipts=list((f.output/'quality_v1/model_cache').glob('*.json'))
        self.assertTrue(receipts)
        self.assertTrue(all(json.loads(p.read_text())['system_prompt_sha256']==llm_prompts.hashes()['selection'] for p in receipts))
        coverage=json.loads((f.output/'quality_v1/selection.json').read_text())['coverage']
        self.assertEqual(len(coverage),6)
        self.assertEqual(coverage[-1]['end'],360)

class ConcreteFactTests(unittest.TestCase):
    def test_generic_adjectives_are_not_a_single_strong_selling_point(self):
        c={'kind':'product_explanation','complete':True,'product':'外套','first_id':0,'last_id':0,'facts':[{'type':'wearing','quote':'很轻盈，很舒服'}],'information_score':4,'completeness_score':5,'filler_ratio':0}
        with self.assertRaisesRegex(ValueError,'Generic'):
            validate_candidate(c,[{'id':0,'start':0,'end':2,'text':'很轻盈，很舒服。'}],20,min_facts=1)
    def test_splitting_adjectives_into_two_facts_does_not_bypass_specificity(self):
        c={'kind':'product_explanation','complete':True,'product':'外套','first_id':0,'last_id':0,'facts':[{'type':'material','quote':'很轻盈'},{'type':'material','quote':'很舒服'}],'information_score':4,'completeness_score':5,'filler_ratio':0}
        with self.assertRaisesRegex(ValueError,'Generic'):
            validate_candidate(c,[{'id':0,'start':0,'end':2,'text':'很轻盈，很舒服。'}],20,min_facts=1)

class PathReplayTests(unittest.TestCase):
    def test_absolute_replay_preserves_relative_window_receipt_identity(self):
        import tempfile,json,hashlib,os
        from pathlib import Path
        from liveclip.quality_run import verify_selection,SELECT
        with tempfile.TemporaryDirectory() as d:
            out=Path(d);(out/'model_cache').mkdir();words=[{'id':0,'start':0,'end':1,'word':'衣服'}];decision={'clips':[]};p=out/'model_cache/r.json'
            prompt=SELECT+'\n'+json.dumps(words,ensure_ascii=False)
            p.write_text(json.dumps({'status':'complete','audio_sha256':None,'decision':decision,'prompt_sha256':hashlib.sha256(prompt.encode()).hexdigest()}))
            result={'duration':1,'coverage':[{'window':0,'start':0,'end':1,'word_count':1,'decision':decision,'receipt':os.path.relpath(p)}],'candidates':[],'rejected':[]}
            verify_selection(result,words,out,{'duration':1})
