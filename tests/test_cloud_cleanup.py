import json, tempfile, unittest
from pathlib import Path
from liveclip import cloud_cleanup as c
from liveclip.large_cloud_delivery import sha256

class Remote:
 def __init__(self):self.bad=False
 def call(self,args):
  if self.bad:raise RuntimeError('remote unavailable')
  if args[0]=='im':return {'messages':[{'message_id':'m','chat_id':'g','sender':{'id':'bot'},'deleted':False,'msg_type':'text','content':'archive.zip https://x/file/t'}]}
  return {'metas':[{'doc_token':'t','title':'archive.zip','url':'https://x/file/t'}]}
 def permissions(self,token):
  return {'link_share_entity':'closed','external_access':False,'security_entity':'anyone_can_view','share_entity':'only_full_access'},[{'member_type':'openchat','member_id':'g','perm':'view'}]

class CleanupTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve();self.out=self.root/'outputs/batch';self.j=self.out/'cloud_01';self.j.mkdir(parents=True)
  self.z=self.out/'archive.zip';self.z.write_bytes(b'archive');self.copy=self.j/'download_verified.zip';self.copy.write_bytes(b'archive');self.remote=Remote()
  self.config={'chat_id':'g','app_id':'bot'}
  self.write('delivery_identity',{'config':self.config,'package':{'path':str(self.z),'sha256':sha256(self.z),'size':7}})
  self.write('finish',{'file_token':'t'});self.write('send',{'message_id':'m'});self.write('send_intent',{'chat_id':'g','text':'archive.zip https://x/file/t'})
  self.write('download_verification',{'token':'t','sha256':sha256(self.z),'owner_bot_bytes_verified':True,'recipient_download_verified':False})
 def tearDown(self):self.tmp.cleanup()
 def write(self,name,value):(self.j/(name+'.json')).write_text(json.dumps(value))
 def run_cleanup(self,apply=False):return c.cleanup_package(self.root,self.j,self.config,self.remote,apply=apply)
 def test_preview_preserves_and_apply_deletes_without_recipient_ack(self):
  self.assertEqual(self.run_cleanup()['status'],'ready');self.assertTrue(self.z.exists())
  r=self.run_cleanup(True);self.assertEqual(r['status'],'complete');self.assertEqual(r['deleted_bytes'],14);self.assertFalse(self.z.exists());self.assertFalse(self.copy.exists());self.assertTrue((self.j/'send.json').exists())
  self.assertEqual(self.run_cleanup(True)['status'],'complete')
 def test_changed_local_copy_blocks_all_deletion(self):
  self.copy.write_bytes(b'other')
  with self.assertRaises(ValueError):self.run_cleanup(True)
  self.assertTrue(self.z.exists())
 def test_missing_archive_does_not_prevent_verified_copy_cleanup(self):
  self.z.unlink();self.assertEqual(self.run_cleanup(True)['deleted_bytes'],7)
 def test_wrong_group_blocks(self):
  self.config={'chat_id':'wrong','app_id':'bot'}
  with self.assertRaises(ValueError):self.run_cleanup(True)
  self.assertTrue(self.z.exists())
 def test_remote_failure_keeps_files(self):
  self.remote.bad=True
  with self.assertRaises(RuntimeError):self.run_cleanup(True)
  self.assertTrue(self.z.exists())
 def test_symlink_is_never_deleted(self):
  self.copy.unlink();self.copy.symlink_to(self.z)
  with self.assertRaises(ValueError):self.run_cleanup(True)
  self.assertTrue(self.z.exists())
 def test_file_recreated_after_cleanup_is_not_deleted(self):
  self.run_cleanup(True);self.z.write_bytes(b'new unrelated file');self.run_cleanup(True);self.assertTrue(self.z.exists())

 def test_wrong_permission_keeps_files(self):
  self.remote.permissions=lambda token: ({},[])
  with self.assertRaises(ValueError):self.run_cleanup(True)
  self.assertTrue(self.z.exists())
 def test_partial_cleanup_resume_keeps_prior_deleted_accounting(self):
  from unittest.mock import patch
  original=Path.unlink
  def unlink(path,*args,**kwargs):
   if path==self.copy:raise OSError('simulated disk error')
   return original(path,*args,**kwargs)
  with patch.object(Path,'unlink',unlink):
   with self.assertRaises(OSError):self.run_cleanup(True)
  self.assertFalse(self.z.exists());self.assertTrue(self.copy.exists())
  r=self.run_cleanup(True);self.assertEqual(r['deleted_bytes'],14)
