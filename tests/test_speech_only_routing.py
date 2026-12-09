import json,tempfile,unittest,wave
from pathlib import Path
from unittest.mock import patch

class SpeechOnlyRouting(unittest.TestCase):
 def test_pending_queries_do_not_resubmit_upload(self):
  from liveclip.speech_transcription import recognize
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);a=p/'a.wav'
   with wave.open(str(a),'wb') as w:w.setparams((1,2,16000,0,'NONE','not compressed'));w.writeframes(b'\0'*32000)
   with patch('liveclip.speech_transcription.upload_audio',return_value='private'),patch('liveclip.speech_transcription.recognize_standard',side_effect=[{'status':'pending'},{'text':'原话','words':[{'text':'原话','start':0.1,'end':.8}],'duration':1}]) as call,patch('liveclip.speech_transcription.time.sleep'):
    r=recognize(a,p/'out',lambda:None)
   self.assertEqual(r['text'],'原话');self.assertIsNone(call.call_args_list[1].args[2])

 def test_legacy_identity_is_blocked_before_network(self):
  from liveclip.speech_transcription import transcribe
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);(p/'identity.json').write_text('{"asr_policy":"old"}')
   with patch('liveclip.speech_transcription.recognize',side_effect=AssertionError('network')):
    with self.assertRaisesRegex(ValueError,'migration'):transcribe(p/'missing',p/'missing',p,lambda:None)

 def test_word_span_never_interpolates_or_uses_llm_seconds(self):
  from liveclip.speech_transcription import span_bounds
  t={'words':[{'text':'面料','start':12.0,'end':13.0},{'text':'柔软','start':14.0,'end':15.0}]}
  self.assertEqual(span_bounds(t,[0,4]),(12.0,15.0))
  with self.assertRaises(ValueError):span_bounds(t,[1,4])

 def test_seed_cannot_replace_transcript(self):
  from liveclip.speech_transcription import verify_copy
  verify_copy({'transcript':'真实原话'},'真实原话')
  with self.assertRaises(ValueError):verify_copy({'transcript':'改写原话'},'真实原话')

 def test_source_entrypoints_delegate_to_speech(self):
  from liveclip import doubao_source_asr,doubao_text_asr
  for m in [doubao_source_asr,doubao_text_asr]:
   with patch('liveclip.speech_transcription.transcribe',return_value={'provider':'speech'}) as fn:
    self.assertEqual(m.transcribe('s','a','o',lambda:None),{'provider':'speech'})
    fn.assert_called_once()

 def test_speech_failure_never_falls_back_to_seed(self):
  from liveclip.speech_transcription import recognize
  with tempfile.TemporaryDirectory() as d:
   with patch('liveclip.speech_transcription.upload_audio',side_effect=RuntimeError('service unavailable')),patch('liveclip.doubao_audio.review_cached') as seed:
    with self.assertRaises(RuntimeError):recognize('audio',Path(d),lambda:None)
    seed.assert_not_called()

 def test_old_product_transcript_stops_before_render_or_seed(self):
  from liveclip.speech_product_review import review
  with patch('liveclip.speech_product_review.call') as seed,patch('liveclip.speech_product_review.subprocess.run') as render:
   with self.assertRaisesRegex(ValueError,'migration'):review({}, {}, {'asr_policy':'old'},'unused',lambda:None)
   seed.assert_not_called();render.assert_not_called()

 def test_local_recognition_is_disabled(self):
  from liveclip.cached_boundary_recovery import recognize_offline,force_existing_text
  for fn in (recognize_offline,force_existing_text):
   with self.assertRaisesRegex(RuntimeError,'disabled by user policy'):fn('unused','unused','unused')

 def test_exact_seed_request_cannot_be_asr(self):
  from liveclip.speech_transcription import exact_review
  with tempfile.TemporaryDirectory() as d:
   with patch('liveclip.speech_transcription.recognize',return_value={'text':'真实原话'}),patch('liveclip.doubao_audio.review_cached',return_value={'transcript':'真实原话'}) as seed:
    exact_review(None,'old ASR prompt',Path(d)/'a.wav',Path(d)/'cache',[],{},lambda:None)
   prompt=seed.call_args.args[1]
   self.assertIn('只负责审核',prompt);self.assertNotIn('old ASR prompt',prompt)
   self.assertIn('information_score和completeness_score统一采用1至5分',prompt)
   self.assertIn('filler_ratio、product_visible_ratio、empty_ratio仍采用0至1比例',prompt)
   self.assertIn('不因希望通过而抬分',prompt)
