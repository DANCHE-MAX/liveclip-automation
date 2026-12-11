"""Explicit evidence-bound agent repairs; recommendations still need full review."""
import hashlib

def validate(options,record,maximum):
 if not record.get('authorization'):raise ValueError('Targeted repair authorization missing')
 lookup={x['id']:x for x in options};chosen=[];seen=set();checks=[]
 for item in record['repairs']:
  key=item['window_id'];w=lookup.get(key)
  if w is None or key in seen:raise ValueError('Unknown or repeated repair target')
  seen.add(key)
  if hashlib.sha256(w['reference'].encode()).hexdigest()!=item['reference_sha256']:raise ValueError('Repair reference changed')
  quotes=item.get('quotes',[])
  if not quotes or len(quotes)!=len(set(quotes)) or any(not q or q not in w['reference'] for q in quotes):raise ValueError('Repair quote not in target text')
  if item.get('action') not in ('exclude','candidate_for_review') or not item.get('reason'):raise ValueError('Invalid repair action; final approval forbidden')
  checks.append(item)
  if item['action']=='exclude':continue
  if len(quotes)<2 or not item.get('product'):raise ValueError('Candidate requires two supported facts')
  if any(w['start']<lookup[c['window_id']]['end'] and w['end']>lookup[c['window_id']]['start'] for c in chosen):raise ValueError('Repaired candidates overlap')
  chosen.append({'window_id':key,'product':item['product'],'reason':item['reason']})
 if len(chosen)>maximum:raise ValueError('Too many repaired candidates')
 return {'version':'targeted_window_repair_v1','checks':checks,'choices':chosen,'suggested_only':True,'final_approval':False,'coverage':'targeted_only_remaining_windows_deferred'}
