import json,tempfile,unittest
from pathlib import Path
from liveclip import media_lifecycle as m

class LifecycleTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name).resolve()
  (self.root/'config').mkdir();(self.root/'config/media_lifecycle.json').write_text(json.dumps({'enabled':True}))
  self.source=self.root/'source 2026-12-03 23_57-00_03.mp4';self.source.write_bytes(b'source')
  self.clip=self.root/'clip.mp4';self.clip.write_bytes(b'clip')
  self.out=self.root/'outputs/job';self.out.mkdir(parents=True)
 def prepare(self,name='test.zip'):
  return m.prepare_package(self.root,self.out/name,self.source,[{'id':1,'title':'测试','path':str(self.clip),'sha256':m.sha256(self.clip)}])
 def test_cross_midnight_name(self):
  self.assertEqual(m.window_prefix(self.source),'2026年12月03日-23:57-2026年12月04日-00:03')
 def test_prepare_keeps_unsent_files_then_stage_and_sweep(self):
  archive,source,clips=self.prepare();archive.write_bytes(b'zip')
  self.assertEqual(source.parent,self.root/'自动化切片/原片');self.assertTrue(source.exists())
  self.assertEqual(m.sweep(self.root)['deleted_files'],0)
  m.stage(self.root,self.out,[archive],verified=True)
  self.assertFalse(source.exists());self.assertFalse(self.clip.exists());self.assertFalse(archive.exists())
  r=m.sweep(self.root);self.assertGreaterEqual(r['deleted_files'],3)
  self.assertEqual(m.sweep(self.root)['deleted_files'],0)
 def test_unverified_cannot_move(self):
  archive,source,_=self.prepare();archive.write_bytes(b'zip')
  with self.assertRaises(ValueError):m.stage(self.root,self.out,[archive],verified=False)
  self.assertTrue(source.exists())
 def test_unknown_file_in_sent_is_preserved(self):
  m.layout(self.root);p=self.root/'自动化切片/已发送/manual.mp4';p.write_bytes(b'unknown')
  m.sweep(self.root);self.assertTrue(p.exists())
 def test_conflicting_name_never_overwrites(self):
  _,source,_=self.prepare();source.write_bytes(b'changed')
  with self.assertRaises(ValueError):self.prepare()
  self.assertEqual(source.read_bytes(),b'changed')
 def test_shared_unsent_source_retained(self):
  a,source,_=self.prepare();a.write_bytes(b'zip')
  out2=self.root/'outputs/other';out2.mkdir()
  b,_,_=m.prepare_package(self.root,out2/'other.zip',self.source,[]);b.write_bytes(b'zip2')
  m.stage(self.root,self.out,[a],verified=True);self.assertTrue(source.exists())
  m.stage(self.root,out2,[b],verified=True);self.assertFalse(source.exists())
 def test_changed_sent_file_preserved(self):
  a,_,_=self.prepare();a.write_bytes(b'zip');m.stage(self.root,self.out,[a],verified=True)
  p=next((self.root/'自动化切片/已发送').rglob('*.mp4'));p.write_bytes(b'changed')
  r=m.sweep(self.root);self.assertTrue(p.exists());self.assertTrue(r['blocked'])

 def test_interrupted_move_resumes_without_duplicates(self):
  from unittest.mock import patch
  a,_,_=self.prepare();a.write_bytes(b'zip');original=Path.rename;calls=[0]
  def rename(path,dest):
   calls[0]+=1
   if calls[0]==2:raise OSError('interrupted')
   return original(path,dest)
  with patch.object(Path,'rename',rename):
   with self.assertRaises(OSError):m.stage(self.root,self.out,[a],verified=True)
  self.assertEqual(m.stage(self.root,self.out,[a],verified=True)['status'],'staged')
  self.assertGreater(m.sweep(self.root)['deleted_files'],0)
 def test_download_registry_uses_named_original_folder(self):
  from unittest.mock import patch
  from liveclip.download_registry import DownloadRegistry
  db=self.root/'data/downloaded_windows.sqlite3'
  with patch('liveclip.download_registry.DEFAULT_REGISTRY',db):
   registry=DownloadRegistry(db);registry.reserve('stream','2026-12-04T00:00:00+08:00')
   path=registry.finish('stream','2026-12-04T00:00:00+08:00',self.source)
  self.assertEqual(path.parent,self.root/'自动化切片/原片')
  self.assertEqual(path.name,'2026年12月03日-23:57-2026年12月04日-00:03-原片1.mp4')
