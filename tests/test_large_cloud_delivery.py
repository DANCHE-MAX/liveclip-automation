import json,tempfile,unittest
from pathlib import Path
from liveclip.large_cloud_delivery import Journal,ReconciliationRequired,upload_blocks,sha256,build_topic_zip,verify_group_access

class Adapter:
 def __init__(self):self.calls=[]
 def prepare(self,path):self.calls.append('prepare');return {'upload_id':'u','block_size':4,'block_num':3}
 def part(self,uid,seq,data):self.calls.append(('part',seq));return {}
 def finish(self,uid,count):self.calls.append('finish');return {'file_token':'f'}

class LargeCloudTests(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve();self.file=self.root/'test.zip';self.file.write_bytes(b'0123456789')
 def tearDown(self):self.tmp.cleanup()
 def test_resume_completed_blocks_without_reupload(self):
  client=Adapter();journal=Journal(self.root/'audit');checks=[0]
  def gate():
   checks[0]+=1
   if checks[0]==3:raise RuntimeError('pause')
  with self.assertRaises(RuntimeError):upload_blocks(self.file,journal,client,gate)
  self.assertEqual(client.calls,['prepare',('part',0)])
  result=upload_blocks(self.file,journal,client,lambda:None)
  self.assertEqual(result['file_token'],'f');self.assertEqual(client.calls.count(('part',0)),1)
 def test_unknown_mutation_never_replayed(self):
  j=Journal(self.root/'audit');calls=[]
  def uncertain():calls.append(1);raise TimeoutError()
  with self.assertRaises(TimeoutError):j.once('send',{'a':1},uncertain,lambda:None)
  with self.assertRaises(ReconciliationRequired):j.once('send',{'a':1},uncertain,lambda:None)
  self.assertEqual(calls,[1])
 def test_changed_source_refused_on_resume(self):
  c=Adapter();j=Journal(self.root/'audit');upload_blocks(self.file,j,c,lambda:None);self.file.write_bytes(b'changed')
  with self.assertRaises(ValueError):upload_blocks(self.file,j,c,lambda:None)
 def test_signature_change_refused(self):
  j=Journal(self.root/'audit');j.once('grant',{'group':'a'},lambda:{},lambda:None)
  with self.assertRaises(ValueError):j.once('grant',{'group':'b'},lambda:{},lambda:None)
 def test_source_in_each_zip_and_counts_exclude_source(self):
  clip=self.root/'clip.mp4';clip.write_bytes(b'clip')
  r=build_topic_zip(self.root/'topic.zip',self.file,[{'path':str(clip),'sha256':sha256(clip),'id':1,'title':'测试'}],'主题')
  self.assertEqual(r['clip_count'],1)
  import zipfile
  with zipfile.ZipFile(r['path']) as z:self.assertEqual(sum(x.endswith('.mp4') for x in z.namelist()),1);self.assertEqual(z.read('原片/test.zip'),self.file.read_bytes())
 def test_changed_clip_blocks_package_reuse(self):
  clip=self.root/'clip.mp4';clip.write_bytes(b'clip');rows=[{'path':str(clip),'sha256':sha256(clip),'id':1,'title':'测试'}]
  build_topic_zip(self.root/'topic.zip',self.file,rows,'主题');clip.write_bytes(b'bad')
  with self.assertRaises(ValueError):build_topic_zip(self.root/'topic.zip',self.file,rows,'主题')
 def test_group_readback_and_download_settings_required(self):
  settings={'link_share_entity':'closed','external_access':False,'share_entity':'only_full_access','security_entity':'anyone_can_view'}
  members=[{'member_type':'openchat','member_id':'oc_test','perm':'view'}]
  verify_group_access(settings,members,'oc_test')
  with self.assertRaises(ValueError):verify_group_access(settings,[],'oc_test')
  with self.assertRaises(ValueError):verify_group_access({**settings,'security_entity':'only_full_access'},members,'oc_test')
 def test_completed_upload_idempotent(self):
  c=Adapter();j=Journal(self.root/'audit');upload_blocks(self.file,j,c,lambda:None);n=len(c.calls);upload_blocks(self.file,j,c,lambda:None);self.assertEqual(len(c.calls),n)
if __name__=='__main__':unittest.main()

class DeliveryGateTests(unittest.TestCase):
 def setUp(self):
  from unittest.mock import patch
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name).resolve();out=self.root/'outputs/batch';out.mkdir(parents=True);self.zip=out/'test.zip';self.zip.write_bytes(b'0123456789');self.manifest=out/'package_manifest.json';self.config=self.root/'config.json'
  self.config.write_text(json.dumps({'enabled':True,'allowed_manifest':'outputs/batch/package_manifest.json','profile':'p','chat_id':'oc','app_id':'cli'}));self.manifest.write_text(json.dumps({'packages':[{'path':str(self.zip),'sha256':sha256(self.zip),'size':10,'clip_count':1,'topic':'t'}]}))
  self.client=self.Fake(self.root);self.patch=patch('liveclip.large_cloud_delivery.BotCLI',return_value=self.client);self.patch.start();self.addCleanup(self.patch.stop)
 class Fake(Adapter):
  def __init__(self,root):super().__init__();self.root=root;self.sent=0;self.fail_read=False;self.bad_acl=False;self.fail_preflight=False;self.fail_download=False
  def preflight(self):
   if self.fail_preflight:
    from liveclip.large_cloud_delivery import CLIError
    raise CLIError({'ok':False,'error':{'code':99991672}})
   return {}
  def permissions(self,token):return {'link_share_entity':'closed','external_access':False,'share_entity':'only_full_access','security_entity':'anyone_can_view'},([] if self.bad_acl else [{'member_type':'openchat','member_id':'oc','perm':'view'}])
  def call(self,args):
   if args[0:2]==['drive','+download']:
    (self.root/args[args.index('--output')+1]).write_bytes(b'bad' if self.fail_download else b'0123456789');return {}
   if args[0:2]==['drive','metas']:return {'metas':[{'doc_token':'f','title':'test.zip','url':'https://example.test/file/f'}]}
   if args[0:2]==['im','+messages-send']:self.sent+=1;self.text=args[args.index('--text')+1];return {'message_id':'om'}
   if args[0:2]==['im','+messages-mget']:
    if self.fail_read:raise RuntimeError('readback unavailable')
    return {'messages':[{'message_id':'om','chat_id':'oc','sender':{'id':'cli'},'deleted':False,'msg_type':'text','content':self.text}]}
   return {}
 def run_delivery(self):
  from liveclip.large_cloud_delivery import deliver
  return deliver(self.root,self.config,self.manifest)
 def test_readback_failure_resumes_without_second_send(self):
  self.client.fail_read=True
  with self.assertRaises(RuntimeError):self.run_delivery()
  self.client.fail_read=False;self.run_delivery();self.assertEqual(self.client.sent,1)
 def test_missing_group_permission_blocks_send(self):
  self.client.bad_acl=True
  with self.assertRaises(ValueError):self.run_delivery()
  self.assertEqual(self.client.sent,0)
 def test_remote_bytes_mismatch_blocks_send(self):
  self.client.fail_download=True
  with self.assertRaises(ValueError):self.run_delivery()
  self.assertEqual(self.client.sent,0)
 def test_missing_scope_blocks_before_upload(self):
  self.client.fail_preflight=True
  with self.assertRaises(RuntimeError):self.run_delivery()
  self.assertEqual(self.client.calls,[]);self.assertEqual(self.client.sent,0)

 def test_group_cleanup_enabled_deletes_zip_and_resume_does_not_send(self):
  (self.root/'config').mkdir(exist_ok=True)
  (self.root/'config/group_cleanup.json').write_text(json.dumps({'enabled':True,'chat_id':'oc','app_id':'cli'}))
  self.run_delivery()
  self.assertFalse(self.zip.exists())
  self.run_delivery()
  self.assertEqual(self.client.sent,1)

 def test_managed_delivery_moves_then_local_sweep_deletes(self):
  from liveclip import media_lifecycle as m
  (self.root/'config').mkdir(exist_ok=True)
  (self.root/'config/media_lifecycle.json').write_text(json.dumps({'enabled':True}))
  source=self.root/'source 2026-12-03 01_37-01_43.mp4';source.write_bytes(b'source')
  archive,_,_=m.prepare_package(self.root,self.zip,source,[])
  archive.write_bytes(self.zip.read_bytes());self.zip.unlink()
  manifest=json.loads(self.manifest.read_text());manifest['packages'][0]['path']=str(archive);self.manifest.write_text(json.dumps(manifest))
  self.run_delivery()
  self.assertFalse(archive.exists());self.assertTrue(list((self.root/'自动化切片/已发送').rglob('*.zip')))
  self.run_delivery();self.assertEqual(self.client.sent,1)
  self.assertGreater(m.sweep(self.root)['deleted_files'],0)
