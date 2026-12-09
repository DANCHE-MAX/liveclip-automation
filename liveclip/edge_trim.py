"""Bounded shrink-only repair of interaction openings, with provider-word provenance.

Selection is only a proposal. Every revised media file goes through the existing
blind Doubao Speech, text arbitration and separate visual review again.
"""
import json
from pathlib import Path
from .sentence_pause import seed_text,obj,text,normalize,similarity,content_flags
from .speech_word_plan import word_plan,natural_handles
from .clipping_sop import digest
from .doubao_audio import atomic_json
REVISION='interaction_edge_trim_v1'
SCHEMA=obj({'skip':{'type':'boolean'},'start_word':{'type':'integer'},'end_word':{'type':'integer'},'reason':text()})
def read(p):return json.loads(Path(p).read_text())
def eligible(raw):
 a=raw.get('audit',{})
 return (raw.get('status')=='text_rejected' and raw.get('quality_gate',{}).get('status')=='rejected'
  and (a.get('opening')=='incomplete' or a.get('ending')=='incomplete')
  and a.get('topic')=='single_product' and similarity(raw.get('reference',''),raw.get('actual',''))>=.9)

def make_plan(original,tl,choice,others):
 # IDs are half-open indexes in the frozen FIRST Doubao word timeline.
 exact=word_plan(tl,choice['start_word'],choice['end_word'])
 if exact['start']<original['start'] or exact['end']>original['end']:raise ValueError('Trim cannot expand or change source window')
 w=natural_handles(tl,exact,tl['duration']);w['start']=max(w['start'],original['start']);w['end']=min(w['end'],original['end']);w['duration']=w['end']-w['start']
 if not 10<=w['duration']<=30 or w['duration']<.5*(original['end']-original['start']):raise ValueError('Trim too short or loses majority of original window')
 if normalize(w['reference'])==normalize(original['reference']) or content_flags(w['reference']):raise ValueError('Trim unchanged or still explicit promotion')
 if any(w['start']<x['end'] and w['end']>x['start'] for x in others):raise ValueError('Trim overlaps another frozen candidate')
 sentences=[s for s in tl['sentences'] if s['start']<w['end'] and s['end']>w['start']]
 if not sentences:raise ValueError('Trim has no source sentence coverage')
 return {**original,**w,'id':original['id']+'-edge-'+str(choice['start_word'])+'-'+str(choice['end_word']),
  'first_sentence':sentences[0]['id'],'last_sentence':sentences[-1]['id'],'reason':choice['reason'],'repair_revision':REVISION}

def identity(origin,work,previous,n,reservations):
 return {'revision':REVISION,'attempt':n,'original_result_sha256':digest(origin/'result.json'),
  'previous_result_sha256':digest(previous/'result.json'),'timeline_sha256':digest(work/'sentence_timeline.json'),
  'selected_sha256':digest(work/'selected.json'),'reserved_repairs':reservations}

def candidates(original,tl):
 return [{'id':i,'text':w['text']} for i,w in enumerate(tl['words']) if w['start']>=original['start'] and w['end']<=original['end']]

def attempt(raw,origin,work,source,check):
 from .sentence_pause_pipeline import freeze,process_candidate
 from .sentence_production import verify_raw_result
 from .boundary_repair import reserved_repairs,reservation_windows,ensure_no_repair_overlap
 origin=Path(origin);work=Path(work);original=read(origin/'plan.json');tl=read(work/'sentence_timeline.json');previous=origin;current=raw;tried=[]
 for n in (1,2):
  if not eligible(current):return current,previous,False
  d=origin/'edge_trim'/f'attempt_{n:02d}';d.mkdir(parents=True,exist_ok=True)
  reservations=read(d/'identity.json')['reserved_repairs'] if (d/'identity.json').exists() else reserved_repairs(work,origin)
  freeze(d/'identity.json',identity(origin,work,previous,n,reservations))
  others=[x for x in read(work/'selected.json') if x['id']!=original['id']]+reservation_windows(reservations,work,origin)
  payload={'reference':current['reference'],'actual':current['actual'],'boundary_flags':{k:current['audit'].get(k) for k in ('opening','ending','topic')},
   'product':original['product'],'source_words':candidates(original,tl),'previous_choices':tried,'index_semantics':'start inclusive, end exclusive; original source word IDs'}
  if (d/'selection_data.json').exists():payload=read(d/'selection_data.json')
  else:freeze(d/'selection_data.json',payload)
  prompt='''这是修剪范围提议，不是对旧片做第三次审核。不要继承旧片的分数或拒绝理由；旧片转写代词差异将在新切片重新转写后再独立判断，不能据此拒绝提出可修剪范围。保温/抗菌/抗静电/发热等属性须按各自实际含义判断，不因为同一句出现就合成一个事实。不能新增、改写或保证原文事实真实，只保留原话供后续严格复核。这条原商品切片首尾包含互动/承接/未完句。只尝试裁掉首尾多余话术，保留同一商品的完整讲解、至少两个独立具体事实。只从给定FIRST豆包语音原文词ID选择一个连续保留范围；start_word包含，end_word不包含，不能估计秒数、改写原话、重排、换商品或在中间拼接。去掉“身高体重，互动出来”等观众互动、起讲前的垫话；语气词不自动等于无效内容。不得删数字、尺码、否定或商品核心含义。只有首尾可修剪才选择，整段促销/闲聊或余下讲解不完整就skip=true。至多两轮修剪，不为通过降标准；不要重复previous_choices。真实时长由程序核验10–30秒，模型不决定时间。返回reason解释删去的边缘内容及保留的具体卖点。\n'''+json.dumps(payload,ensure_ascii=False)
  if (d/'edge_choice_input.json').exists():prompt=read(d/'edge_choice_input.json')['prompt']
  if (d/'choice.json').exists() or (d/'proposal_rejected.json').exists():
   from .sentence_production import verify_call
   choice=verify_call(d,'edge_choice')
   if read(d/'choice.json')!=choice:raise ValueError('Frozen edge proposal differs from completed receipt')
  else:choice=seed_text(d,'edge_choice',prompt,SCHEMA,check)
  freeze(d/'choice.json',choice)
  if choice['skip']:
   if n==1:continue
   return current,previous,False
  try:w=make_plan(original,tl,choice,others)
  except ValueError as error:
   if str(error)!='Trim unchanged or still explicit promotion':raise
   # A rejected proposal cannot overturn the original text rejection or stall
   # unrelated candidates. Preserve the cached choice; do not ask/pay again.
   freeze(d/'proposal_rejected.json',{'revision':REVISION,'reason':str(error),'choice':choice,
    'original_result_sha256':digest(origin/'result.json'),'disposition':'retain_existing_rejection'})
   return current,previous,False
  if w['word_span'] in tried:
   freeze(d/'proposal_rejected.json',{'revision':REVISION,'reason':'Repeated edge trim selection','choice':choice,
    'original_result_sha256':digest(origin/'result.json'),'disposition':'retain_existing_rejection'})
   return current,previous,False
  ensure_no_repair_overlap(w,work,origin);freeze(d/'plan.json',w);tried.append(w['word_span'])
  existed=(d/'result.json').exists()
  if existed:repaired=read(d/'result.json');verify_raw_result(repaired,d)
  else:
   check();repaired=process_candidate(Path(source),raw['source_sha256'],w,tl,d,raw['id'],check,10,30,True);atomic_json(d/'result.json',repaired)
  if repaired['status']=='needs_reconciliation':
   from .quality_recovery import enabled as quality_enabled,recover_review
   if quality_enabled():repaired=recover_review(repaired,d,check)
  current,previous=repaired,d
  if not existed and eligible(current) and n<2:return current,previous,True
 return current,previous,False

def verify_repair(result):
 from .sentence_production import verify_raw_result,verify_call
 from .boundary_repair import reservation_windows,ensure_no_repair_overlap
 origin=Path(result['edge_trim_origin']);work=origin.parent;original=read(origin/'plan.json');tl=read(work/'sentence_timeline.json');previous=origin;tried=[]
 count=result['edge_trim_attempt']
 if type(count)!=int or count not in (1,2):raise ValueError('Invalid edge trim attempt')
 for n in range(1,count+1):
  old=read(previous/'result.json');verify_raw_result(old,previous)
  if old['source_sha256']!=result['source_sha256'] or not eligible(old):raise ValueError('Unjustified edge trim')
  d=origin/'edge_trim'/f'attempt_{n:02d}';frozen=read(d/'identity.json');reservations=frozen['reserved_repairs']
  if frozen!=identity(origin,work,previous,n,reservations):raise ValueError('Trim provenance changed')
  others=[x for x in read(work/'selected.json') if x['id']!=original['id']]+reservation_windows(reservations,work,origin)
  choice=verify_call(d,'edge_choice')
  if choice!=read(d/'choice.json'):raise ValueError('Trim decision changed')
  if choice['skip']:
   if n==count:raise ValueError('Final trim decision skipped')
   continue
  w=make_plan(original,tl,choice,others)
  if w['word_span'] in tried or read(d/'plan.json')!=w:raise ValueError('Trim plan changed/repeated')
  ensure_no_repair_overlap(w,work,origin);tried.append(w['word_span']);previous=d
 if Path(result['evidence'])!=previous:raise ValueError('Trim evidence points to another attempt')
 return True
