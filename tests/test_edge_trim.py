import unittest,tempfile,json
from pathlib import Path
from unittest.mock import patch
from liveclip.edge_trim import eligible,make_plan,attempt
class Tests(unittest.TestCase):
 def store_choice(self,folder,value):
  import hashlib
  inp={'audio_sha256':None,'images':[],'model':'test-fixture','prompt':'fixture','system':'fixture'}
  (folder/'edge_choice_input.json').write_text(json.dumps(inp));(folder/'edge_choice.json').write_text(json.dumps(value));cache=folder/'model_cache';cache.mkdir(exist_ok=True)
  (cache/'fixture.json').write_text(json.dumps({'status':'complete','decision':value,'model':inp['model'],'audio_sha256':None,'image_sha256':[],'prompt_sha256':hashlib.sha256(b'fixture').hexdigest(),'system_prompt_sha256':hashlib.sha256(b'fixture').hexdigest()}));return value
 def raw(self):return {'id':0,'status':'text_rejected','quality_gate':{'status':'rejected'},'audit':{'opening':'incomplete','ending':'complete','topic':'single_product','comparison':'material_change'},'reference':'互动出来面料柔软里衬透气','actual':'互动出来面料柔软里衬透气','source_sha256':'a'*64}
 def timeline(self):
  return {'duration':30,'words':[{'text':x,'start':i,'end':i+.8} for i,x in enumerate('互动出来面料柔软里衬透气穿着舒服')],'sentences':[{'id':0,'text':'互动出来面料柔软里衬透气穿着舒服','start':0,'end':16}]}
 def original(self):return {'id':'W1','start':0,'end':16,'duration':16,'first_sentence':0,'last_sentence':0,'product':'上衣','reason':'旧片','reference':'互动出来面料柔软里衬透气穿着舒服'}
 def test_interaction_plus_asr_difference_can_be_proposed(self):self.assertTrue(eligible(self.raw()))
 def test_accepted_or_uncertain_never_recut(self):
  for status in ('visual_review_required','needs_reconciliation','accepted'):self.assertFalse(eligible({**self.raw(),'status':status}))
 def test_program_uses_provider_times_only(self):
  w=make_plan(self.original(),self.timeline(),{'skip':False,'start_word':4,'end_word':16,'reason':'去互动'},[])
  self.assertGreaterEqual(w['start'],3.8);self.assertTrue(w['reference'].startswith('面料'));self.assertLessEqual(w['end'],16)
 def test_short_reversed_expanded_or_overlapping_rejected(self):
  for a,b,others in [(12,16,[]),(7,4,[]),(-1,16,[]),(4,99,[]),(4,16,[{'start':12,'end':20}])]:
   with self.assertRaises(ValueError):make_plan(self.original(),self.timeline(),{'start_word':a,'end_word':b,'reason':'修剪'},others)
 def test_skip_first_proposal_may_use_second_but_not_third(self):
  with tempfile.TemporaryDirectory() as tmp:
   work=Path(tmp);d=work/'candidate_00';d.mkdir();raw=self.raw()
   for p,v in [(d/'result.json',raw),(d/'plan.json',self.original()),(work/'sentence_timeline.json',self.timeline()),(work/'selected.json',[self.original()])]:p.write_text(json.dumps(v))
   def choose(folder,*args):return {'skip':folder.name=='attempt_01','start_word':4,'end_word':16,'reason':'先跳过，后独立选择'}
   def render(source,sha,w,tl,folder,n,check,lo,hi,strict):return {**raw,'status':'visual_review_required','reference':w['reference'],'actual':w['reference']}
   with patch('liveclip.edge_trim.seed_text',side_effect=choose),patch('liveclip.sentence_pause_pipeline.process_candidate',side_effect=render) as proc:
    result,folder,waiting=attempt(raw,d,work,'source',lambda:None)
    self.assertEqual(result['status'],'visual_review_required');self.assertEqual(folder.name,'attempt_02');self.assertEqual(proc.call_count,1)
 def test_final_verifier_rejects_changed_provider_timeline(self):
  from liveclip.edge_trim import verify_repair
  with tempfile.TemporaryDirectory() as tmp:
   work=Path(tmp);d=work/'candidate_00';d.mkdir();raw=self.raw()
   for p,v in [(d/'result.json',raw),(d/'plan.json',self.original()),(work/'sentence_timeline.json',self.timeline()),(work/'selected.json',[self.original()])]:p.write_text(json.dumps(v))
   def choice(folder,*args):return {'skip':False,'start_word':4,'end_word':16,'reason':'去互动'}
   def render(source,sha,w,tl,folder,n,check,lo,hi,strict):return {**raw,'status':'visual_review_required','reference':w['reference'],'actual':w['reference']}
   with patch('liveclip.edge_trim.seed_text',side_effect=choice),patch('liveclip.sentence_pause_pipeline.process_candidate',side_effect=render),patch('liveclip.sentence_production.verify_raw_result'),patch('liveclip.sentence_production.verify_call',side_effect=lambda folder,label:json.loads((folder/'choice.json').read_text())):
    fixed,folder,_=attempt(raw,d,work,'source',lambda:None)
    final={**fixed,'edge_trim_origin':str(d),'edge_trim_attempt':1,'evidence':str(folder)}
    self.assertTrue(verify_repair(final))
    tl=self.timeline();tl['words'][4]['start']+=.01;(work/'sentence_timeline.json').write_text(json.dumps(tl))
    with self.assertRaises(ValueError):verify_repair(final)
 def test_restart_keeps_original_and_two_revision_budget(self):
  with tempfile.TemporaryDirectory() as tmp:
   work=Path(tmp);d=work/'candidate_00';d.mkdir();raw=self.raw();original=self.original();tl=self.timeline()
   for p,v in [(d/'result.json',raw),(d/'plan.json',original),(work/'sentence_timeline.json',tl),(work/'selected.json',[original])]:p.write_text(json.dumps(v))
   def decide(folder,*args):return self.store_choice(folder,{'skip':False,'start_word':4 if folder.name=='attempt_01' else 5,'end_word':16,'reason':'去互动'})
   def render(source,sha,w,tl,folder,n,check,lo,hi,strict):return {**raw,'source_start':w['start'],'source_end':w['end'],'reference':w['reference'],'actual':w['reference']}
   with patch('liveclip.edge_trim.seed_text',side_effect=decide),patch('liveclip.sentence_production.verify_raw_result'),patch('liveclip.sentence_pause_pipeline.process_candidate',side_effect=render) as proc:
    self.assertTrue(attempt(raw,d,work,'source',lambda:None)[2]);self.assertFalse(attempt(raw,d,work,'source',lambda:None)[2]);self.assertFalse(attempt(raw,d,work,'source',lambda:None)[2]);self.assertEqual(proc.call_count,2)
   self.assertEqual(json.loads((d/'result.json').read_text()),raw)
if __name__=='__main__':unittest.main()

class RecoveryPathTests(unittest.TestCase):
 def test_nested_trim_uses_nearest_frozen_timeline(self):
  from liveclip.quality_recovery import timeline_path
  with tempfile.TemporaryDirectory() as tmp:
   w=Path(tmp);(w/'sentence_timeline.json').write_text('{}');d=w/'candidate_00/edge_trim/attempt_02';d.mkdir(parents=True)
   self.assertEqual(timeline_path(d),w/'sentence_timeline.json')
