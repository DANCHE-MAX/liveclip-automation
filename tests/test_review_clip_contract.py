import unittest,tempfile,json
from pathlib import Path
from unittest.mock import patch
from liveclip.review_clip_contract import inputs
class Tests(unittest.TestCase):
 def test_both_model_prompts_have_no_outside_text_or_old_verdict(self):
  from liveclip.sentence_pause import review_text_enums,fact_units
  from liveclip.sentence_production import review_quality
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp);text='这个是蓝色，面料柔软。';context=[{'id':22,'text':'OUTSIDE_ONLY_观众互动'}];correction={'attempt':1,'previous_audit':{'reason':'PRIOR_ONLY_旧拒绝'}}
   audit={'decision':'pass','opening':'complete','ending':'complete','topic':'single_product','content':'product_only','comparison':'equivalent','information_score':4,'completeness_score':4,'fact_ids':['F000','F001'],'reason':'本片属性说明完整'}
   prompts=[]
   def first(folder,label,prompt,*args):prompts.append(prompt);return audit
   def second(folder,label,prompt,*args):prompts.append(prompt);return {'decision':'pass','issues':[],'distinct_fact_groups':[['F000'],['F001']]}
   with patch('liveclip.sentence_pause.seed_text',side_effect=first):review_text_enums(text,{'text':text},context,p,lambda:None,correction=correction)
   with patch('liveclip.sentence_production.seed_text',side_effect=second):review_quality(text,text,audit,fact_units(text),context,p,lambda:None,correction=correction)
   self.assertEqual(len(prompts),2)
   for prompt in prompts:
    self.assertNotIn('OUTSIDE_ONLY_',prompt);self.assertNotIn('PRIOR_ONLY_',prompt);self.assertIn('这个是蓝色',prompt)
 def test_new_nodes_exclude_outside_and_prior_verdict(self):
  with tempfile.TemporaryDirectory() as tmp:
   ctx,correction,extra=inputs(Path(tmp),'audit_enums','这个是蓝色，面料柔软。','这个是蓝色，面料柔软。',[{'id':22,'text':'身高体重互动出来'}],{'attempt':1,'previous_audit':{'reason':'前序闲聊，所以不完整'}})
   self.assertEqual(ctx,[]);self.assertNotIn('previous_audit',correction);self.assertIn('这个',extra)
   self.assertNotIn('前序闲聊',json.dumps(correction,ensure_ascii=False));self.assertIn('数字',extra)
 def test_legacy_input_is_not_rewritten(self):
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp);(p/'audit_enums_input.json').write_text('{}');ctx=[{'text':'旧上下文'}];cor={'attempt':1,'previous_audit':{}}
   self.assertEqual(inputs(p,'audit_enums','原文','实际',ctx,cor),(ctx,cor,''));self.assertFalse((p/'audit_enums_clip_contract.json').exists())
 def test_changed_selected_clip_is_rejected(self):
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp);inputs(p,'audit_enums','面料柔软','面料柔软',[],None)
   with self.assertRaises(ValueError):inputs(p,'audit_enums','面料不柔软','面料柔软',[],None)
 def test_context_is_preserved_locally_without_model_input(self):
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp);ctx=[{'text':'观众聊天'}];inputs(p,'audit_enums','面料柔软','面料柔软',ctx,None)
   self.assertEqual(json.loads((p/'audit_enums_clip_identity.json').read_text())['outside_context'],ctx)
if __name__=='__main__':unittest.main()
