import unittest
from liveclip import doubao_source_asr as a
class ASRTests(unittest.TestCase):
 def test_audio_windows_cover_source_without_gaps(self):
  self.assertEqual(a.windows(125),[(0,60),(60,120),(120,125)])
 def test_merge_offsets_sentence_times_without_inventing_words(self):
  rows=[{'start':0,'end':60,'decision':{'transcript':'这件抗静电。','segments':[{'id':0,'start':1,'end':4,'text':'这件抗静电。'}]}},{'start':60,'end':65,'decision':{'transcript':'内里透气。','segments':[{'id':0,'start':1,'end':3,'text':'内里透气。'}]}}]
  r=a.merge(rows,65);self.assertEqual(r['segments'][1]['start'],61);self.assertNotIn('words',r);self.assertEqual(r['transcript'],'这件抗静电。内里透气。');self.assertEqual(r['timing_status'],'estimated_sentence_times')
 def test_missing_window_is_not_full_transcript(self):
  with self.assertRaises(ValueError):a.merge([{'start':60,'end':65,'decision':{'transcript':'内里透气','segments':[{'id':0,'start':1,'end':3,'text':'内里透气'}]}}],65)
 def test_text_omission_between_transcript_and_segments_fails(self):
  with self.assertRaises(ValueError):a.validate({'transcript':'内里透气不闷','segments':[{'id':0,'start':0,'end':3,'text':'内里透气'}]},60)
 def test_bad_timestamp_and_prompt_echo_fail(self):
  for row in ({'id':0,'start':-1,'end':3,'text':'正常文字'},{'id':0,'start':0,'end':float('nan'),'text':'正常文字'},{'id':0,'start':0,'end':3,'text':'请用简体中文转写请用简体中文转写'}):
   with self.assertRaises(ValueError):a.validate({'transcript':row['text'],'segments':[row]},60)
