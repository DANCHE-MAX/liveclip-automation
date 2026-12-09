"""Feishu registration is the sole authority for material report membership."""
import hashlib,json,re
from datetime import date
from pathlib import Path
from .api import collect_uploads
from .core import ACCOUNTS

SOURCE='feishu_registry_v1'
HEADERS=('姓名','素材名','上传日期','账号')
ALIASES={**{v:k for k,v in ACCOUNTS.items()},**{k:k for k in ACCOUNTS},'直播账号':'1799551556946955','直播':'1799551556946955','lj-推商品':'1822285412789258'}

def signature(root):
 path=Path(root)/'registry_source.json'
 if not path.is_file():raise ValueError('尚未配置飞书登记表链接与工作表ID')
 config=json.loads(path.read_text())
 if not config.get('url') or not config.get('sheet_id'):raise ValueError('飞书登记表缺少链接或工作表ID')
 return hashlib.sha256(json.dumps(config,sort_keys=True).encode()).hexdigest()

def parse_table(columns,values,*,allow_blank_owner=False):
 names=[c.get('name') if isinstance(c,dict) else c for c in columns]
 if any(names.count(k)!=1 for k in HEADERS):raise ValueError('飞书登记表必须包含姓名、素材名、上传日期、账号四列，且列名唯一')
 indices=[names.index(k) for k in HEADERS];entries=[];issues=[]
 for n,row in enumerate(values,2):
  if not any(x is not None and str(x).strip() for x in row):continue
  try:
   owner,name,day,account=[str(row[i] or '').strip() for i in indices]
   if (not owner and not allow_blank_owner) or not name or account not in ALIASES:raise ValueError()
   if not re.fullmatch(r'\d{4}[-/]\d{1,2}[-/]\d{1,2}',day):raise ValueError()
   y,m,d=map(int,re.split('[-/]',day));day=date(y,m,d).isoformat()
   entries.append(dict(owner=owner,name=name,upload_date=day,account_id=ALIASES[account],row=n))
  except (ValueError,IndexError,TypeError):issues.append(dict(row=n,status='登记无效',reason='检查姓名、素材名、含年份的上传日期及账号'))
 return entries,issues

def read_registry(root):
 from .worker import cli
 sig=signature(root);config=json.loads((Path(root)/'registry_source.json').read_text())
 data=cli(['sheets','+table-get','--as','user','--url',config['url'],'--sheet-id',config['sheet_id'],'--json'],Path(root))
 if data.get('has_more') or data.get('truncated'):raise ValueError('飞书登记表读取不完整')
 sheets=data.get('sheets',[])
 if len(sheets)!=1:raise ValueError('飞书登记表未返回唯一工作表')
 sheet=sheets[0]
 if sheet.get('has_more') or sheet.get('truncated'):raise ValueError('飞书登记表读取不完整')
 values=sheet.get('data',sheet.get('rows'))
 if not isinstance(values,list):raise ValueError('飞书登记表数据结构未通过校验')
 entries,issues=parse_table(sheet['columns'],values)
 return dict(entries=entries,issues=issues,source_mode=SOURCE,source_signature=sig)

def match_candidates(entries,uploads):
 """Resolve names against verified metadata; never select a first ambiguous hit."""
 matched={};issues=[]
 for e in entries:
  scoped=[u for u in uploads if u['account_id']==e['account_id'] and u['created'][:10]==e['upload_date']]
  hits=[u for u in scoped if u['name']==e['name']]
  if not hits and not Path(e['name']).suffix:
   hits=[u for u in scoped if Path(u['name']).suffix.lower() in ('.mp4','.mov','.m4v','.avi') and Path(u['name']).stem==e['name']]
  if len(hits)!=1:
   issues.append(dict(e,status='未匹配' if not hits else '重名待确认',candidate_ids=[u['material_id'] for u in hits]));continue
  u=hits[0];key=(e['account_id'],u['material_id'])
  if key in matched:issues.append(dict(e,status='重复登记'));continue
  matched[key]=dict(u,owner=e['owner'],upload_date=e['upload_date'],registry_row=e['row'])
 return list(matched.values()),issues

def match_registry(api,entries):
 uploads=[]
 for account,day in dict.fromkeys((e['account_id'],e['upload_date']) for e in entries):
  uploads+=collect_uploads(api,account,day,day)
 return match_candidates(entries,uploads)

def report_allowed(store,path):
 """Only expose artifacts attributed to the current registered-list report."""
 try:
  data=store.read();run=data.get('last_run') or data.get('archive') or {}
  if run.get('source_mode')!=SOURCE or run.get('source_signature')!=signature(store.root):return False
  path=Path(path).resolve()
  if (store.root/'reports').resolve() not in path.parents:return False
  return path.is_file() and path in [(store.root/f).resolve() for f in run.get('files',[])]
 except (ValueError,OSError,TypeError):return False
