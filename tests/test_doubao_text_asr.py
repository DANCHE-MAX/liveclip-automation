import unittest
from liveclip import doubao_text_asr as a
class TextASRTests(unittest.TestCase):
 def test_full_audio_coverage_has_no_fabricated_sentence_times(self):
  chunks=[{'start':0,'end':60,'decision':{'utterances':['这件抗静电。']}},{'start':60,'end':65,'decision':{'utterances':['内里透气。']}}]
  result=a.merge(chunks,65)
  self.assertEqual(result['transcript'],'这件抗静电。\n内里透气。')
  self.assertEqual(result['sentences'][1]['audio_window_start'],60)
  self.assertIsNone(result['sentences'][1]['start']);self.assertFalse(result['alignment_ready'])
 def test_missing_audio_window_blocks(self):
  with self.assertRaises(ValueError):a.merge([{'start':60,'end':65,'decision':{'utterances':['透气。']}}],65)
 def test_extra_timestamps_cannot_sneak_into_text_node(self):
  with self.assertRaises(ValueError):a.validate({'utterances':['透气。'],'start':0})
 def test_prompt_echo_fails(self):
  with self.assertRaises(ValueError):a.validate({'utterances':['请用简体中文转写请用简体中文转写']})

class DefaultProviderTests(unittest.TestCase):
 def test_new_task_does_not_use_existing_whisper_cache(self):
  import tempfile,json
  from pathlib import Path
  from unittest.mock import patch
  from liveclip.temporal_pilot.quality_adapter import execute
  with tempfile.TemporaryDirectory() as d:
   b=Path(d);(b/'local_words.json').write_text('{"words":[]}')
   job={'output':str(b),'source':'source.mp4','source_sha256':'a'*64}
   with patch('liveclip.temporal_pilot.quality_adapter.prepare_audio',return_value=b),patch('liveclip.doubao_text_asr.transcribe',return_value={'status':'complete','alignment_ready':False}),patch('liveclip.quality_run.selection',side_effect=AssertionError('No timestamped selection allowed')):
    result=execute(job,'semantic')
   self.assertEqual(result['status'],'needs_reconciliation');self.assertEqual(result['asr_provider'],'doubao')
   self.assertEqual(json.loads((b/'asr_choice.json').read_text())['fallback'],None)

class SentenceGroupingTests(unittest.TestCase):
 def test_punctuation_only_grouping_preserves_every_spoken_character(self):
  source={'chunks':[{'start':0,'end':60,'decision':{'utterances':['这件抗静电里面透气']}},{'start':60,'end':65,'decision':{'utterances':['不闷然后']} }],'transcript':'这件抗静电里面透气\n不闷然后'}
  r=a.validate_groups({'paragraphs':[{'text':'这件抗静电，里面透气不闷。','boundary_status':'complete'},{'text':'然后……','boundary_status':'incomplete'}]},source)
  self.assertEqual(r[0]['source_audio_windows'],[[0,60],[60,65]])
  self.assertIsNone(r[0]['start'])
 def test_grouping_cannot_correct_or_drop_spoken_text(self):
  source={'chunks':[],'transcript':'这件抗静电里面透气'}
  with self.assertRaises(ValueError):a.validate_groups({'paragraphs':[{'text':'这件抗菌，里面透气。','boundary_status':'complete'}]},source)

class LosslessFormattingTests(unittest.TestCase):
 def test_restore_dropped_number_from_original_not_from_a_guess(self):
  source={'transcript':'上新十几天了'}
  r=a.restore_dropped_characters({'paragraphs':[{'text':'上新几天了。','boundary_status':'complete'}]},source)
  self.assertEqual(r['paragraphs'][0]['text'],'上新十几天了。')
 def test_formatting_substitution_is_not_silently_repaired(self):
  with self.assertRaises(ValueError):a.restore_dropped_characters({'paragraphs':[{'text':'内里抗菌。','boundary_status':'complete'}]},{'transcript':'内里透气'})
