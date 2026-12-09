import unittest,tempfile,json
from pathlib import Path
from unittest.mock import patch
from liveclip.tos_audio import credentials,load_config
class TosConfigTests(unittest.TestCase):
 def test_configuration_is_bound_to_selected_bucket(self):
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'config.json';p.write_text(json.dumps({'bucket':'clip-1','region':'cn-shanghai','endpoint':'https://tos-cn-shanghai.volces.com','prefix':'speech-input/','expires_seconds':14400,'require_private_object':True}))
   self.assertEqual(load_config(p)['bucket'],'clip-1')
   r=json.loads(p.read_text());r['endpoint']='https://unrelated.example';p.write_text(json.dumps(r))
   with self.assertRaises(ValueError):load_config(p)
 def test_missing_or_partial_credentials_are_not_configured(self):
  with tempfile.TemporaryDirectory() as tmp,patch.dict('os.environ',{},clear=True):
   p=Path(tmp)/'key.json';self.assertIsNone(credentials(p))
   p.write_text(json.dumps({'access_key_id':'only-id'}));self.assertIsNone(credentials(p))
class TosUploadTests(unittest.TestCase):
 def setUp(self):
  self.config_patch=patch('liveclip.tos_audio.load_config',return_value={'endpoint':'https://tos-cn-shanghai.volces.com','region':'cn-shanghai','bucket':'clip-1','prefix':'speech-input/','expires_seconds':14400,'require_private_object':True})
  self.config_patch.start();self.addCleanup(self.config_patch.stop)
 def test_unknown_upload_never_repeated(self):
  from unittest.mock import Mock
  from liveclip.tos_audio import upload_audio
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp);a=p/'a.wav';a.write_bytes(b'audio');client=Mock();client.put_object.side_effect=TimeoutError
   with self.assertRaises(RuntimeError):upload_audio(a,p/'state',client=client)
   with self.assertRaises(RuntimeError):upload_audio(a,p/'state',client=client)
   self.assertEqual(client.put_object.call_count,1)
 def test_private_upload_verified_and_reused(self):
  from unittest.mock import Mock
  import urllib.error
  from liveclip.tos_audio import upload_audio
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp);a=p/'a.wav';a.write_bytes(b'audio');client=Mock();client.get_object_acl.return_value.owner.id='owner';client.get_object_acl.return_value.grants=[];client.pre_signed_url.return_value.signed_url='https://example.com/audio?signature=secret'
   denied=urllib.error.HTTPError('https://example.com',403,'Denied',{},None)
   with patch('urllib.request.urlopen',side_effect=denied),patch('liveclip.doubao_speech_standard.verify_audio_url') as verify:
    for _ in range(2):self.assertIn('signature=',upload_audio(a,p/'state',client=client))
    self.assertEqual(client.put_object.call_count,1);self.assertEqual(verify.call_count,2)
    self.assertNotIn('signature=secret',(p/'state/verification.json').read_text())
