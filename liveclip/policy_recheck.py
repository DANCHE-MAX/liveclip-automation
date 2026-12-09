"""One bounded migration of unresolved legacy text reviews to clip-only inputs.

Never re-renders, re-transcribes or rewrites the previous result. New-contract
nodes do not qualify, so a stuck review cannot reset its budget repeatedly.
"""
from pathlib import Path
from .quality_recovery import read,freeze,verify_original,timeline_path
from .clipping_sop import digest
from .review_clip_contract import VERSION

def eligible(raw,d):
 return (raw.get('status')=='needs_reconciliation' and (Path(d)/'text_review/audit_enums_input.json').is_file() and not (Path(d)/'text_review/audit_enums_clip_contract.json').exists())

def identity(raw,d,n):
 return {'version':VERSION,'attempt':n,'original_result_sha256':digest(d/'result.json'),'timeline_sha256':digest(timeline_path(d)),'video_sha256':raw['sha256']}

def reconstruct(raw,d,n,audit,units,gate):
 return {**raw,'audit':audit,'fact_units':units,'facts':len(audit['fact_ids']),'quality_gate':gate,
 'status':{'accepted':'visual_review_required','rejected':'text_rejected','needs_reconciliation':'needs_reconciliation'}[gate['status']],
 'policy_review':{'version':VERSION,'attempt':n,'folder':str(d/'policy_review_v1'/f'attempt_{n:02d}'),'original_result_sha256':digest(d/'result.json')}}

def verify_attempt(value,raw,d,n):
 from .sentence_production import verify_call,quality_decision
 from .sentence_pause import fact_units
 d=Path(d);f=d/'policy_review_v1'/f'attempt_{n:02d}'
 if read(f/'identity.json')!=identity(raw,d,n):raise ValueError('Policy recheck identity changed')
 for label in ('audit_enums','independent_text_review_v2'):
  if read(f/(label+'_clip_contract.json'))!={'version':VERSION}:raise ValueError('New review missing clip-only contract')
  binding=read(f/(label+'_clip_identity.json'))
  if binding.get('reference')!=raw['reference'] or binding.get('actual')!=raw['actual'] or binding.get('excluded_from_model') is not True:raise ValueError('Selected clip review binding changed')
 audit=verify_call(f,'audit_enums');critic=verify_call(f,'independent_text_review_v2');units=fact_units(raw['actual']);gate=quality_decision(raw['reference'],raw['actual'],audit,units,critic)
 if value!=reconstruct(raw,d,n,audit,units,gate):raise ValueError('Policy recheck result/media changed')
 return value

def recheck(raw,d,check):
 d=Path(d)
 if not eligible(raw,d):return raw
 verify_original(raw,d);sentences=read(timeline_path(d))['sentences'];context=sentences[max(0,raw.get('first_sentence',0)-1):raw.get('last_sentence',0)+2]
 from .sentence_pause import review_text_enums
 from .sentence_production import review_quality
 for n in (1,2):
  f=d/'policy_review_v1'/f'attempt_{n:02d}';f.mkdir(parents=True,exist_ok=True);freeze(f/'identity.json',identity(raw,d,n))
  if (f/'result.json').exists():value=verify_attempt(read(f/'result.json'),raw,d,n)
  else:
   check();correction={'attempt':n,'policy':VERSION}
   audit,units,_=review_text_enums(raw['reference'],{'text':raw['actual']},context,f,check,correction=correction)
   gate=review_quality(raw['reference'],raw['actual'],audit,units,context,f,check,correction=correction)
   value=reconstruct(raw,d,n,audit,units,gate);freeze(f/'result.json',value);verify_attempt(value,raw,d,n)
  if value['status']!='needs_reconciliation':return value
 return value

def effective(raw,d,result):
 d=Path(d);meta=result['policy_review'];n=meta.get('attempt')
 if meta.get('version')!=VERSION or type(n)!=int or n not in (1,2) or not eligible(raw,d):raise ValueError('Invalid policy review pointer/budget')
 verify_original(raw,d);previous=raw
 for i in range(1,n+1):
  if previous['status']!='needs_reconciliation':raise ValueError('Recheck continued after resolved result')
  previous=verify_attempt(read(d/'policy_review_v1'/f'attempt_{i:02d}'/'result.json'),raw,d,i)
 if meta!=previous['policy_review']:raise ValueError('Policy review pointer changed')
 return previous
