"""At most two evidence-preserving, neighbouring-window boundary corrections."""
import json
from pathlib import Path
from .sentence_pause import content_flags,boundary_flags,similarity,seed_text,obj,text,enum
from .clipping_sop import digest
from .doubao_audio import atomic_json
REVISION='bounded_boundary_repair_v1'

def eligible(raw,critic):
 a=raw.get('audit',{})
 return (raw.get('status')=='text_rejected' and raw.get('quality_gate',{}).get('status')=='rejected'
  and a.get('decision')=='reject' and (a.get('opening')=='incomplete' or a.get('ending')=='incomplete')
  and a.get('topic')=='single_product' and a.get('content')=='product_only' and a.get('comparison')=='equivalent'
  and critic.get('decision')=='reject' and bool(critic.get('issues')) and all(x.get('kind')=='incomplete' for x in critic['issues'])
  and not content_flags(raw['reference']) and not content_flags(raw['actual']) and similarity(raw['reference'],raw['actual'])>=.9)

def options(original,legal,others,tried):
 result=[]
 for w in legal:
  if w['id']==original['id'] or w['id'] in tried:continue
  if abs(w['first_sentence']-original['first_sentence'])>2 or abs(w['last_sentence']-original['last_sentence'])>2:continue
  if not 10<=w['duration']<=30 or content_flags(w['reference']) or boundary_flags(w['reference']):continue
  if min(w['end'],original['end'])-max(w['start'],original['start']) < .5*(original['end']-original['start']):continue
  if any(w['start']<x['end'] and w['end']>x['start'] for x in others):continue
  result.append(w)
 return result

def reserved_repairs(work,origin):
 return [{'path':str(p),'sha256':digest(p),'window':read(p)} for p in sorted([*Path(work).glob('candidate_*/boundary_repair/attempt_*/plan.json'),*Path(work).glob('candidate_*/edge_trim/attempt_*/plan.json')]) if p.parents[2]!=Path(origin)]

def reservation_windows(snapshot,work,origin):
 current={x['path']:x for x in reserved_repairs(work,origin)}
 for item in snapshot:
  if item['path'] not in current or current[item['path']]!=item:raise ValueError('Reserved repair plan changed')
 return [x['window'] for x in snapshot]

def ensure_no_repair_overlap(w,work,origin):
 if any(w['start']<x['window']['end'] and w['end']>x['window']['start'] for x in reserved_repairs(work,origin)):raise ValueError('Overlap with another frozen repair')

def read(p):return json.loads(Path(p).read_text())
def context_for(raw,work):
 rows=read(work/'sentence_timeline.json')['sentences'];return rows[max(0,raw['first_sentence']-2):raw['last_sentence']+3]

def attempt(raw,origin,work,source,check):
 from .sentence_pause_pipeline import freeze,process_candidate
 from .sentence_production import verify_call,verify_raw_result
 origin=Path(origin);work=Path(work);original=read(origin/'plan.json');current=raw;folder=origin;tried=[]
 for number in (1,2):
  critic=verify_call(folder/'text_review','independent_text_review_v2')
  if not eligible(current,critic):return current,folder,False
  d=origin/'boundary_repair'/f'attempt_{number:02d}';d.mkdir(parents=True,exist_ok=True)
  others=[w for w in read(work/'selected.json') if w['id']!=original['id']]
  reservations=read(d/'repair_identity.json')['reserved_repairs'] if (d/'repair_identity.json').exists() else reserved_repairs(work,origin)
  choices=options(original,read(work/'legal_windows.json'),others+reservation_windows(reservations,work,origin),tried)
  frozen={'revision':REVISION,'attempt':number,'original_result_sha256':digest(origin/'result.json'),'previous_result_sha256':digest(folder/'result.json'),'legal_windows_sha256':digest(work/'legal_windows.json'),'selected_sha256':digest(work/'selected.json'),'allowed_ids':[w['id'] for w in choices],'reserved_repairs':reservations}
  freeze(d/'repair_identity.json',frozen)
  if not choices:
   freeze(d/'no_options.json',{'reason':'No legal nonoverlapping neighbour within original duration/content rules'});return current,folder,False
  prompt='''仅修复这条同一商品讲解的首尾不完整问题。只在程序提供的合法相邻选区中选择一个window_id，不能创造时间、改台词、换商品或放宽标准。参考原文和上下文，保留完整语义，排除闲聊、促销、重复凑数。若所有选项仍不完整或不合格，选none。不要因为已有失败而勉强选择。\n'''+json.dumps({'previous_reference':current['reference'],'previous_actual':current['actual'],'audit':current['audit'],'critic':critic,'context':context_for(current,work),'options':choices},ensure_ascii=False)
  decision=seed_text(d,'repair_choice',prompt,obj({'window_id':enum(['none']+[w['id'] for w in choices]),'reason':text()}),check)
  if decision['window_id']=='none':return current,folder,False
  lookup={w['id']:w for w in choices}
  if decision['window_id'] not in lookup:raise ValueError('Repair chose illegal window')
  w={**original,**lookup[decision['window_id']],'reason':decision['reason']};ensure_no_repair_overlap(w,work,origin);freeze(d/'plan.json',w);tried.append(w['id'])
  saved=d/'result.json';existed=saved.exists()
  if existed:repaired=read(saved);verify_raw_result(repaired,d)
  else:
   repaired=process_candidate(Path(source),raw['source_sha256'],w,read(work/'sentence_timeline.json'),d,raw['id'],check,10,30,True)
   atomic_json(saved,repaired)
  current,folder=repaired,d
  # One new rendered revision per Temporal activity; accepted revision can enter visual review.
  if not existed and current['status']=='text_rejected' and number<2:return current,folder,True
 return current,folder,False

def verify_repair(result):
 from .sentence_production import verify_call,verify_raw_result
 origin=Path(result['boundary_repair_origin']);work=origin.parent;original=read(origin/'plan.json');previous=origin;tried=[];last=None
 if type(result['repair_attempt']) is not int or result['repair_attempt'] not in (1,2):raise ValueError('Invalid repair count')
 for n in range(1,result['repair_attempt']+1):
  d=origin/'boundary_repair'/f'attempt_{n:02d}';old=read(previous/'result.json');verify_raw_result(old,previous)
  if old['source_sha256']!=result['source_sha256']:raise ValueError('Repair source identity differs')
  if not eligible(old,verify_call(previous/'text_review','independent_text_review_v2')):raise ValueError('Unjustified boundary repair')
  others=[w for w in read(work/'selected.json') if w['id']!=original['id']]
  reservations=read(d/'repair_identity.json')['reserved_repairs'];choices=options(original,read(work/'legal_windows.json'),others+reservation_windows(reservations,work,origin),tried)
  expected={'revision':REVISION,'attempt':n,'original_result_sha256':digest(origin/'result.json'),'previous_result_sha256':digest(previous/'result.json'),'legal_windows_sha256':digest(work/'legal_windows.json'),'selected_sha256':digest(work/'selected.json'),'allowed_ids':[w['id'] for w in choices],'reserved_repairs':reservations}
  if read(d/'repair_identity.json')!=expected:raise ValueError('Repair provenance changed')
  dec=verify_call(d,'repair_choice');lookup={x['id']:x for x in choices}
  if dec['window_id'] not in lookup:raise ValueError('Invalid repair window')
  plan={**original,**lookup[dec['window_id']],'reason':dec['reason']}
  ensure_no_repair_overlap(plan,work,origin)
  if read(d/'plan.json')!=plan:raise ValueError('Repair plan changed')
  tried.append(plan['id']);last=d;previous=d
 if Path(result['evidence'])!=last:raise ValueError('Repair result points at different attempt')
 return True
