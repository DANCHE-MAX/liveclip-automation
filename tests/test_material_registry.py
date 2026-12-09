import tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from datetime import datetime
from liveclip.weekly_material import registry as r
from liveclip.weekly_material.core import ACCOUNTS,TZ

A=next(iter(ACCOUNTS))
class RegistryTests(unittest.TestCase):
 def entries(self,name='demo.mp4'):
  return r.parse_table(['姓名','素材名','上传日期','账号'],[['张三',name,'2026-12-01','直播账号']])
 def test_missing_source_blocks(self):
  with tempfile.TemporaryDirectory() as p:
   with self.assertRaisesRegex(ValueError,'飞书登记表'):r.read_registry(Path(p))
 def test_fields_and_invalid_rows(self):
  entries,issues=self.entries();self.assertEqual(entries[0]['account_id'],A);self.assertFalse(issues)
  entries,issues=r.parse_table(['姓名','素材名','上传日期','账号'],[['张三','x','12.1','直播账号']]);self.assertFalse(entries);self.assertEqual(len(issues),1)
 def test_exact_registered_only(self):
  entries,_=self.entries()
  uploads=[dict(account_id=A,material_id='1',name='demo.mp4',created='2026-12-01 10:00:00'),dict(account_id=A,material_id='2',name='other.mp4',created='2026-12-01 10:00:00')]
  with patch.object(r,'collect_uploads',return_value=uploads):
   rows,issues=r.match_registry(None,entries)
  self.assertEqual([x['material_id'] for x in rows],['1']);self.assertFalse(issues)
 def test_ambiguous_is_not_guessed(self):
  entries,_=self.entries()
  uploads=[dict(account_id=A,material_id=str(i),name='demo.mp4',created='2026-12-01 10:00:00') for i in (1,2)]
  with patch.object(r,'collect_uploads',return_value=uploads):rows,issues=r.match_registry(None,entries)
  self.assertFalse(rows);self.assertEqual(issues[0]['status'],'重名待确认')
 def test_duplicate_registry_not_double_counted(self):
  entries,_=self.entries();entries+=entries
  with patch.object(r,'collect_uploads',return_value=[dict(account_id=A,material_id='1',name='demo.mp4',created='2026-12-01 10:00:00')]):rows,issues=r.match_registry(None,entries)
  self.assertEqual(len(rows),1)
 def test_missing_name_no_fallback(self):
  entries,_=self.entries()
  with patch.object(r,'collect_uploads',return_value=[]):rows,issues=r.match_registry(None,entries)
  self.assertFalse(rows);self.assertEqual(issues[0]['status'],'未匹配')
 def test_old_cache_hidden(self):
  from liveclip.weekly_material.monitor import read_section
  import json
  with tempfile.TemporaryDirectory() as p:
   f=Path(p)/'materials.json';at=datetime(2026,12,3,10,tzinfo=TZ)
   f.write_text(json.dumps(dict(observed_at=at.isoformat(),date='2026-12-03',scope=list(ACCOUNTS),complete=True,rows=[])))
   self.assertEqual(read_section(f,'materials',at)['status'],'pending')
 def test_old_report_cannot_send_without_registered_source(self):
  from liveclip.weekly_material.core import Store
  from liveclip.weekly_material.worker import deliver
  with tempfile.TemporaryDirectory() as p:
   store=Store(Path(p));store.toggle(True)
   store.update_run(phase='ready',week='2026-11-30',generation=store.settings()['generation'],files=['reports/old.png'])
   self.assertEqual(deliver(store,at=datetime(2026,12,7,10,tzinfo=TZ),sender=lambda *args:self.fail('sent old report')),'not_ready')
 def test_full_table_reader_rejects_truncation(self):
  import json
  with tempfile.TemporaryDirectory() as p:
   root=Path(p);(root/'registry_source.json').write_text(json.dumps(dict(url='https://test.feishu.cn/sheets/test',sheet_id='test')))
   data=dict(sheets=[dict(columns=list(r.HEADERS),rows=[['张三','demo','2026/12/01','直播账号']])])
   with patch('liveclip.weekly_material.worker.cli',return_value=data):
    got=r.read_registry(root);self.assertEqual(len(got['entries']),1)
   data['has_more']=True
   with patch('liveclip.weekly_material.worker.cli',return_value=data):
    with self.assertRaisesRegex(ValueError,'不完整'):r.read_registry(root)
 def test_legacy_report_not_exposed_in_views(self):
  from liveclip.weekly_material.core import Store
  from liveclip.weekly_material.server import view
  from liveclip.weekly_material.workbench import build
  with tempfile.TemporaryDirectory() as p:
   store=Store(Path(p));out=store.root/'reports/old/a.png';out.parent.mkdir(parents=True);out.write_bytes(b'old')
   store.update_run(phase='ready',files=['reports/old/a.png'])
   self.assertEqual(view(store)['files'],[])
   self.assertEqual(build(store,automation_root=Path(p)/'empty')['outputs'],[])
 def test_monitor_account_failure_keeps_other_registered_account(self):
  import json
  from liveclip.weekly_material.core import Store
  from liveclip.weekly_material.monitor_collector import refresh
  product='1822285412789258'
  entries,_=r.parse_table(list(r.HEADERS),[['王','a','2026-12-01','直播账号'],['李','b','2026-12-01','lj-推商品']])
  def match(api,group):
   if group[0]['account_id']==A:raise ValueError('blocked')
   return [dict(account_id=product,material_id='2',name='b',created='2026-12-01 00:00:00')],[]
  class API:
   def __init__(self,*args):pass
   def prepare(self):pass
  metrics={'2':dict(impressions=10,clicks=1,ctr=10,cvr=1,cost=2,roi=3,gmv=6)}
  with tempfile.TemporaryDirectory() as p,patch('liveclip.weekly_material.monitor_collector.OfficialAPI',API),patch.object(r,'read_registry',return_value=dict(entries=entries,issues=[],source_mode=r.SOURCE,source_signature='test')),patch.object(r,'match_registry',side_effect=match),patch('liveclip.weekly_material.api.collect_metrics',return_value=metrics):
   store=Store(Path(p));refresh(store,'materials');data=json.loads((store.root/'monitor/materials.json').read_text())
   self.assertFalse(data['complete']);self.assertEqual(data['rows'][0]['account_id'],product)
 def test_trial_allows_blank_owner_only_when_explicit(self):
  columns=list(r.HEADERS);values=[[None,'demo.mp4','2026-11-16','直播账号']]
  entries,issues=r.parse_table(columns,values,allow_blank_owner=True)
  self.assertEqual(entries[0]['owner'],'');self.assertFalse(issues)
  entries,issues=r.parse_table(columns,values)
  self.assertFalse(entries);self.assertTrue(issues)
 def test_batch_candidates_still_require_account_date_and_name(self):
  entries,_=self.entries()
  uploads=[dict(account_id=A,material_id='1',name='demo.mp4',created='2026-12-01 10:00:00'),dict(account_id='1822285412789258',material_id='2',name='demo.mp4',created='2026-12-01 10:00:00'),dict(account_id=A,material_id='3',name='demo.mp4',created='2026-11-30 10:00:00')]
  rows,issues=r.match_candidates(entries,uploads)
  self.assertEqual([x['material_id'] for x in rows],['1']);self.assertFalse(issues)
