import unittest
from liveclip.asr_validation import validate_alignment
class AlignmentTests(unittest.TestCase):
 def good(self):return {'words':[{'word':'这件外套','start':0,'end':2},{'word':'采用双层面料','start':2,'end':4}], 'segments':[{'text':'这件外套采用双层面料','start':0,'end':4}]}
 def test_numpy_timestamps_validation_is_json_serializable(self):
  import json
  try:import numpy as np
  except ImportError:self.skipTest('ASR runtime NumPy required')
  r=self.good()
  for w in r['words']:w['start']=np.float64(w['start']);w['end']=np.float64(w['end'])
  json.dumps(validate_alignment(r,10))
 def test_good(self):validate_alignment(self.good(),10)
 def test_echo_split_into_words(self):
  r={'words':[{'word':c,'start':i,'end':i+0.5} for i,c in enumerate('请用简体中文转写'*3)]}
  with self.assertRaisesRegex(ValueError,'prompt_echo'):validate_alignment(r,60)
 def test_repeated_segments(self):
  r=self.good();r['segments']=[{'text':'这是自动产生的虚假重复字幕'}]*5
  with self.assertRaisesRegex(ValueError,'repetition'):validate_alignment(r,60)
 def test_huge_single_word(self):
  r=self.good();r['words']=[{'word':'体','start':1,'end':20}]
  with self.assertRaisesRegex(ValueError,'word_duration'):validate_alignment(r,30)
 def test_nonfinite_and_zero_words(self):
  for words in ([],[{'word':'你好','start':0,'end':float('nan')}],[{'word':'你好','start':0,'end':0}]*30):
   with self.assertRaises(ValueError):validate_alignment({'words':words},30)
 def test_incomplete_coverage_not_assumed_silence(self):
  r=self.good();r['processed_duration']=20
  with self.assertRaisesRegex(ValueError,'coverage'):validate_alignment(r,60)
 def test_invalid_alignment_stops_before_paid_selection(self):
  import tempfile,json,wave
  from pathlib import Path
  from unittest.mock import patch
  from liveclip.clipping_sop import digest
  from liveclip.quality_run import selection
  with tempfile.TemporaryDirectory() as d:
   base=Path(d);source=base/'source.mp4';source.write_bytes(b'source')
   with wave.open(str(base/'source_audio.wav'),'wb') as w:
    w.setnchannels(1);w.setsampwidth(2);w.setframerate(16000);w.writeframes(bytes(60*16000*2))
   (base/'review_report.json').write_text(json.dumps({'source':str(source),'source_sha256':digest(source),'model':'test'}))
   (base/'words.json').write_text(json.dumps({'status':'complete','source_sha256':digest(source),'audio_sha256':digest(base/'source_audio.wav'),'words':[{'word':c,'start':i,'end':i+.2} for i,c in enumerate('请用简体中文转写'*3)]}))
   with patch('liveclip.quality_run.old.probe',return_value={'duration':60}),patch('liveclip.quality_run.review_cached') as paid:
    with self.assertRaisesRegex(ValueError,'prompt_echo'):selection(base,base/'words.json',base/'out')
    paid.assert_not_called()

class LocalRetryTests(unittest.TestCase):
 def test_bounded_fallback_and_cached_failure_never_calls_cloud(self):
  import tempfile,types,sys
  from pathlib import Path
  from unittest.mock import patch,MagicMock
  from liveclip.cached_boundary_recovery import recognize_offline
  def bad():
   words=[types.SimpleNamespace(word=c,start=i,end=i+.2,probability=.9) for i,c in enumerate('请用简体中文转写'*3)]
   return iter([types.SimpleNamespace(start=0,end=24,text='请用简体中文转写'*3,words=words)]),None
  model=MagicMock();model.transcribe.side_effect=lambda *a,**k:bad()
  with tempfile.TemporaryDirectory() as d:
   base=Path(d)
   def sha(p):return '3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671' if Path(p).name=='model.bin' else 'a'*64
   with patch.dict(sys.modules,{'faster_whisper':types.SimpleNamespace(WhisperModel=lambda *a,**k:model)}),patch('liveclip.cached_boundary_recovery.digest',side_effect=sha),patch('liveclip.cached_boundary_recovery.load_pcm_audio',return_value=[0]*960000):
    for _ in range(2):
     with self.assertRaisesRegex(RuntimeError,'disabled by user policy'):recognize_offline(base,base/'source',base/'words.json')
    self.assertEqual(model.transcribe.call_count,0)
    self.assertTrue(all(c.kwargs['initial_prompt'] is None for c in model.transcribe.call_args_list))
    self.assertEqual(model.transcribe.call_args_list,[])
    self.assertFalse((base/'words.json').exists())
