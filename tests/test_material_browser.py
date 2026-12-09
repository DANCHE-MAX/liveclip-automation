"""Offline official-UI contract tests: all navigation intercepted, no ad API."""
import tempfile,unittest
from pathlib import Path
from liveclip.material_browser import Browser,NeedsLogin
from liveclip.material_worker import ACCOUNT
HTML='''<body><span>ID：1795124141125659</span><input placeholder="请输入视频名称/ID搜索"><table><tr><td><input type=checkbox onchange="document.getElementById('selection').textContent='已选1个'"></td><td>直播切片_test.mp4</td><td>ID：123</td></tr></table><span>共 1 条记录</span><span id=selection></span><button onclick="document.getElementById('dialog').hidden=false">添加标签</button><div id=dialog hidden><span>批量添加标签</span><span>素材名称</span><span>直播切片_test.mp4</span><span>素材ID: 123</span><input placeholder="请输入标签名称搜索"><label><input type=checkbox onchange="document.getElementById('count').textContent=this.checked?'已选(1/10)':'已选(0/10)'"><span>切片</span></label><span id=count>已选(0/10)</span><button>取消</button><button onclick="document.getElementById('receipt').textContent='submitted';document.getElementById('dialog').hidden=true">确认</button></div><p id=receipt></p></body>'''
class Tests(unittest.TestCase):
 def setUp(self):
  from playwright.sync_api import sync_playwright
  self.tmp=tempfile.TemporaryDirectory();self.b=Browser(Path(self.tmp.name)/'profile');self.b.pw=sync_playwright().start();self.b.context=self.b.pw.chromium.launch_persistent_context(str(self.b.profile),channel='chrome',headless=True);self.b.page=self.b.context.new_page();self.b.page.set_default_timeout(1500)
  self.b.page.route('**/*',lambda route:route.fulfill(status=200,content_type='text/html; charset=utf-8',body=HTML));self.target={'account':ACCOUNT,'material_id':'123','filename':'直播切片_test.mp4'}
 def tearDown(self):self.b.close();self.tmp.cleanup()
 def test_logged_in_workbench_opens_exact_account(self):
  self.b.page.unroute('**/*');visited={'library':0}
  bridge='<input placeholder="请输入账户名称、ID、标签、备注"><table><tr><td>ID：1795124141125659</td><td><a target="_blank" href="https://qianchuan.jinritemai.com/overall-prom?aavid=1795124141125659">CANOTWAIT运动旗舰店-LJ</a></td></tr></table>'
  def route(r):
   url=r.request.url
   if 'video-library' in url:visited['library']+=1
   r.fulfill(status=200,content_type='text/html; charset=utf-8',body=bridge if 'business.oceanengine.com' in url else HTML)
  self.b.context.route('**/*',route)
  original=self.b.page.goto
  def redirect_once(url,**kw):
   self.b.page.goto=original
   return original('https://business.oceanengine.com/accounts',**kw)
  self.b.page.goto=redirect_once;self.b.login_check()
  self.assertEqual(visited['library'],1);self.assertEqual(self.b.page.get_by_placeholder('请输入视频名称/ID搜索',exact=True).count(),1)
 def test_counter_can_contain_clear_button(self):
  self.b.page.unroute('**/*')
  fixture=HTML.replace("document.getElementById('count').textContent=this.checked?'已选(1/10)':'已选(0/10)'", "document.getElementById('count').innerHTML=(this.checked?'已选(1/10)':'已选(0/10)')+'<button>清空</button>'")
  self.b.page.route('**/*',lambda r:r.fulfill(status=200,content_type='text/html; charset=utf-8',body=fixture))
  self.b.prepare(self.target,None);self.b.submit(self.target)
  self.assertEqual(self.b.page.locator('#receipt').inner_text(),'submitted')
 def test_prepare_is_not_submit(self):
  evidence=self.b.prepare(self.target,None);self.assertEqual(evidence['tags'],[]);self.assertEqual(self.b.page.locator('#receipt').inner_text(),'');self.b.submit(self.target);self.assertEqual(self.b.page.locator('#receipt').inner_text(),'submitted')
 def test_changed_target_cannot_submit(self):
  self.b.prepare(self.target,None)
  with self.assertRaises(RuntimeError):self.b.submit({**self.target,'material_id':'999'})
  self.assertEqual(self.b.page.locator('#receipt').inner_text(),'')
 def test_unknown_existing_labels_stop(self):
  self.b.page.unroute('**/*');self.b.page.route('**/*',lambda r:r.fulfill(status=200,content_type='text/html; charset=utf-8',body=HTML.replace('已选(0/10)','已选(1/10)')))
  with self.assertRaisesRegex(RuntimeError,'Existing labels unknown'):self.b.prepare(self.target,None)
if __name__=='__main__':unittest.main()
