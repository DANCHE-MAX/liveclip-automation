import unittest,tempfile,threading,json,urllib.request,urllib.error
from pathlib import Path
from liveclip.weekly_material.server import make_server
from liveclip.weekly_material.core import Store
class HTTPTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.store=Store(Path(self.tmp.name));self.server=make_server(self.store,0);self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start();self.base='http://127.0.0.1:'+str(self.server.server_port)
 def tearDown(self):self.server.shutdown();self.server.server_close();self.tmp.cleanup()
 def request(self,path,data=None,headers=None):
  h={'Content-Type':'application/json'};h.update(headers or {})
  req=urllib.request.Request(self.base+path,data=None if data is None else json.dumps(data).encode(),headers=h)
  return urllib.request.urlopen(req)
 def test_disabled_and_toggle(self):
  with self.request('/api/state') as r:self.assertFalse(json.load(r)['enabled'])
  with self.request('/api/enabled',{'enabled':True},{'X-Control-Token':self.server.control_token}) as r:self.assertTrue(json.load(r)['enabled'])
  self.assertTrue(self.store.settings()['enabled'])
 def test_csrf_and_bad_inputs(self):
  for headers,value,code in [({},True,403),({'X-Control-Token':self.server.control_token,'Origin':'https://evil.example'},True,403),({'X-Control-Token':self.server.control_token},'yes',400)]:
   with self.assertRaises(urllib.error.HTTPError) as exc:self.request('/api/enabled',{'enabled':value},headers)
   self.assertEqual(exc.exception.code,code)
 def test_download_traversal_and_no_arbitrary_host(self):
  with self.assertRaises(urllib.error.HTTPError):self.request('/files/../state.json')
  with self.assertRaises(urllib.error.HTTPError):self.request('/api/state',headers={'Host':'evil.example'})
 def test_ui_and_download(self):
  with self.request('/') as r:self.assertIn('电商工作台',r.read().decode())
  with self.request('/materials/weekly') as r:self.assertIn('开启每周任务',r.read().decode())
  with self.request('/api/workbench') as r:self.assertEqual(len(json.load(r)['modules']),4)
  out=self.store.root/'reports/a';out.mkdir(parents=True);(out/'a.xlsx').write_bytes(b'xlsx')
  from liveclip.weekly_material.registry import SOURCE,signature
  (self.store.root/'registry_source.json').write_text(json.dumps(dict(url='https://test.feishu.cn/sheets/test',sheet_id='test')))
  self.store.update_run(files=['reports/a/a.xlsx'],source_mode=SOURCE,source_signature=signature(self.store.root))
  with self.request('/files/reports/a/a.xlsx') as r:self.assertEqual(r.read(),b'xlsx')
if __name__=='__main__':unittest.main()

class MonitorHTTPTests(unittest.TestCase):
 setUp=HTTPTests.setUp
 tearDown=HTTPTests.tearDown
 request=HTTPTests.request
 def test_detail_page_and_read_only_data(self):
  with self.request('/qianchuan/monitor') as r:self.assertIn('投放明细',r.read().decode())
  with self.request('/api/qianchuan/monitor') as r:
   data=json.load(r);self.assertEqual(set(data['sections']),{'plans','products','materials'})
  with self.request('/') as r:self.assertIn('href="/qianchuan/monitor"',r.read().decode())
  with self.assertRaises(urllib.error.HTTPError):self.request('/api/qianchuan/monitor',{'enabled':True},{'X-Control-Token':self.server.control_token})
