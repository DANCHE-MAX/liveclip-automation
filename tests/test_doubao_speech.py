import unittest,tempfile,json,wave
from pathlib import Path
from unittest.mock import patch
from liveclip.doubao_speech import validate_result,locate,recognize

def fixture(text='甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳'):
 return {'audio_info':{'duration':10000},'result':{'text':text,'utterances':[{'text':text,'start_time':0,'end_time':len(text)*100,'words':[{'text':c,'start_time':i*100,'end_time':(i+1)*100} for i,c in enumerate(text)]}]}}
class SpeechTests(unittest.TestCase):
 def test_word_times_and_exact_anchors(self):
  r=validate_result(fixture(),10);x=locate(r,r['text']);self.assertEqual((x['start'],x['end']),(0,1.6))
 def test_invalid_or_missing_word_timestamps_fail(self):
  for mode in ['missing','outside','reverse']:
   r=fixture();w=r['result']['utterances'][0]['words']
   if mode=='missing':w.clear()
   if mode=='outside':w[-1]['end_time']=20000
   if mode=='reverse':w[1]['start_time']=0
   with self.assertRaises(ValueError):validate_result(r,10)
 def test_missing_words_not_fabricated_from_sentence_time(self):
  r=fixture();r['result']['utterances'][0]['words'].pop()
  with self.assertRaises(ValueError):validate_result(r,10)
 def test_duplicate_anchor_rejected(self):
  r=validate_result(fixture('甲乙丙丁戊己庚辛壬癸子丑'*2),10)
  with self.assertRaises(ValueError):locate(r,'甲乙丙丁戊己庚辛壬癸子丑')
 def test_missing_credentials_never_calls_network(self):
  with tempfile.TemporaryDirectory() as tmp,patch('liveclip.doubao_speech.credentials',return_value={}),patch('urllib.request.urlopen') as net:
   with self.assertRaises(RuntimeError):recognize(Path(tmp)/'a.wav',Path(tmp)/'out')
   net.assert_not_called()
 def test_uncertain_request_never_retries(self):
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp);a=p/'a.wav'
   with wave.open(str(a),'wb') as f:f.setparams((1,2,16000,0,'NONE',''));f.writeframes(b'\0'*32000)
   with patch('liveclip.doubao_speech.credentials',return_value={'X-Api-Key':'test'}),patch('urllib.request.urlopen',side_effect=TimeoutError) as net:
    with self.assertRaises(RuntimeError):recognize(a,p/'out')
    with self.assertRaises(RuntimeError):recognize(a,p/'out')
    self.assertEqual(net.call_count,1)
 def test_completed_receipt_reuses_result_without_network(self):
  import io
  class Response(io.BytesIO):
   headers={'X-Api-Status-Code':'20000000','X-Tt-Logid':'test-log'}
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp);a=p/'a.wav'
   with wave.open(str(a),'wb') as f:f.setparams((1,2,16000,0,'NONE',''));f.writeframes(b'\0'*320000)
   with patch('liveclip.doubao_speech.credentials',return_value={'X-Api-Key':'secret-test-key'}),patch('urllib.request.urlopen',return_value=Response(json.dumps(fixture()).encode())) as net:
    first=recognize(a,p/'out');second=recognize(a,p/'out')
    self.assertEqual(first,second);self.assertEqual(net.call_count,1)
    self.assertNotIn('secret-test-key',(p/'out/receipt.json').read_text())
    (p/'out/response.json').write_text('{}')
    with self.assertRaises(ValueError):recognize(a,p/'out')
 def test_untimed_whitespace_preserves_real_word_validation(self):
  r=fixture();r['result']['utterances'][0]['words'].insert(1,{'text':' ','start_time':-1,'end_time':-1})
  self.assertEqual(len(validate_result(r,10)['words']),16)
  r['result']['utterances'][0]['words'][1]['text']='甲'
  with self.assertRaises(ValueError):validate_result(r,10)
