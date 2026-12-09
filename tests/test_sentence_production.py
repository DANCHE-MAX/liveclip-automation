import unittest,tempfile,json
from pathlib import Path
from liveclip.sentence_pause import enum_pass,fact_units

class ProductionTests(unittest.TestCase):
 def audit(self):
  return dict(decision='pass',opening='complete',ending='complete',topic='single_product',content='product_only',comparison='equivalent',information_score=4,completeness_score=4,fact_ids=['F000','F001'],reason='首尾完整且纯商品内容')
 def test_known_chatter_cannot_pass_even_with_model_approval(self):
  for text in ['面料柔软，里衬透气，哥我感觉你好高冷。','面料柔软，里衬透气，没退没退。']:
   self.assertFalse(enum_pass(text,text,self.audit(),fact_units(text)))
 def test_unfinished_ending_cannot_pass_identical_asr(self):
  t='面料柔软，里衬透气，或者说男生。'
  self.assertFalse(enum_pass(t,t,self.audit(),fact_units(t)))
 def test_conflicting_positive_reason_is_quarantined(self):
  from liveclip.sentence_production import quality_decision
  t='面料柔软，里衬透气。';a=self.audit();a['reason']='末句未完成，不适合作为独立切片'
  critic={'decision':'pass','issues':[],'distinct_fact_groups':[['F000'],['F001']]}
  self.assertEqual(quality_decision(t,t,a,fact_units(t),critic)['status'],'needs_reconciliation')
 def test_independent_reviewer_cannot_be_overridden(self):
  from liveclip.sentence_production import quality_decision
  t='面料柔软，里衬透气。'
  critic={'decision':'reject','issues':[{'kind':'incomplete','quote':'里衬透气','reason':'需要后文'}],'distinct_fact_groups':[['F000'],['F001']]}
  self.assertNotEqual(quality_decision(t,t,self.audit(),fact_units(t),critic)['status'],'accepted')
 def test_duplicate_fact_groups_do_not_meet_two_fact_rule(self):
  from liveclip.sentence_production import quality_decision
  t='面料柔软，里衬透气。';c={'decision':'pass','issues':[],'distinct_fact_groups':[['F000'],['F000']]}
  self.assertNotEqual(quality_decision(t,t,self.audit(),fact_units(t),c)['status'],'accepted')
 def test_two_clean_facts_can_pass(self):
  from liveclip.sentence_production import quality_decision
  t='面料柔软，里衬透气。';c={'decision':'pass','issues':[],'distinct_fact_groups':[['F000'],['F001']]}
  self.assertEqual(quality_decision(t,t,self.audit(),fact_units(t),c)['status'],'accepted')
 def test_new_processor_contract_preserves_existing_identity(self):
  from liveclip.temporal_pilot.contracts import parse_job,MODEL,REVISION
  with tempfile.TemporaryDirectory() as d:
   r=Path(d).resolve();(r/'source').touch();(r/'sop').touch()
   v=dict(source=str(r/'source'),sop_state=str(r/'sop'),source_sha256='a'*64,model=MODEL,pipeline_revision=REVISION)
   old=parse_job(v,r);new=parse_job({**v,'processor':'speech_sentence_pause_v2'},r)
   self.assertEqual(old['id'],new['id']);self.assertEqual(new['processor'],'speech_sentence_pause_v2')
 def test_export_verifier_rejects_missing_visual_evidence(self):
  from liveclip.sentence_production import verify_result
  with tempfile.TemporaryDirectory() as d:
   with self.assertRaises((ValueError,FileNotFoundError,KeyError)):
    verify_result({'status':'accepted','evidence':d,'policy':'speech_sentence_pause_v2'})
 def test_semantic_phase_does_not_render_or_transcribe_candidates(self):
  from unittest.mock import patch
  from liveclip.sentence_pause_pipeline import run
  with tempfile.TemporaryDirectory() as d:
   r=Path(d);src=r/'source.mp4';src.write_bytes(b'source')
   t={'source_sha256':'unused','duration':20,'transcript':'面料柔软。里衬透气。','segments':[{'id':0,'start':1,'end':8,'text':'面料柔软。'},{'id':1,'start':9,'end':18,'text':'里衬透气。'}],'words':[{'start':1,'end':8,'text':'面料柔软'},{'start':9,'end':18,'text':'里衬透气'}]}
   with patch('liveclip.sentence_pause_pipeline.audio_clip'),patch('liveclip.sentence_pause_pipeline.probe',return_value={'duration':20}),patch('liveclip.sentence_pause_pipeline.transcribe',return_value=t),patch('liveclip.sentence_pause_pipeline.quiet_gaps',return_value=[(0,.9),(8,9),(18,20)]),patch('liveclip.sentence_pause_pipeline.seed_text',return_value={'choices':[{'window_id':'W0000','product':'外套','reason':'完整讲解'}]}),patch('liveclip.sentence_pause_pipeline.recognize',side_effect=AssertionError('semantic must not review audio')):
    result=run(src,r/'out',phase='semantic',resource_locked=True,control_check=lambda:None,strict=True)
   self.assertEqual(result['status'],'semantic_ready')
   self.assertFalse(list((r/'out').glob('candidate_*')))
 def test_visual_review_has_no_audio_and_requires_complete_frames(self):
  from unittest.mock import patch
  from liveclip.sentence_production import review_visual
  import hashlib
  with tempfile.TemporaryDirectory() as d:
   r=Path(d);f=r/'001.jpg';f.write_bytes(b'image')
   (r/'frame_manifest.json').write_text(json.dumps([{'id':0,'path':str(f),'sha256':hashlib.sha256(b'image').hexdigest()}]))
   with patch('liveclip.sentence_production.call',return_value={'frames':[]}) as call:
    with self.assertRaises(ValueError):review_visual({'reference':'裤子','sha256':'a'*64},r,lambda:None)
    self.assertIsNone(call.call_args.args[3]);self.assertTrue(call.call_args.kwargs['images'])
 def test_adapter_rejects_unbound_conflict_instead_of_reporting_zero_clips(self):
  from unittest.mock import patch
  from liveclip.temporal_pilot.sentence_adapter import execute
  with tempfile.TemporaryDirectory() as d:
   r=Path(d);out=r/'job';out.mkdir();p=out/'product_v1/sentence_v2';p.mkdir(parents=True)
   (p/'selected.json').write_text('[]')
   job={'root':str(r),'output':str(out),'source':str(r/'source'),'source_sha256':'a'*64,'sop_state':'unused'}
   with patch('liveclip.temporal_pilot.sentence_adapter.require_phase_gate'),patch('liveclip.temporal_pilot.sentence_adapter.run',return_value={'results':[{'status':'needs_reconciliation','id':0,'quality_gate':{'reasons':['contradiction']}}]}):
    with self.assertRaises(ValueError):execute(job,'review')
   self.assertFalse((out/'product_v1/review_result.json').exists())
 def test_review_disagreement_and_uncertainty_need_reconciliation(self):
  from liveclip.sentence_production import quality_decision
  t='面料柔软，里衬透气。'
  for decision in ('reject','uncertain'):
   c={'decision':decision,'issues':[],'distinct_fact_groups':[['F000'],['F001']]}
   self.assertEqual(quality_decision(t,t,self.audit(),fact_units(t),c)['status'],'needs_reconciliation')
 def test_progress_counts_new_processor_pending_review(self):
  from liveclip.clip_progress import summarize
  with tempfile.TemporaryDirectory() as d:
   r=Path(d);p=r/'product_v1';p.mkdir()
   (p/'selection.json').write_text(json.dumps({'candidates':[{'id':0},{'id':1}]}))
   c=p/'candidate_00';c.mkdir();(c/'result.json').write_text(json.dumps({'id':0,'status':'rejected','reason':'闲聊'}))
   summary=summarize({'output':d,'processor':'speech_sentence_pause_v2'},'waiting_resource')
   self.assertEqual(summary['initial'],2);self.assertEqual(summary['rejected'],1);self.assertEqual(summary['pending'],1)
 def test_resume_recomputes_verdict_instead_of_trusting_cached_status(self):
  from unittest.mock import patch
  from liveclip.sentence_production import verify_raw_result
  import hashlib
  text='面料柔软，里衬透气。';audit=self.audit();critic={'decision':'pass','issues':[],'distinct_fact_groups':[['F000'],['F001']]}
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);v=p/'video.mp4';v.write_bytes(b'video');(p/'plan.json').write_text(json.dumps({'reference':text,'start':0,'end':12}))
   raw={'policy':'speech_sentence_pause_v2','reference':text,'actual':text,'source_start':0,'source_end':12,'video':str(v),'sha256':hashlib.sha256(b'video').hexdigest(),'similarity':1,'audit':audit,'quality_gate':{'status':'accepted','reasons':[]},'status':'visual_review_required'}
   with patch('liveclip.speech_transcription.verify_receipt',return_value={'text':text}),patch('liveclip.sentence_production.verify_call',side_effect=lambda folder,label:audit if label=='audit_enums' else critic):
    self.assertTrue(verify_raw_result(raw,p))
    raw['status']='text_rejected'
    with self.assertRaises(ValueError):verify_raw_result(raw,p)
 def test_partial_frame_extraction_cannot_pass_visual_review(self):
  from liveclip.sentence_production import review_visual
  from unittest.mock import patch
  import hashlib
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);f=p/'001.jpg';f.write_bytes(b'image');(p/'frame_manifest.json').write_text(json.dumps([{'id':0,'path':str(f),'sha256':hashlib.sha256(b'image').hexdigest()}]))
   proof={'frames':[{'id':0,'product_visible':True,'matches_product':True,'empty':False,'uncertain':False,'reason':'商品可见'}]}
   with patch('liveclip.sentence_production.call',return_value=proof):
    with self.assertRaises(ValueError):review_visual({'reference':'外套','sha256':'a'*64,'duration':22},p,lambda:None)
 def test_new_processor_respects_existing_production_hold(self):
  from unittest.mock import patch
  from liveclip.temporal_pilot.product_adapter import execute
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'job/product_v1';p.mkdir(parents=True);(p/'production_hold.json').write_text(json.dumps({'reason':'等待人工核对'}))
   with patch('liveclip.temporal_pilot.sentence_adapter.execute',side_effect=AssertionError('must not process held job')):
    self.assertEqual(execute({'root':d,'output':str(p.parent),'processor':'speech_sentence_pause_v2'},'review')['status'],'needs_reconciliation')
 def test_export_retry_counts_once_and_batch_zip_contains_original(self):
  from unittest.mock import patch
  from liveclip.temporal_pilot.product_adapter import execute
  from liveclip.daily_clip_limit import DailyClipLimit
  import hashlib,zipfile
  with tempfile.TemporaryDirectory() as d:
   root=Path(d).resolve();out=root/'job/product_v1';out.mkdir(parents=True);src=root/'CANOTWAIT 2026-12-03 02_16-02_22.mp4';src.write_bytes(b'test-original')
   clip=root/'candidate.mp4';clip.write_bytes(b'test-clip');sha=hashlib.sha256(clip.read_bytes()).hexdigest()
   item={'id':0,'status':'accepted','policy':'speech_sentence_pause_v2','title':'温度穿搭','video':str(clip),'sha256':sha,'start':20,'end':42.6,'duration':22.6,'similarity':1}
   (out/'review_result.json').write_text(json.dumps({'accepted':[item]}));(out/'selection.json').write_text(json.dumps({'candidates':[{'id':0}]}));(out/'classification.json').write_text(json.dumps({'assignments':[{'id':0,'category':'温度穿搭'}]}));(out/'candidate_00').mkdir();(out/'candidate_00/result.json').write_text(json.dumps(item))
   (root/'config').mkdir();(root/'config/clip_progress.json').write_text(json.dumps({'enabled':True,'deliver_after_batch':True}));(root/'config/feishu_large_cloud_delivery.json').write_text('{}')
   job={'root':str(root),'output':str(out.parent),'source':str(src),'source_sha256':hashlib.sha256(src.read_bytes()).hexdigest(),'sop_state':'test-only','id':'test-sentence','processor':'speech_sentence_pause_v2'}
   with patch('liveclip.temporal_pilot.product_adapter.require_phase_gate'),patch('liveclip.temporal_pilot.product_adapter.append_gate'),patch('liveclip.temporal_pilot.product_adapter.verify_result'),patch('liveclip.large_cloud_delivery.deliver',side_effect=AssertionError('must defer to batch')):
    self.assertEqual(execute(job,'export')['status'],'ok');self.assertEqual(execute(job,'export')['status'],'ok')
    self.assertTrue(execute(job,'register')['delivery_pending_batch'])
   with DailyClipLimit(root/'data/daily_clip_exports.sqlite3').db() as db:self.assertEqual(db.execute('select count(*) from clips').fetchone()[0],1)
   package=json.loads((out/'delivery/package_manifest.json').read_text())['packages'][0]
   with zipfile.ZipFile(package['path']) as z:
    self.assertEqual(z.read('原片/'+src.name),b'test-original');self.assertEqual(z.read('切片/00_温度穿搭.mp4'),b'test-clip')
 def test_uncertain_visual_is_reconciliation_not_zero_output(self):
  from liveclip.sentence_production import review_visual
  from unittest.mock import patch
  import hashlib
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);f=p/'001.jpg';f.write_bytes(b'image');(p/'frame_manifest.json').write_text(json.dumps([{'id':0,'path':str(f),'sha256':hashlib.sha256(b'image').hexdigest()}]))
   proof={'frames':[{'id':0,'product_visible':False,'matches_product':False,'empty':False,'uncertain':True,'reason':'无法确认'}]}
   with patch('liveclip.sentence_production.call',return_value=proof):
    v=review_visual({'reference':'外套','sha256':'a'*64,'duration':1},p,lambda:None)
   self.assertEqual(v.get('status'),'needs_reconciliation');self.assertFalse(v['pass'])
 def test_configuration_preserves_pause_and_frozen_manifests(self):
  from scripts.configure_sentence_processor import configure
  from liveclip.temporal_pilot.discovery import Discovery
  with tempfile.TemporaryDirectory() as d:
   root=Path(d).resolve();detector=Discovery(root)
   with self.assertRaises(ValueError):configure(root)
   self.assertFalse((root/'config/temporal_processor.json').exists())
   detector.set_mode('paused');p=detector.inbox/'already';p.mkdir();m=p/'manifest.json';m.write_text('{"processor":"doubao_product_v1"}')
   before=m.read_bytes();receipt=configure(root)
   self.assertEqual(receipt['mode_after'],'paused');self.assertEqual(m.read_bytes(),before)
   self.assertEqual(json.loads((root/'config/temporal_processor.json').read_text())['processor'],'speech_sentence_pause_v2')
 def test_empty_selection_still_reaches_semantic_verification(self):
  from unittest.mock import patch
  from liveclip.temporal_pilot.sentence_adapter import execute
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);p=root/'job/product_v1/sentence_v2';p.mkdir(parents=True);(p/'manifest.json').write_text(json.dumps({'source_sha256':'a'*64}))
   job={'root':d,'output':str(p.parent.parent),'source':'unused','source_sha256':'a'*64,'sop_state':'test'}
   with patch('liveclip.temporal_pilot.sentence_adapter.require_phase_gate'),patch('liveclip.temporal_pilot.sentence_adapter.append_gate'),patch('liveclip.temporal_pilot.sentence_adapter.run',return_value={'selected':[]}):
    self.assertEqual(execute(job,'semantic')['status'],'ok')
    self.assertEqual(execute(job,'verify_semantic')['status'],'no_qualifying_clips')
 def test_agreed_rejection_does_not_need_invented_facts(self):
  from liveclip.sentence_production import quality_decision
  t='哥我感觉你好高冷。';a={**self.audit(),'decision':'reject','content':'filler_or_promotion','fact_ids':[]}
  c={'decision':'reject','issues':[{'kind':'chatter','quote':'你好高冷','reason':'无关闲聊'}],'distinct_fact_groups':[]}
  self.assertEqual(quality_decision(t,t,a,fact_units(t),c)['status'],'rejected')
