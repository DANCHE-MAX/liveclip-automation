"""Dedicated official-UI browser. Only the final tag confirmation is a write."""
import re,time
from pathlib import Path
from urllib.parse import urlsplit,parse_qs
from .material_worker import ACCOUNT

class NeedsLogin(RuntimeError):pass

class Browser:
 def __init__(self,profile):self.profile=Path(profile);self.context=None;self.navigation_started=False;self.account_identity=None
 def start(self):
  if self.context:return
  from playwright.sync_api import sync_playwright
  self.pw=sync_playwright().start()
  self.context=self.pw.chromium.launch_persistent_context(str(self.profile),channel='chrome',headless=False,accept_downloads=False)
  self.page=self.context.pages[0] if self.context.pages else self.context.new_page();self.page.set_default_timeout(12000)
 def close(self):
  if self.context:self.context.close();self.pw.stop();self.context=None;self.navigation_started=False
 def login_check(self):
  self.start()
  url='https://qianchuan.jinritemai.com/tools/creative-management/video-library?aavid='+ACCOUNT
  search=self.page.get_by_placeholder('请输入视频名称/ID搜索',exact=True)
  if not self.navigation_started or (not search.count() and self.page.get_by_text('ID：'+ACCOUNT,exact=True).count()==1):
   self.page.goto(url,wait_until='domcontentloaded');self.navigation_started=True
  # Logged-in workbench can redirect here until this advertiser is opened.
  if urlsplit(self.page.url).hostname=='business.oceanengine.com':
   account_search=self.page.get_by_placeholder('请输入账户名称、ID、标签、备注',exact=True)
   account_search.wait_for();account_search.fill(ACCOUNT);account_search.press('Enter')
   row=self.page.get_by_role('row').filter(has=self.page.get_by_text('ID：'+ACCOUNT,exact=True))
   row.wait_for()
   if row.count()!=1:raise NeedsLogin('LJ 账户入口不唯一')
   with self.context.expect_page() as opened:
    row.get_by_text('CANOTWAIT运动旗舰店-LJ',exact=True).click()
   self.page=opened.value;self.page.wait_for_load_state('domcontentloaded')
   if urlsplit(self.page.url).hostname!='qianchuan.jinritemai.com':raise NeedsLogin('账户入口未进入千川')
   self.page.goto(url,wait_until='domcontentloaded');self.page.set_default_timeout(12000)
   search=self.page.get_by_placeholder('请输入视频名称/ID搜索',exact=True)
  try:search.wait_for(timeout=12000)
  except Exception:raise NeedsLogin('请在专用 Chrome 窗口登录 LJ 千川账号；登录或验证完成前不执行写入') from None
  self.account_check()
 def account_check(self):
  u=urlsplit(self.page.url)
  if u.hostname!='qianchuan.jinritemai.com' or parse_qs(u.query).get('aavid')!=[ACCOUNT]:raise NeedsLogin('专用浏览器账号不匹配，请切换 LJ 账号')
  identity=self.page.get_by_text('ID：'+ACCOUNT,exact=True)
  if identity.count()==1 and identity.is_visible():self.account_identity=ACCOUNT;return
  avatar=self.page.locator('.account-info-container')
  try:avatar.wait_for(timeout=12000)
  except Exception:raise NeedsLogin('账号可见身份未确认') from None
  if avatar.count()!=1:raise NeedsLogin('账号入口不唯一')
  avatar.hover()
  try:self.page.get_by_text('千川ID '+ACCOUNT,exact=True).wait_for(timeout=8000)
  except Exception:raise NeedsLogin('账号浮层身份未确认，请切换 LJ 账号') from None
  self.account_identity=ACCOUNT
 def check_box(self,box):
  from playwright.sync_api import expect
  visual=box.locator('xpath=..').locator('.ovui-checkbox__inner')
  if visual.count()==1:visual.click()
  else:box.check()
  expect(box).to_be_checked()
 def prepare(self,target,known_tags):
  self.login_check();self.page.reload(wait_until='domcontentloaded');self.page.get_by_placeholder('请输入视频名称/ID搜索',exact=True).wait_for();self.account_check();self.target=target;self.before=known_tags
  search=self.page.get_by_placeholder('请输入视频名称/ID搜索',exact=True);search.fill(target['material_id'])
  search_icon=search.locator('xpath=../..').locator('iconpark-icon[name="oc-icon-search"]')
  if search_icon.count()==1:search_icon.click()
  else:search.press('Enter')
  row=self.page.get_by_role('row').filter(has=self.page.get_by_text('ID：'+target['material_id'],exact=True))
  row.wait_for();self.page.get_by_text('共 1 条记录',exact=True).wait_for()
  if row.count()!=1 or not target.get('filename') or row.get_by_text(target['filename'],exact=True).count()!=1:raise RuntimeError('Material row identity ambiguous')
  box=row.get_by_role('checkbox')
  if box.count()!=1 or box.is_checked():raise RuntimeError('Unexpected row selection')
  self.check_box(box);self.page.get_by_text('已选1个',exact=True).wait_for();self.page.get_by_role('button',name='添加标签',exact=True).click()
  label_search=self.page.get_by_placeholder('请输入标签名称搜索',exact=True);label_search.wait_for()
  # Find the smallest visible ancestor containing the observed dialog title,
  # exact material identity, label search and final confirm. No site internals.
  self.dialog=None
  for ancestor in reversed(label_search.locator('xpath=ancestor::*').all()):
   if ancestor.get_by_text('批量添加标签',exact=True).count()==1 and ancestor.get_by_role('button',name='确认',exact=True).count()==1:
    self.dialog=ancestor;break
  if self.dialog is None:raise RuntimeError('Tag dialog structure changed')
  text=self.dialog.inner_text()
  if '素材ID: '+target['material_id'] not in text or target['filename'] not in text:raise RuntimeError('Dialog identity mismatch')
  match=re.search(r'已选\((\d+)/10\)',text)
  if not match:raise RuntimeError('Selected label count unknown')
  count=int(match[1]);self.count=count
  if known_tags is None:
   if count!=0:raise RuntimeError('Existing labels unknown; manual reconciliation needed')
   self.before=[]
  elif len(known_tags)!=count or not all(t in text for t in known_tags):raise RuntimeError('Previous labels do not match official readback')
  if count>=10:raise RuntimeError('Label capacity reached')
  label_search.fill('切片')
  label=self.dialog.get_by_text('切片',exact=True);label.first.wait_for()
  choices=[]
  for item in label.all():
   if not item.is_visible():continue
   for parent in reversed(item.locator('xpath=ancestor::*').all()):
    checks=parent.get_by_role('checkbox')
    if checks.count()==1 and parent.inner_text().strip()=='切片':choices.append(checks);break
  if len(choices)!=1:raise RuntimeError('切片标签不存在或选项不唯一；未提交，不猜测创建入口')
  self.check_box(choices[0])
  self.dialog.get_by_text(re.compile(r'^已选\('+str(count+1)+r'/10\)')).wait_for()
  return {**target,'tags':self.before,'evidence':{'url':self.page.url,'checked_at':time.time(),'material_id':target['material_id'],'selected_count_before':count}}
 def submit(self,target):
  u=urlsplit(self.page.url)
  if self.account_identity!=ACCOUNT or u.hostname!='qianchuan.jinritemai.com' or parse_qs(u.query).get('aavid')!=[ACCOUNT] or self.page.get_by_text('ID：'+ACCOUNT,exact=True).count()!=1:raise RuntimeError('Prepared account identity changed')
  text=self.dialog.inner_text()
  if target!=self.target or '素材ID: '+target['material_id'] not in text or not all(t in text for t in self.before) or '已选('+str(self.count+1)+'/10)' not in text:raise RuntimeError('Prepared tag target changed')
  self.dialog.get_by_role('button',name='确认',exact=True).click()
