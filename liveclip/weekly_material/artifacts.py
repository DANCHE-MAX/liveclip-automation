"""Deterministic report files: no generative edits to real numbers."""
from pathlib import Path
import json
from .core import ACCOUNTS

def build(folder,weekly,historical,start,end):
 from .export_data import export,validate,data_sheet
 from openpyxl import load_workbook
 folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
 def result(rows):return {'period':start+'—'+end,'source':'飞书登记名单；按账号、素材名、上传日期匹配后查询千川指标','all_materials':rows}
 source=result(weekly);source['history_materials']=historical
 path=folder/'result.json';path.write_text(json.dumps(source,ensure_ascii=False,indent=2))
 xlsx=folder/'千川素材周报.xlsx';export(path,xlsx)
 wb=load_workbook(xlsx);_,top=validate(result(historical))
 sh=data_sheet(wb,'综合前十',top,'HistoricalTop10');wb._sheets.remove(sh);wb._sheets.insert(1,sh)
 details=data_sheet(wb,'综合候选明细',validate(result(historical))[0],'HistoricalCandidates')
 details.cell(1,14,'候选入池来源')
 details.column_dimensions['N'].width=36
 for i,row in enumerate(historical,2):details.cell(i,14,('暂列周榜：' if row.get('provisional_entry') or row.get('entry_status') else '周榜：')+row.get('entry_week',start))
 notes=wb['查询说明'];notes.cell(16,1,'综合前十');notes.cell(16,2,'历周入选周榜的候选素材，按创建起至本次周日累计成交金额排名；暂列周榜来源的候选保留来源状态。')
 notes.append(['累计数据截止',end+' 23:59:59（北京时间）'])
 notes.append(['综合候选数量',len(historical)])
 notes.append(['综合未返回报表行',sum(r.get('gmv') is None for r in historical)])
 wb.save(xlsx)
 _,week_top=validate(source)
 a=render_png(folder/'上周前十.png',week_top,'上周前十',start,end,any(r.get('gmv') is None for r in weekly))
 earliest=min(r['created'][:10] for r in historical)
 provisional=any(r.get('provisional_entry') or r.get('entry_status') for r in historical)
 b=render_png(folder/'综合前十.png',top,'综合前十',earliest,end,any(r.get('gmv') is None for r in historical),provisional)
 check=load_workbook(xlsx,data_only=True)
 assert check['全部素材'].max_row==len(weekly)+1 and check['综合候选明细'].max_row==len(historical)+1
 assert check['综合前十'].max_row==len(top)+1
 return [a,b,xlsx]

def render_png(path,rows,title,start,end,incomplete,provisional=False):
 from PIL import Image,ImageDraw,ImageFont,ImageFilter
 fonts=[Path('/System/Library/Fonts/Supplemental/Arial Unicode.ttf'),Path('/System/Library/Fonts/PingFang.ttc'),Path('/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc')]
 font=next((str(p) for p in fonts if p.exists()),None)
 if not font:raise RuntimeError('未找到中文字体，无法生成PNG')
 def f(n):return ImageFont.truetype(font,n)
 cols=[('排名',85),('账号',200),('素材名',660),('创建时间',230),('整体展现\n次数',200),('整体点击\n次数',180),('整体\n点击率',170),('整体\n转化率',170),('整体消耗\n（元）',220),('整体支付\nROI',200),('整体成交金额\n（元） ↓',355)]
 temp=Image.new('RGB',(3000,30));measure=ImageDraw.Draw(temp)
 def wrap(text,width):
  result=[];line=''
  for c in text:
   if measure.textlength(line+c,font=f(26))>width:result.append(line);line=c
   else:line+=c
  result.append(line);return '\n'.join(result)
 names=[wrap(r['name'],630) for r in rows];heights=[max(112,34*(n.count('\n')+1)+28) for n in names]
 W=3000;H=340+sum(heights)+10*len(rows)
 im=Image.new('RGBA',(W,H),'#E7F0F5');glow=Image.new('RGBA',(W,H));d=ImageDraw.Draw(glow)
 d.ellipse((-100,-100,1400,900),fill=(223,224,250,210));d.ellipse((1700,H-900,3300,H+200),fill=(171,224,229,180));im=Image.alpha_composite(im,glow.filter(ImageFilter.GaussianBlur(120)))
 glass=Image.new('RGBA',im.size);gd=ImageDraw.Draw(glass);gd.rounded_rectangle((25,25,W-25,H-25),55,fill=(255,255,255,160),outline=(255,255,255,240),width=3);im=Image.alpha_composite(im,glass);d=ImageDraw.Draw(im)
 def label(s):return str(int(s[5:7]))+'月'+str(int(s[8:10]))+'号'
 d.text((65,65),title+'  '+label(start)+'—'+label(end),font=f(59),fill='#26323A')
 if incomplete or provisional:d.text((2130,90),'暂列榜 · '+('部分素材未返回报表行' if incomplete else '候选来源含暂列周榜'),font=f(29),fill='#9A5C15')
 y=185;d.rounded_rectangle((65,y,W-65,y+100),24,fill='#E6E9EE',outline='#C4CBD3',width=2);x=65
 for text,width in cols:d.multiline_text((x+15,y+15),text,font=f(28),fill='#25313A',spacing=8);x+=width
 yy=y+110
 for i,(row,name,height) in enumerate(zip(rows,names,heights),1):
  d.rounded_rectangle((65,yy,W-65,yy+height),23,fill='#F8FBFD' if i%2 else '#E6F0F7',outline='white',width=2)
  def n(k,dec=0):return '未返回' if row.get(k) is None else f'{float(row[k]):,.{dec}f}'
  def pc(k):return '未返回' if row.get(k) is None else f'{float(row[k]):.2f}%'
  vals=[str(i),row['account'],name,row['created'].replace(' ','\n'),n('impressions'),n('clicks'),pc('ctr'),pc('cvr'),n('cost',2),n('roi',2),n('gmv',2)]
  x=65
  for j,((_,width),text) in enumerate(zip(cols,vals)):
   size=26 if j in (1,2,3) else 29;lines=text.count('\n')+1
   d.multiline_text((x+15,yy+(height-(size+6)*lines)/2),text,font=f(size),fill='#087E72' if j==10 else '#26323A',spacing=6);x+=width
  yy+=height+10
 im.convert('RGB').save(path);return Path(path)
