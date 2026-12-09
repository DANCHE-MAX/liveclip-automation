import unittest,tempfile,wave,json,io
from pathlib import Path
from unittest.mock import patch
from tests.test_doubao_speech import fixture
from liveclip.doubao_speech_standard import recognize_standard
class Response(io.BytesIO):
 def __init__(self,body,code='20000000'):
  super().__init__(json.dumps(body).encode());self.headers={'X-Api-Status-Code':code,'X-Tt-Logid':'test'}
def audio(p):
 with wave.open(str(p),'wb') as f:f.setparams((1,2,16000,0,'NONE',''));f.writeframes(b'\0'*320000)
class StandardTests(unittest.TestCase):
 def test_missing_url_no_submission(self):
  with tempfile.TemporaryDirectory() as tmp,patch('liveclip.doubao_speech_standard.credentials',return_value={'X-Api-Key':'test'}),patch('urllib.request.urlopen') as net:
   p=Path(tmp);audio(p/'a.wav')
   with self.assertRaises(RuntimeError):recognize_standard(p/'a.wav',p/'out')
   net.assert_not_called()
 def test_submit_query_cache_and_no_signed_url_in_receipt(self):
  with tempfile.TemporaryDirectory() as tmp,patch('liveclip.doubao_speech_standard.credentials',return_value={'X-Api-Key':'test'}),patch('liveclip.doubao_speech_standard.verify_audio_url'),patch('urllib.request.urlopen',side_effect=[Response({}),Response(fixture())]) as net:
   p=Path(tmp);audio(p/'a.wav');url='https://example.com/audio.wav?signature=private'
   self.assertEqual(recognize_standard(p/'a.wav',p/'out',url)['status'],'pending')
   r=recognize_standard(p/'a.wav',p/'out');self.assertEqual(r['timing_source'],'provider_word_timestamps')
   self.assertEqual(r,recognize_standard(p/'a.wav',p/'out'));self.assertEqual(net.call_count,2)
   self.assertNotIn('signature=private',(p/'out/receipt.json').read_text())
   self.assertTrue(net.call_args_list[0].args[0].full_url.endswith('/submit'));self.assertTrue(net.call_args_list[1].args[0].full_url.endswith('/query'))
 def test_unknown_submit_resumes_query_never_resubmit(self):
  with tempfile.TemporaryDirectory() as tmp,patch('liveclip.doubao_speech_standard.credentials',return_value={'X-Api-Key':'test'}),patch('liveclip.doubao_speech_standard.verify_audio_url'),patch('urllib.request.urlopen',side_effect=[TimeoutError(),Response(fixture())]) as net:
   p=Path(tmp);audio(p/'a.wav')
   with self.assertRaises(RuntimeError):recognize_standard(p/'a.wav',p/'out','https://example.com/a.wav')
   r=recognize_standard(p/'a.wav',p/'out');self.assertEqual(r['provider'],'doubao_speech_2_standard');self.assertTrue(net.call_args.args[0].full_url.endswith('/query'))
