import unittest
from liveclip.asr_timestamp_recovery import validate_timestamps,correction_prompt
class TimestampRecoveryTests(unittest.TestCase):
 def test_past_media_end_is_not_clamped(self):
  t={'segments':[{'start':358.7,'end':364.14,'text':'末句'}]}
  with self.assertRaises(ValueError):validate_timestamps(t,361.856)
  self.assertEqual(t['segments'][0]['end'],364.14)
 def test_overlap_and_nonfinite_rejected(self):
  for segments in [[{'start':0,'end':2,'text':'a'},{'start':1,'end':3,'text':'b'}],[{'start':0,'end':float('nan'),'text':'a'}]]:
   with self.assertRaises(ValueError):validate_timestamps({'segments':segments},5)
 def test_valid_sentence_groups(self):
  validate_timestamps({'segments':[{'start':0,'end':1,'text':'a'},{'start':1,'end':2,'text':'b'}]},2)
 def test_prompt_is_single_fixed_repair(self):
  p=correction_prompt('base',361.856)
  self.assertEqual(p,correction_prompt('base',361.856));self.assertIn('361.856',p);self.assertIn('不得简单截断',p)
