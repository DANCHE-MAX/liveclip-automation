"""Sentence/pause processor inside existing durable stages and delivery contracts."""
from pathlib import Path
from .gates import read,append_gate
from .discovery import check_execution
from liveclip.clipping_sop import require_phase_gate,digest
from liveclip.doubao_audio import atomic_json
from liveclip.sentence_pause_pipeline import run,freeze
from liveclip.sentence_production import VERSION,verify_result
from liveclip.visual_context import review as review_visual, REVISION as VISUAL_REVISION
from liveclip.doubao_product import classify
from liveclip.execution_recovery import enabled

def exclusion(job,work,raw):
 """Explicit, evidence-bound exclusion only; never promotes a model verdict."""
 d=work/f'candidate_{raw["id"]:02d}';path=d/'reconciliation.json'
 if not path.exists():return None
 receipt=read(path)
 expected={'action':'exclude','job_id':job['id'],'source_sha256':job['source_sha256'],
           'candidate_id':raw['id'],'result_sha256':digest(d/'result.json')}
 if any(receipt.get(k)!=v for k,v in expected.items()) or not receipt.get('reason'):
  raise ValueError('Candidate reconciliation identity or exclusion action invalid')
 if read(d/'result.json')!=raw:raise ValueError('Candidate reconciliation result differs')
 return receipt

def quarantine_text_review(job,work,raw):
 """Exclude an unresolved text verdict without promoting it or changing media."""
 if not job.get('id'):raise ValueError('Missing quarantine job identity')
 d=work/f'candidate_{raw["id"]:02d}'
 receipt={'action':'exclude','automatic':True,'policy':'isolate_text_review_conflict_v1',
          'job_id':job['id'],'source_sha256':job['source_sha256'],'candidate_id':raw['id'],
          'original_result_sha256':digest(d/'result.json'),
          'effective_result_sha256':__import__('hashlib').sha256(__import__('json').dumps(raw,sort_keys=True,ensure_ascii=False).encode()).hexdigest(),
          'reason':'文字审核异常隔离（非商品质量结论）：'+'; '.join(raw['quality_gate']['reasons'])}
 path=d/'automatic_quarantine.json'
 if path.exists():
  if read(path)!=receipt:raise ValueError('Quarantine identity changed')
 else:atomic_json(path,receipt)
 return receipt

def execute(job,step):
 root=Path(job['root']);out=Path(job['output'])/'product_v1';out.mkdir(exist_ok=True);work=out/'sentence_v2';check=lambda:check_execution(root)
 if step in ('semantic','verify_semantic'):
  require_phase_gate(job['sop_state'],'semantic',job['source_sha256'])
  r=run(job['source'],work,phase='semantic',strict=True,resource_locked=True,control_check=check,max_clips=8)
  if read(work/'manifest.json')['source_sha256']!=job['source_sha256']:raise ValueError('Source identity mismatch')
  candidates=[{'id':i,'title':w['product'],'text':w['reference'],'reason':w['reason'],'kind':'product','window_id':w['id']} for i,w in enumerate(r['selected'])]
  freeze(out/'selection.json',{'version':VERSION,'source_sha256':job['source_sha256'],'candidates':candidates})
  if candidates:classify(out,check,recovery=enabled(root))
  else:freeze(out/'classification.json',{'assignments':[]})
  if step=='verify_semantic':append_gate(job['sop_state'],7,[work/'source_transcript.json',work/'sentence_timeline.json',work/'quiet_gaps.json',work/'selected.json',out/'selection.json',out/'classification.json'])
  return {'status':'ok' if candidates or step=='semantic' else 'no_qualifying_clips'}
 if step=='review':
  require_phase_gate(job['sop_state'],'review',job['source_sha256'])
  r=run(job['source'],work,phase='review',strict=True,resource_locked=True,control_check=check,max_clips=8,max_new_candidates=1)
  from liveclip.quality_recovery import enabled as quality_enabled,recover_review
  if quality_enabled(root):
   r['results']=[recover_review(item,work/f'candidate_{item["id"]:02d}',check) if item['status']=='needs_reconciliation' and not exclusion(job,work,item) else item for item in r['results']]
  if r.get('status')=='reviewing':return {'status':'waiting_resource','reason':'Candidate checkpoint'}
  results=[]
  for raw in r['results']:
   d=work/f'candidate_{raw["id"]:02d}';target=out/f'candidate_{raw["id"]:02d}/result.json'
   if target.exists():
    item=read(target)
    if item['status']=='accepted':verify_result(item)
    results.append(item);continue
   resolution=(exclusion(job,work,raw) or quarantine_text_review(job,work,raw)) if raw['status']=='needs_reconciliation' else None
   origin=d
   if enabled(root) and raw['status']=='text_rejected' and not raw.get('review_recovery'):
    from liveclip.boundary_repair import attempt
    raw,d,waiting=attempt(raw,origin,work,job['source'],check)
    if waiting:return {'status':'waiting_resource','reason':'Boundary repair checkpoint; at most two revised windows'}
    if raw['status']=='needs_reconciliation':resolution=quarantine_text_review(job,work,raw)
   if enabled(root) and d==origin and raw['status']=='text_rejected' and not raw.get('review_recovery'):
    from liveclip.edge_trim import attempt as trim_attempt
    raw,d,waiting=trim_attempt(raw,origin,work,job['source'],check)
    if waiting:return {'status':'waiting_resource','reason':'Edge trim checkpoint; at most two revised clips'}
    if raw['status']=='needs_reconciliation':resolution=quarantine_text_review(job,work,raw)
   repair_meta={}
   if d!=origin:
    if d.parent.name=='edge_trim':repair_meta={'edge_trim_origin':str(origin),'edge_trim_attempt':int(d.name.split('_')[-1])}
    else:repair_meta={'boundary_repair_origin':str(origin),'repair_attempt':int(d.name.split('_')[-1])}
   item={**raw,**repair_meta,'status':'rejected','title':read(d/'plan.json')['product'],'start':raw['source_start'],'end':raw['source_end'],'evidence':str(d),'original_text':raw['reference'],'actual_transcript':raw['actual'],'reason':'; '.join(raw['quality_gate']['reasons'])}
   if resolution:
    item['reason']=resolution['reason'];item['reconciliation']=resolution
    if resolution.get('automatic'):item['quarantined']=True
   visual_resolution=d/'visual_resolution.json'
   if raw['status']=='visual_review_required' and visual_resolution.exists():
    vr=read(visual_resolution)
    expected={'action':'exclude','job_id':job['id'],'source_sha256':job['source_sha256'],'candidate_id':raw['id'],'video_sha256':raw['sha256'],'visual_review_sha256':digest(d/'visual_context_review.json')}
    if any(vr.get(k)!=v for k,v in expected.items()) or not vr.get('reason'):raise ValueError('Visual exclusion identity differs')
    item['reason']=vr['reason'];item['quarantined']=vr.get('quarantined',True);item['visual_resolution']=vr
   elif raw['status']=='visual_review_required':
    visual=review_visual(raw,d,check)
    if visual['status']=='reviewing':return {'status':'waiting_resource','reason':'Visual context checkpoint'}
    item['visual_revision']=VISUAL_REVISION;item['visual_evidence']=visual['evidence']
    if visual['status']=='needs_reconciliation':return {'status':'needs_reconciliation','reason':'Visual evidence uncertain or contradictory','candidate':raw['id']}
    if visual['pass']:item['status']='accepted';verify_result(item)
    else:item['reason']='Independent visual review failed or uncertain'
   target.parent.mkdir(exist_ok=True);atomic_json(target,item);results.append(item)
   atomic_json(out/'review_progress.json',{'processed':len(results),'total':len(r['results']),'results':results})
   return {'status':'waiting_resource','reason':'Visual review checkpoint'}
  atomic_json(out/'review_result.json',{'source_sha256':job['source_sha256'],'processor':VERSION,'processed':results,'accepted':[x for x in results if x['status']=='accepted'],'quarantined':[x['id'] for x in results if x.get('quarantined')]} )
  return {'status':'ok'}
 if step=='verify_review':
  r=read(out/'review_result.json')
  if r['processor']!=VERSION or r['source_sha256']!=job['source_sha256']:raise ValueError('Review identity changed')
  if not r['accepted']:return {'status':'no_qualifying_clips'}
  for x in r['accepted']:verify_result(x)
  append_gate(job['sop_state'],8,[out/'review_result.json',*[Path(x.get('visual_evidence',str(Path(x['evidence'])/'visual_review.json'))) for x in r['accepted']]])
  return {'status':'ok'}
 raise ValueError('Unknown sentence review stage')
