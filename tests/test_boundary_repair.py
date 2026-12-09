import unittest
class BoundaryRepairTests(unittest.TestCase):
 def raw(self):return {'status':'text_rejected','reference':'面料柔软里衬透气','actual':'面料柔软里衬透气','audit':{'decision':'reject','opening':'complete','ending':'incomplete','topic':'single_product','content':'product_only','comparison':'equivalent'},'quality_gate':{'status':'rejected'}}
 def critic(self):return {'decision':'reject','issues':[{'kind':'incomplete','quote':'里衬透气','reason':'需接下一句'}]}
 def test_only_agreed_boundary_failure_is_repairable(self):
  from liveclip.boundary_repair import eligible
  self.assertTrue(eligible(self.raw(),self.critic()))
  for change in ({'status':'visual_review_required'},{'status':'needs_reconciliation'},{'actual':'完全不同'}):self.assertFalse(eligible(self.raw()|change,self.critic()))
  self.assertFalse(eligible(self.raw(),{'decision':'reject','issues':[{'kind':'chatter'}]}))
 def test_options_stay_local_legal_and_nonoverlapping(self):
  from liveclip.boundary_repair import options
  original={'id':'W1','first_sentence':3,'last_sentence':5,'start':10,'end':22}
  rows=[original,{'id':'W2','first_sentence':3,'last_sentence':6,'start':10,'end':26,'duration':16,'reference':'面料柔软里衬透气'}, {'id':'W3','first_sentence':3,'last_sentence':7,'start':10,'end':31,'duration':21,'reference':'面料柔软里衬透气'}, {'id':'W4','first_sentence':8,'last_sentence':9,'start':40,'end':55,'duration':15,'reference':'面料柔软里衬透气'}]
  others=[{'id':'W9','start':28,'end':45}]
  self.assertEqual([x['id'] for x in options(original,rows,others,[])],['W2'])
  self.assertEqual(options(original,rows,others,['W2']),[])
 def test_two_attempt_budget_and_restart_reuse_completed_revisions(self):
  import tempfile,json
  from pathlib import Path
  from unittest.mock import patch
  from liveclip.boundary_repair import attempt
  with tempfile.TemporaryDirectory() as tmp:
   work=Path(tmp);origin=work/'candidate_00';origin.mkdir();raw={**self.raw(),'id':0,'source_sha256':'a'*64,'first_sentence':3,'last_sentence':5}
   original={'id':'W1','product':'上衣','reason':'原选段','reference':raw['reference'],'first_sentence':3,'last_sentence':5,'start':10,'end':22,'duration':12}
   legal=[original,{**original,'id':'W2','last_sentence':6,'end':26,'duration':16},{**original,'id':'W3','first_sentence':2,'last_sentence':6,'start':8,'end':26,'duration':18}]
   for p,value in [(origin/'result.json',raw),(origin/'plan.json',original),(work/'selected.json',[original]),(work/'legal_windows.json',legal),(work/'sentence_timeline.json',{'sentences':[{'id':i,'text':'面料柔软'} for i in range(9)]})]:p.write_text(json.dumps(value))
   def decide(folder,*args):return {'window_id':'W2' if folder.name=='attempt_01' else 'W3','reason':'尝试完整句子'}
   def evaluate(source,sha,w,tl,d,n,check,lo,hi,strict):return {**raw,'first_sentence':w['first_sentence'],'last_sentence':w['last_sentence']}
   with patch('liveclip.boundary_repair.seed_text',side_effect=decide),patch('liveclip.sentence_production.verify_call',return_value=self.critic()),patch('liveclip.sentence_production.verify_raw_result',return_value=True),patch('liveclip.sentence_pause_pipeline.process_candidate',side_effect=evaluate) as render:
    self.assertTrue(attempt(raw,origin,work,'source',lambda:None)[2])
    self.assertFalse(attempt(raw,origin,work,'source',lambda:None)[2])
    self.assertFalse(attempt(raw,origin,work,'source',lambda:None)[2])
    self.assertEqual(render.call_count,2);self.assertEqual(json.loads((origin/'result.json').read_text()),raw)
 def test_another_candidates_repaired_window_reserves_the_shared_gap(self):
  import tempfile,json
  from pathlib import Path
  from liveclip.boundary_repair import reserved_repairs,options
  with tempfile.TemporaryDirectory() as tmp:
   work=Path(tmp);p=work/'candidate_00/boundary_repair/attempt_01';p.mkdir(parents=True)
   (p/'plan.json').write_text(json.dumps({'id':'WA','start':10,'end':27}))
   original={'id':'WB','first_sentence':6,'last_sentence':8,'start':30,'end':40}
   alt={'id':'WC','first_sentence':4,'last_sentence':8,'start':24,'end':40,'duration':16,'reference':'面料柔软里衬透气'}
   reservations=reserved_repairs(work,work/'candidate_01')
   self.assertEqual(options(original,[alt],[x['window'] for x in reservations],[]),[])
