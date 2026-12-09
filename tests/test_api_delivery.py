import json,tempfile,unittest,hashlib
from pathlib import Path
from liveclip.api_delivery import run
class Fake:
 def __init__(self):self.sent=0;self.reads=0;self.fail_send=False;self.fail_read=False
 def prepare(self,path,config,audit,check):return {'url':'https://example.com/file','file_token':'f'}
 def send(self,text,config,key,audit,check):
  self.sent+=1
  if self.fail_send:raise TimeoutError('uncertain')
  return 'om_test'
 def read(self,mid,config):
  self.reads+=1
  if self.fail_read:raise TimeoutError('read failed')
  return {'ok':True,'data':{'messages':[{'message_id':mid,'chat_id':'oc_ext','sender':{'id':'ou_me'},'deleted':False,'msg_type':'text','content':self.text}]}}
class ApiTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
  (self.root/'config').mkdir();(self.root/'config/feishu_api_delivery.json').write_text(json.dumps({'enabled':True,'identity':'user','sender_open_id':'ou_me','recipient':{'chat_id':'oc_ext','open_id':'ou_ext'},'transport':'drive_private_link'}))
  self.sp=self.root/'outputs/reviewed_delivery/batches/test/delivery_state.json';self.sp.parent.mkdir(parents=True)
  p=self.sp.parent/'batch.zip';p.write_bytes(b'zip');self.state={'format_version':'single_batch_zip_v1','status':'ready','batch_id':'b','clips':[],'original_keys':[],'archives':{'batch':{'path':str(p),'sha256':hashlib.sha256(b'zip').hexdigest(),'status':'ready','send_attempt_count':0}}};self.save();self.f=Fake()
  self.f.text='剪辑批次：batch.zip\n下载链接：https://example.com/file\n仅指定收件人可访问。'
 def save(self):self.sp.write_text(json.dumps(self.state))
 def test_once_and_readback(self):
  self.assertEqual(run(self.root,self.sp,self.f)['status'],'sent_post_upload_pending')
  run(self.root,self.sp,self.f);self.assertEqual(self.f.sent,1)
 def test_existing_gui_sent_is_skipped(self):
  self.state['archives']['batch']['status']='sent';self.save();run(self.root,self.sp,self.f);self.assertEqual(self.f.sent,0)
 def test_unknown_send_never_repeats(self):
  self.f.fail_send=True
  with self.assertRaises(TimeoutError):run(self.root,self.sp,self.f)
  with self.assertRaises(ValueError):run(self.root,self.sp,self.f)
  self.assertEqual(self.f.sent,1)
 def test_readback_retry_does_not_resend(self):
  self.f.fail_read=True
  with self.assertRaises(TimeoutError):run(self.root,self.sp,self.f)
  self.f.fail_read=False;run(self.root,self.sp,self.f);self.assertEqual(self.f.sent,1);self.assertEqual(self.f.reads,2)
 def test_unknown_gui_and_changed_file_block(self):
  self.state['archives']['batch']['status']='sending';self.save()
  with self.assertRaises(ValueError):run(self.root,self.sp,self.f)
  self.state['archives']['batch']['status']='ready';self.save();(self.sp.parent/'batch.zip').write_bytes(b'changed')
  with self.assertRaises(ValueError):run(self.root,self.sp,self.f)
  self.assertEqual(self.f.sent,0)
 def test_changed_recipient_cannot_resume(self):
  self.f.fail_read=True
  with self.assertRaises(TimeoutError):run(self.root,self.sp,self.f)
  p=self.root/'config/feishu_api_delivery.json';c=json.loads(p.read_text());c['recipient']['chat_id']='oc_other';p.write_text(json.dumps(c))
  with self.assertRaises(ValueError):run(self.root,self.sp,self.f)
 def test_api_owned_not_offered_to_gui(self):
  from liveclip.delivery_recovery import plan
  self.f.fail_read=True
  with self.assertRaises(TimeoutError):run(self.root,self.sp,self.f)
  result=plan(self.root);self.assertEqual(result['send'],[]);self.assertEqual(len(result['api']),1)
 def test_disabled_prevents_claim(self):
  p=self.root/'config/feishu_api_delivery.json';c=json.loads(p.read_text());c['enabled']=False;p.write_text(json.dumps(c))
  with self.assertRaises(ValueError):run(self.root,self.sp,self.f)
  self.assertNotIn('api_delivery',json.loads(self.sp.read_text()))
 def test_pilot_allowlist_blocks_other_batch(self):
  p=self.root/'config/feishu_api_delivery.json';c=json.loads(p.read_text());c['allowed_state_paths']=[];p.write_text(json.dumps(c))
  with self.assertRaises(ValueError):run(self.root,self.sp,self.f)
  self.assertEqual(self.f.sent,0)
 def test_denied_api_write_is_saved_and_not_repeated(self):
  from liveclip.api_delivery import CLI,APIError
  from unittest.mock import patch
  cli=CLI(self.root);audit=self.sp.parent/'audit';audit.mkdir()
  response={'ok':False,'error':{'code':230027}}
  with patch.object(cli,'call',side_effect=APIError(response)) as call:
   with self.assertRaises(APIError):cli.write('send',['send'],audit,lambda:None)
   with self.assertRaises(ValueError):cli.write('send',['send'],audit,lambda:None)
   self.assertEqual(call.call_count,1)
  self.assertEqual(json.loads((audit/'send_error.json').read_text()),response)
