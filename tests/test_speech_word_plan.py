import unittest
from liveclip.speech_word_plan import word_plan, accepted, anchor_plan

class WordPlanTests(unittest.TestCase):
 def setUp(self):
  self.t={'words':[{'text':'衣服','start':1.,'end':1.4},{'text':'保暖','start':1.5,'end':2.0},{'text':'然后','start':2.1,'end':2.5}]}
 def test_provider_boundaries_and_reference_frozen_before_second_asr(self):
  p=word_plan(self.t,0,2)
  self.assertEqual((p['start'],p['end'],p['reference']),(1.,2.,'衣服保暖'))
 def test_invalid_indexes_and_duration_rejected(self):
  for a,b in [(-1,2),(0,4),(2,1),(True,2)]:
   with self.assertRaises(ValueError):word_plan(self.t,a,b)
  self.t['words'][1]['end']=62
  with self.assertRaises(ValueError):word_plan(self.t,0,2)
 def test_typo_at_tail_does_not_override_complete_audio_audit(self):
  audit=dict(opening_complete=True,ending_complete=True,visual_matches=True,product_visible=True,unwanted_adjacent_speech=False)
  self.assertTrue(accepted(.96,50,audit))
  for k in audit:
   changed={**audit,k:not audit[k]}
   self.assertFalse(accepted(.99,50,changed))
  self.assertFalse(accepted(.89,50,audit))
  self.assertFalse(accepted(.99,61,audit))

 def test_semantic_quotes_resolve_to_word_boundaries_without_model_arithmetic(self):
  p=anchor_plan(self.t,'衣服','保暖')
  self.assertEqual(p['word_span'],[0,2])
  with self.assertRaises(ValueError):anchor_plan(self.t,'服','保暖')
  with self.assertRaises(ValueError):anchor_plan({'words':self.t['words']*2},'衣服','保暖')

 def test_tail_quote_prefix_typo_can_use_long_unique_exact_suffix(self):
  from liveclip.speech_word_plan import resolve_tail_quote
  source='甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉'
  self.assertEqual(resolve_tail_quote(source,'错'+source[1:]),source)
  with self.assertRaises(ValueError):resolve_tail_quote(source,source[:-1]+'错')
  with self.assertRaises(ValueError):resolve_tail_quote(source*2,'错'+source[1:])

 def test_natural_handles_never_reach_adjacent_words_or_exceed_60(self):
  from liveclip.speech_word_plan import natural_handles
  p=word_plan(self.t,1,2);h=natural_handles(self.t,p,3)
  self.assertGreater(h['start'],1.4);self.assertLess(h['end'],2.1)
  self.assertEqual(h['reference'],p['reference'])
  self.assertLessEqual(h['end']-h['start'],60)
