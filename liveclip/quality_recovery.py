"""Bounded repairs of invalid model outputs; media and quality gates stay frozen."""
import json
from pathlib import Path
from .clipping_sop import digest
from .doubao_audio import atomic_json

def enabled(root=None):
 p=(Path(root) if root else Path(__file__).resolve().parents[1])/'config/quality_recovery.json'
 return p.exists() and json.loads(p.read_text()).get('enabled') is True

def read(p):return json.loads(Path(p).read_text())
def freeze(p,value):
 p=Path(p)
 if p.exists():
  if read(p)!=value:raise ValueError('Quality recovery evidence changed: '+str(p))
 else:atomic_json(p,value)

def disjoint_choices(options,choices):
 from .sentence_pause import validate_choices
 if not isinstance(choices,list) or len(choices)>8:raise ValueError('Invalid selection list')
 kept=[];windows=[];dropped=[]
 for i,c in enumerate(choices):
  w=validate_choices(options,[c])[0]
  conflicts=[x['id'] for x in windows if w['start']<x['end'] and w['end']>x['start']]
  if conflicts:dropped.append({'index':i,'window_id':c['window_id'],'overlaps':conflicts})
  else:kept.append(c);windows.append(w)
 return kept,dropped

def recover_selection(out,options,decision,maximum):
 from .sentence_production import verify_call
 from .sentence_pause import validate_choices
 out=Path(out)
 if len(decision['choices'])>maximum:raise ValueError('Too many choices')
 if verify_call(out/'selection','choose_1')!=decision:raise ValueError('Selection receipt changed')
 kept,dropped=disjoint_choices(options,decision['choices'])
 if not dropped:raise ValueError('No overlap to recover')
 result=validate_choices(options,kept)
 freeze(out/'selection/overlap_recovery.json',{'version':'ordered_disjoint_subset_v1','original_sha256':digest(out/'selection/choose_1.json'),'legal_sha256':digest(out/'legal_windows.json'),'kept':kept,'dropped':dropped,'selected':result})
 return result

def verify_original(raw,d):
 from .sentence_production import verify_raw_result
 if read(Path(d)/'result.json')!=raw:raise ValueError('Original candidate changed')
 verify_raw_result(raw,d)

def timeline_path(d):
 d=Path(d)
 for parent in (d,*d.parents):
  p=parent/'sentence_timeline.json'
  if p.is_file():return p
 raise ValueError('Missing source-bound timeline for review recovery')

def identity(raw,d):
 return {'version':'text_conflict_recovery_v1','original_result_sha256':digest(d/'result.json'),'timeline_sha256':digest(timeline_path(d)),'video_sha256':raw['sha256']}

def verify_attempt(value,raw,d,folder,number):
 from .sentence_production import verify_call,quality_decision
 from .sentence_pause import fact_units
 if read(folder/'identity.json')!={**identity(raw,d),'attempt':number}:raise ValueError('Review repair identity changed')
 audit=verify_call(folder,'audit_enums');critic=verify_call(folder,'independent_text_review_v2')
 units=fact_units(raw['actual']);gate=quality_decision(raw['reference'],raw['actual'],audit,units,critic)
 expected={**raw,'audit':audit,'fact_units':units,'facts':len(audit['fact_ids']),'quality_gate':gate,'status':{'accepted':'visual_review_required','rejected':'text_rejected','needs_reconciliation':'needs_reconciliation'}[gate['status']], 'review_recovery':{'attempt':number,'folder':str(folder),'original_result_sha256':digest(d/'result.json')}}
 if value!=expected:raise ValueError('Review recovery verdict or media changed')
 return value

def recover_review(raw,d,check):
 if raw['status']!='needs_reconciliation':return raw
 from .sentence_pause import review_text_enums
 from .sentence_production import review_quality
 d=Path(d);verify_original(raw,d);context=read(timeline_path(d))['sentences'];previous=raw
 for number in (1,2):
  folder=d/'text_recovery'/f'attempt_{number:02d}';folder.mkdir(parents=True,exist_ok=True)
  freeze(folder/'identity.json',{**identity(raw,d),'attempt':number})
  p=folder/'result.json'
  if p.exists():value=verify_attempt(read(p),raw,d,folder,number)
  else:
   check();local=context[max(0,raw.get('first_sentence',0)-1):raw.get('last_sentence',0)+2]
   correction={'attempt':number,'previous_audit':previous['audit'],'previous_gate':previous['quality_gate']}
   freeze(folder/'correction.json',correction)
   audit,units,_=review_text_enums(raw['reference'],{'text':raw['actual']},local,folder,check,correction=correction)
   gate=review_quality(raw['reference'],raw['actual'],audit,units,local,folder,check,correction=correction)
   value={**raw,'audit':audit,'fact_units':units,'facts':len(audit.get('fact_ids',[])),'quality_gate':gate,'status':{'accepted':'visual_review_required','rejected':'text_rejected','needs_reconciliation':'needs_reconciliation'}[gate['status']], 'review_recovery':{'attempt':number,'folder':str(folder),'original_result_sha256':digest(d/'result.json')}}
   freeze(p,value);verify_attempt(value,raw,d,folder,number)
  if value['status']!='needs_reconciliation':return value
  previous=value
 from .policy_recheck import recheck
 return recheck(raw,d,check)

def effective_result(raw,d,value):
 """Read-only final verification: never calls a model or silently chooses a newer result."""
 if value.get('policy_review'):
  from .policy_recheck import effective
  return effective(raw,d,value)
 if not value.get('review_recovery'):return raw
 d=Path(d);verify_original(raw,d);meta=value['review_recovery'];number=meta['attempt']
 if type(number) is not int or number not in (1,2):raise ValueError('Invalid review recovery budget')
 current=raw
 for n in range(1,number+1):
  if current['status']!='needs_reconciliation':raise ValueError('Retry after resolved review forbidden')
  folder=d/'text_recovery'/f'attempt_{n:02d}'
  current=verify_attempt(read(folder/'result.json'),raw,d,folder,n)
 if meta!=current['review_recovery']:raise ValueError('Review recovery pointer changed')
 return current
