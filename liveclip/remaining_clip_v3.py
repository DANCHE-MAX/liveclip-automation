"""Isolated 10-30s resegmentation: Speech-only ASR, immutable IDs, per-candidate gates."""
import math
from .asr_validation import normalize
from .doubao_product import obj,text
VERSION='remaining_speech_10_30_v3'
def overlap(a,b,ranges):return any(a<y and b>x for x,y in ranges)
def bounds(segments,first,last,duration,excluded,padding=.25):
 if type(first)!=int or type(last)!=int or not 0<=first<=last<len(segments):raise ValueError('Invalid segment IDs')
 a,b=segments[first]['start'],segments[last]['end']
 if not 10<=b-a<=30:raise ValueError('Speech core must be 10-30 seconds')
 previous=segments[first-1]['end'] if first else 0
 following=segments[last+1]['start'] if last+1<len(segments) else duration
 a=max(0,a-min(.15,max(0,(a-previous)/2)))
 b=min(duration,b+min(padding,max(0,(following-b)/2)))
 if b-a>30:raise ValueError('Padded interval exceeds 30 seconds; reselect whole sentences')
 if overlap(a,b,excluded):raise ValueError('Overlaps delivered interval')
 return a,b
def assess(d,words,frame_count):
 flags=['opening_complete','ending_complete','same_product','no_promotion']
 if type(d.get('accept'))!=bool or any(type(d.get(k))!=bool for k in flags):raise ValueError('Missing boolean judgement')
 for k in ['information_score','completeness_score']:
  v=d.get(k)
  if type(v) not in (int,float) or not math.isfinite(v) or not (v==0 and not d['accept'] or 1<=v<=5):raise ValueError('Invalid quality score scale')
 rows=d.get('frames')
 if not isinstance(rows,list) or [x.get('id') for x in rows]!=list(range(frame_count)) or not frame_count:raise ValueError('Incomplete frame evidence')
 for x in rows:
  if any(type(x.get(k))!=bool for k in ['product_visible','empty','matches_product']) or not x.get('reason'):raise ValueError('Invalid frame evidence')
 facts=[];spans=[]
 for f in d.get('facts',[]):
  a,b=f['first_word'],f['last_word']
  if type(a)!=int or type(b)!=int or not 0<=a<=b<len(words):raise ValueError('Invalid fact word IDs')
  if any(a<=y and b>=x for x,y in spans):continue
  quote=''.join(w['text'] for w in words[a:b+1])
  if len(normalize(quote))<3:continue
  if normalize(quote) in [normalize(x['quote']) for x in facts]:continue
  spans.append((a,b));facts.append({**f,'quote':quote})
 visible=sum(x['product_visible'] and x['matches_product'] for x in rows)/frame_count
 empty=sum(x['empty'] for x in rows)/frame_count
 passed=all(d[k] for k in flags) and d['information_score']>=4 and d['completeness_score']>=4 and len(facts)>=2 and visible>=.8 and empty<=.15
 if d['accept'] and not all(d[k] for k in flags):raise ValueError('Contradictory accept and completeness/content flags')
 reasons=[]
 if not all(d[k] for k in flags):reasons.extend(k for k in flags if not d[k])
 if min(d['information_score'],d['completeness_score'])<4:reasons.append('quality_score_below_4')
 if len(facts)<2:reasons.append('fewer_than_two_distinct_facts')
 if visible<.8:reasons.append('product_visible_time_below_80_percent')
 if empty>.15:reasons.append('empty_time_above_15_percent')
 if not d['accept']:reasons.append('model_rejected: '+d['reason'])
 return {'status':'accepted' if passed and d['accept'] else 'rejected','facts':facts,'visible_ratio':visible,'empty_ratio':empty,'reasons':reasons,'audit':d}
SELECT_SCHEMA=obj({'clips':{'type':'array','items':obj({'first_segment':{'type':'integer'},'last_segment':{'type':'integer'},'product':text(),'reason':text()})}})
AUDIT_SCHEMA=obj({'accept':{'type':'boolean'},'opening_complete':{'type':'boolean'},'ending_complete':{'type':'boolean'},'same_product':{'type':'boolean'},'no_promotion':{'type':'boolean'},'information_score':{'type':'number'},'completeness_score':{'type':'number'},'facts':{'type':'array','items':obj({'first_word':{'type':'integer'},'last_word':{'type':'integer'},'type':text()})},'frames':{'type':'array','items':obj({'id':{'type':'integer'},'product_visible':{'type':'boolean'},'empty':{'type':'boolean'},'matches_product':{'type':'boolean'},'reason':text()})},'reason':text()})
SELECT_PROMPT="""按同一商品的完整连续讲解重新选段。每段核心语音必须10至29.6秒，优先15至25秒；少于10秒不选，禁止一个卖点拆一条。
合并相邻相关卖点，至少两个不同具体商品事实，首尾完整可独立理解。不得拼接不连续位置，不得用闲聊、空镜、促销、重复句凑时长。
ASR句号不保证语义结束，要通读上下文；如句尾“羽绒服里面”后面有谓语，必须连同后句。选首尾句ID，不输出时间或转写。
排除已交付区间，任何重叠都禁止；只选择与剩余目标区间相交的内容，可拓展邻句但不能跨入已交付区间。各候选也不能互相重叠。最多8段；无合格段返回空数组。"""
AUDIT_PROMPT="""你只负责对豆包语音模型的转写及实际候选声画审核，不进行语音转写、不纠错、不返回改写台词。
判断同一商品、首尾完整、无催单价格促销，至少两个不同具体商品事实。不能把同一卖点重复描述算两个事实。允许完整的商品局部展示，不要求整件服装每帧全身出现。
facts只输出提供的豆包语音word编号（包含首尾），不得编造词或引文。质量分information_score/completeness_score为1至5分，4分良好5分优秀；两项>=4才能通过，不能为了出片抬分；拒绝且无内容可填0。
每张图片按0开始的顺序返回且仅返回一行frames。product_visible表示该秒能清晰看到所讲商品或相关细节，不是商品占屏幕面积比例；empty表示主播与商品均离场或没有相关展示；matches_product表示与所讲商品一致。程序据帧数计算可见时间和空镜时间，禁止自行估计比例。
accept必须和完整性/内容标记一致；事实不足或语义不完整不得通过。reason说明具体文本word ID或帧ID证据，避免泛泛说半句。"""

def repair_windows(segments,first,last,duration,excluded):
 rows=[]
 for a in range(max(0,first-6),first+1):
  for b in range(last,min(len(segments),last+7)):
   try:start,end=bounds(segments,a,b,duration,excluded)
   except ValueError:continue
   rows.append({'first_segment':a,'last_segment':b,'start':start,'end':end,'text':''.join(s['text'] for s in segments[a:b+1])})
 return rows
