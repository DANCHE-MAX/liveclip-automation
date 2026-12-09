import unittest
from liveclip import semantic_units as s
class UnitTests(unittest.TestCase):
 def rows(self):return [{'id':0,'start':0,'end':1,'word':'十度以上的话','unit':0},{'id':1,'start':1,'end':2,'word':'当外套','unit':1},{'id':2,'start':2,'end':3,'word':'内搭长袖','unit':2},{'id':3,'start':3,'end':4,'word':'背心都行','unit':3},{'id':4,'start':4,'end':5,'word':'十度以下','unit':4}]
 def test_complete_units_preserve_condition_and_list_no_following_word(self):
  c=s.resolve({'first_unit':0,'last_unit':3,'quote':'十度以上的话当外套内搭长袖背心都行','reason':'完整搭配','opening_complete':True,'ending_complete':True,'specific_fact':True},self.rows(),10)
  self.assertEqual((c['start'],c['end'],c['first_id'],c['last_id']),(0,4,0,3))
 def test_selection_quote_cannot_omit_list_conclusion(self):
  with self.assertRaises(ValueError):s.resolve({'first_unit':0,'last_unit':3,'quote':'十度以上的话当外套内搭长袖','reason':'完整','opening_complete':True,'ending_complete':True,'specific_fact':True},self.rows(),10)
 def test_no_shrinking_to_fit_thirty_seconds(self):
  rows=self.rows();rows[-1]['end']=35
  with self.assertRaises(ValueError):s.resolve({'first_unit':0,'last_unit':4,'quote':''.join(w['word'] for w in rows),'reason':'完整','opening_complete':True,'ending_complete':True,'specific_fact':True},rows,40)
 def good(self):return dict(complete=True,opening_complete=True,ending_complete=True,requires_previous=False,next_completes_required_structure=False,start_evidence='十度以上',end_evidence='背心都行',before_relation='独立',after_relation='新话题',reason='完整')
 def test_context_cannot_quote_following_sentence_as_candidate_tail(self):
  d=self.good();d['end_evidence']='代替毛衣或者'
  with self.assertRaisesRegex(ValueError,'evidence'):s.check_consistency(d,'十度以上的话当外套内搭长袖背心都行')
 def test_contradictory_complete_is_unresolved_even_if_atoms_pass(self):
  d=self.good();d['complete']=False
  with self.assertRaisesRegex(ValueError,'contradict'):s.check_consistency(d,'十度以上的话当外套内搭长袖背心都行')
 def test_valid_context_evidence(self):s.check_consistency(self.good(),'十度以上的话当外套内搭长袖背心都行')
if __name__=='__main__':unittest.main()

class BoundaryTests(unittest.TestCase):
 def test_window_never_returns_half_utterance(self):
  rows=[{'id':0,'unit':0,'start':0,'end':2,'word':'条件'},{'id':1,'unit':0,'start':2,'end':4,'word':'结论'},{'id':2,'unit':1,'start':4,'end':5,'word':'新话题'}]
  self.assertEqual(s.window_words(rows,1,5),[rows[2]])
 def test_repair_expands_to_whole_unit_and_never_crosses_next_word(self):
  rows=[{'id':0,'unit':0,'start':0,'end':1,'word':'条件'},{'id':1,'unit':0,'start':1,'end':2,'word':'主语'},{'id':2,'unit':1,'start':2,'end':3,'word':'列举'},{'id':3,'unit':1,'start':3,'end':4,'word':'都行'},{'id':4,'unit':2,'start':4,'end':5,'word':'另一个话题'}]
  r=s.whole_word_bounds({'first_id':1,'last_id':2},rows,{'start':1,'end':3},10)
  self.assertEqual((r['start'],r['end']),(0,4))
 def test_context_split_preserves_exact_candidate_samples(self):
  import tempfile,wave,struct
  from pathlib import Path
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'audio.wav';raw=b''.join(struct.pack('<h',x) for x in range(80))
   with wave.open(str(p),'wb') as f:f.setnchannels(1);f.setsampwidth(2);f.setframerate(10);f.writeframes(raw)
   s.insert_context_separators(p,{'context_start':0,'start':2,'end':5})
   with wave.open(str(p),'rb') as f:result=f.readframes(f.getnframes())
   self.assertEqual(result,raw[:40]+bytes(40)+raw[40:100]+bytes(40)+raw[100:])
 def test_legacy_context_prompt_remains_unchanged_by_new_policy(self):
  from liveclip.context_semantics import prompt_for
  import json
  b={'context_start':0,'start':2,'end':5,'candidate_transcript':'真实候选'}
  old=prompt_for(b,[]);new=prompt_for({**b,'semantic_policy':s.POLICY},[])
  self.assertIn('candidate_word_text',json.loads(old.split('\n')[-1]))
  data=json.loads(new.split('\n')[-1]);self.assertEqual(data['audio_layout']['candidate'],[4,7]);self.assertNotIn('candidate_word_text',data)

class AtomicJudgmentTests(unittest.TestCase):
 def test_total_is_computed_from_checks_not_model_summary(self):
  d={'opening_complete':True,'ending_complete':True,'requires_previous':False,'next_completes_required_structure':False}
  self.assertTrue(s.outcome(d))
  for field in d:
   changed={**d,field:not d[field]};self.assertFalse(s.outcome(changed))
 def test_unknown_atomic_check_never_passes(self):
  with self.assertRaises(ValueError):s.outcome({'opening_complete':True})
 def test_new_schema_has_no_duplicate_model_total(self):
  from liveclip.context_semantics import context_schema
  schema=context_schema({'semantic_policy':'grounded_units_v3'})
  self.assertNotIn('complete',schema['properties'])
  for k in ('opening_complete','ending_complete','requires_previous','next_completes_required_structure','transcript_matches_audio'):self.assertIn(k,schema['required'])

class RelationConsistencyTests(unittest.TestCase):
 def test_required_relation_cannot_coexist_with_independent_opening(self):
  from liveclip.context_semantics import consistent
  d={'opening_complete':True,'ending_complete':True,'requires_previous':False,'next_completes_required_structure':False,'transcript_matches_audio':True,'start_evidence':'这件','end_evidence':'透气','before_relation':'required','after_relation':'new angle','reason':'完整'}
  with self.assertRaisesRegex(ValueError,'relation'):consistent(d,{'semantic_policy':'grounded_units_v3','candidate_transcript':'这件内里透气'})

class SingleJudgmentTests(unittest.TestCase):
 def test_statuses_derive_all_checks_without_duplicate_answers(self):
  from liveclip.context_semantics import judgment,context_schema
  b={'semantic_policy':'grounded_units_v4'}
  for opening,ending,passed in [('complete','complete',True),('requires_previous','complete',False),('complete','requires_next',False),('uncertain','complete',False)]:
   d=judgment({'opening_status':opening,'ending_status':ending},b);self.assertEqual(d['complete'],passed)
  schema=context_schema(b)
  self.assertNotIn('requires_previous',schema['properties']);self.assertNotIn('before_relation',schema['properties']);self.assertNotIn('complete',schema['properties'])
 def test_missing_status_cannot_be_derived_as_pass(self):
  from liveclip.context_semantics import judgment
  with self.assertRaises(ValueError):judgment({'opening_status':'complete'},{'semantic_policy':'grounded_units_v4'})

class ExactConsistencyTests(unittest.TestCase):
 def good(self):return {'accept':False,'boundary_complete':True,'boundary_reason':'complete','reason':'all detailed checks pass','transcript':'这件内里使用透气网眼设计。','candidate':{'first_id':0,'last_id':0,'kind':'product_explanation','complete':True,'product':'外套','facts':[{'type':'construction','quote':'内里使用透气网眼设计'}],'information_score':5,'completeness_score':5,'filler_ratio':0,'reason':'具体设计'},'visual_review':{'matches_product':True,'complete':True,'product_visible_ratio':1,'empty_ratio':0,'reason':'可见'}}
 def test_negative_total_with_all_positive_checks_is_not_normal_rejection(self):
  from liveclip.quality_run import check_exact_consistency
  with self.assertRaisesRegex(ValueError,'Contradictory exact'):check_exact_consistency(self.good(),{'start':1,'end':10,'reason':'设计'},20)
 def test_actual_failed_quality_is_not_retried_to_get_a_pass(self):
  from liveclip.quality_run import check_exact_consistency
  x=self.good();x['candidate']['information_score']=2
  check_exact_consistency(x,{'start':1,'end':10,'reason':'设计'},20)
