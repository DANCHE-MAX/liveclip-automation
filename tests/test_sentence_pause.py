import unittest
from unittest.mock import patch
from liveclip.sentence_pause import timeline,windows,validate_choices,seed_text,content_flags,text_pass

class SentencePauseTests(unittest.TestCase):
 def fixture(self):
  return {'duration':35,'transcript':'面料柔软。里衬透气。下摆弹力。','segments':[{'id':0,'text':'面料柔软。','start':1.,'end':8.},{'id':1,'text':'里衬透气。','start':8.6,'end':15.},{'id':2,'text':'下摆弹力。','start':16.,'end':32.}], 'words':[{'text':'面料柔软','start':1.,'end':8.},{'text':'里衬透气','start':8.6,'end':15.},{'text':'下摆弹力','start':16.,'end':32.}]}
 def test_intersects_observed_pause_with_speech_gap(self):
  t=timeline(self.fixture(),[(0,.9),(7.5,8.8),(15,16),(32,34)])
  p=t['sentences'][0]['after'];self.assertGreater(p['cut'],8);self.assertLess(p['cut'],8.6)
  w=windows(t,10,30);self.assertTrue(w)
  self.assertTrue(all(10<=x['duration']<=30 for x in w))
 def test_sentence_gap_alone_is_not_verified_pause(self):
  t=timeline(self.fixture(),[(0,.9),(2,3)])
  self.assertIsNone(t['sentences'][0]['after']);self.assertEqual(windows(t,10,30),[])
 def test_invalid_or_rewritten_transcript_stops(self):
  t=self.fixture();t['segments'][1]['start']=7
  with self.assertRaises(ValueError):timeline(t,[])
  t=self.fixture();t['segments'][0]['text']='模型改写'
  with self.assertRaises(ValueError):timeline(t,[])
 def test_illegal_and_overlapping_choices_fail(self):
  w=[{'id':'W0001','start':1,'end':12},{'id':'W0002','start':10,'end':22}]
  with self.assertRaises(ValueError):validate_choices(w,[{'window_id':'invented'}])
  with self.assertRaises(ValueError):validate_choices(w,[{'window_id':'W0001'},{'window_id':'W0002'}])
 def test_seed_receives_no_media(self):
  with patch('liveclip.sentence_pause.call',return_value={}) as c:
   seed_text('out','label','text',{},lambda:None)
   self.assertIsNone(c.call_args.args[3]);self.assertEqual(c.call_args.kwargs.get('images',()),())
   with self.assertRaises(TypeError):seed_text('out','label','text',{},lambda:None,audio='x')
 def test_high_similarity_never_overrides_content_or_semantics(self):
  a=dict(accept=True,opening_complete=True,ending_complete=True,same_product=True,no_filler=True,no_promotion=True,no_material_omission=True,no_material_addition=True,information_score=4,completeness_score=4)
  self.assertTrue(text_pass('面料柔软里衬透气','面料柔软里衬透气',a,2))
  self.assertFalse(text_pass('拜拜感谢下单','拜拜感谢下单',a,2))
  self.assertFalse(text_pass('面料柔软里衬透气','面料柔软里衬透气',{**a,'ending_complete':False},2))
  self.assertTrue(content_flags('弹得太慢了，Sorry Sorry'))
 def test_difference_verdict_cannot_contradict_pass_flags(self):
  a=dict(accept=True,**{k:True for k in ('opening_complete','ending_complete','same_product','no_filler','no_promotion','no_material_omission','no_material_addition')},information_score=5,completeness_score=5,differences=[{'classification':'material_omission'}])
  self.assertFalse(text_pass('面料柔软里衬透气','面料柔软里衬透气',a,2))
 def test_fact_ids_cannot_paraphrase_or_duplicate_evidence(self):
  from liveclip.sentence_pause import facts_from_words
  w=[{'text':x} for x in ['面料','很','柔软','里衬','很','透气']]
  a={'facts':[{'first_word':0,'last_word':2,'type':'面料'},{'first_word':3,'last_word':5,'type':'里衬'}]}
  self.assertEqual([x['quote'] for x in facts_from_words(w,a)],['面料很柔软','里衬很透气'])
  a['facts'][1]['first_word']=2
  with self.assertRaises(ValueError):facts_from_words(w,a)
  a['facts'][1]['first_word']=3;a['facts'][1]['last_word']=99
  with self.assertRaises(ValueError):facts_from_words(w,a)
 def test_visual_gate_needs_all_frames_and_calculated_visibility(self):
  from liveclip.sentence_pause import visual_pass
  frames=[{'id':i} for i in range(10)]
  proof=[{'id':i,'product_visible':True,'matches_product':True,'empty':False} for i in range(10)]
  self.assertTrue(visual_pass(frames,proof))
  with self.assertRaises(ValueError):visual_pass(frames,proof[:-1])
  for p in proof[:3]:p['product_visible']=False
  self.assertFalse(visual_pass(frames,proof))
 def test_identical_normalized_asr_with_claimed_missing_content_is_conflict(self):
  from liveclip.sentence_pause import audit_conflicts
  a={'accept':False,'no_material_omission':False,'differences':[{'classification':'material_omission'}]}
  self.assertTrue(audit_conflicts('七 a 抗菌','七a抗菌',a))
 def test_enum_review_and_precomputed_fact_ids(self):
  from liveclip.sentence_pause import fact_units,enum_pass
  u=fact_units('面料很柔软，里衬很透气。')
  a={'decision':'pass','opening':'complete','ending':'complete','topic':'single_product','content':'product_only','comparison':'equivalent','information_score':4,'completeness_score':4,'fact_ids':[u[0]['id'],u[1]['id']]}
  self.assertTrue(enum_pass('面料很柔软，里衬很透气。','面料很柔软，里衬很透气。',a,u))
  self.assertFalse(enum_pass('面料很柔软，里衬很透气。','面料很柔软，里衬很透气。',{**a,'content':'filler_or_promotion'},u))
  self.assertFalse(enum_pass('面料很柔软，里衬很透气。','面料很柔软，里衬很透气。',{**a,'fact_ids':['invented']},u))
