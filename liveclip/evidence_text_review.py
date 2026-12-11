"""Evidence-only model output, deterministic verdicts, replayable derivation receipts."""
import json,hashlib
from pathlib import Path
from .sentence_pause import obj,text,enum,fact_units,normalize
from .doubao_audio import atomic_json
VERSION='evidence_only_text_v1'
ROOT=Path(__file__).resolve().parents[1]
CATEGORIES=['fabric_texture','layer_structure','thermal_heating','antibacterial','antistatic','fit_cut','size_fit','wearing_scene','season_weather','care','color','craft']
KINDS=['opening_incomplete','ending_incomplete','chatter','promotion','mixed_product','uncertain']
FACT=obj({'category':enum(CATEGORIES),'evidence_ids':{'type':'array','items':text()},'quote':text()})
ISSUE=obj({'kind':enum(KINDS),'evidence_ids':{'type':'array','items':text()},'quote':text(),'reason':text(),'missing_part':text()})
BASE={'facts':{'type':'array','items':FACT},'issues':{'type':'array','items':ISSUE}}
SCHEMA=obj({**BASE,'comparison':obj({'relation':enum(['equivalent','material_change','uncertain']),'reference_quote':text(),'actual_quote':text(),'reason':text()})})
WINDOW_SCHEMA=obj({'checks':{'type':'array','items':obj({'window_id':text(),'product':text(),**BASE})}})

def fingerprint(s):return hashlib.sha256(s.encode()).hexdigest()

def enabled(out):
 out=Path(out);marker=out/'evidence_only_text_policy.json'
 if marker.exists():
  if json.loads(marker.read_text())!={'version':VERSION}:raise ValueError('Evidence-only policy changed')
  return True
 if (out/'audit_enums_input.json').exists() or (out/'audit_enums.json').exists():return False
 p=ROOT/'config/text_evidence_policy.json'
 if out.resolve().is_relative_to(ROOT) and p.exists() and json.loads(p.read_text()).get('enabled') is True:
  atomic_json(marker,{'version':VERSION});return True
 return False

def quoted_span(actual,unit_rows,ids,quote):
 """Require an exact source substring covered by cited units and punctuation."""
 if not normalize(quote):return False
 start=actual.find(quote)
 while start>=0:
  end=start+len(quote);cursor=start
  for unit in unit_rows:
   lo=max(start,unit['text_start']);hi=min(end,unit['text_end'])
   if lo>=hi:continue
   if unit['id'] not in ids or normalize(actual[cursor:lo]):break
   cursor=hi
  else:
   if cursor>start and not normalize(actual[cursor:end]):return True
  start=actual.find(quote,start+1)
 return False

def derive(reference,actual,evidence,*,categories=None):
 if set(evidence)!={'facts','issues','comparison'}:raise ValueError('Model must return evidence only; no decision or scores')
 unit_rows=fact_units(actual);units={u['id']:u['text'] for u in unit_rows};facts=evidence['facts'];issues=evidence['issues'];groups={};quotes=set()
 def cited(item):
  ids=item.get('evidence_ids');quote=item.get('quote')
  if not isinstance(ids,list) or not ids or len(ids)!=len(set(ids)) or any(i not in units for i in ids):raise ValueError('Invalid evidence IDs')
  if not isinstance(quote,str) or not quote.strip() or not quoted_span(actual,unit_rows,ids,quote):raise ValueError('Evidence quote not in cited source unit')
  return ids
 if not isinstance(facts,list) or not isinstance(issues,list):raise ValueError('Missing evidence arrays')
 for fact in facts:
  ids=cited(fact);category=fact.get('category')
  if category not in (CATEGORIES if categories is None else categories):raise ValueError('Unknown product fact category')
  if normalize(fact['quote']) in quotes:raise ValueError('Same quote counted as multiple facts')
  quotes.add(normalize(fact['quote']));groups.setdefault(category,[]).extend(i for i in ids if i not in groups.get(category,[]))
 for issue in issues:
  cited(issue)
  if issue.get('kind') not in KINDS or not issue.get('reason'):raise ValueError('Invalid issue evidence kind')
  if issue['kind'].endswith('_incomplete') and not issue.get('missing_part'):raise ValueError('Incomplete claim must identify missing part')
 comparison=evidence['comparison'];relation=comparison.get('relation')
 if relation not in ('equivalent','material_change','uncertain'):raise ValueError('Invalid ASR comparison evidence')
 if normalize(reference)==normalize(actual):
  if relation!='equivalent':raise ValueError('Identical text contradicts claimed ASR change')
 else:
  if not comparison.get('reference_quote') or comparison['reference_quote'] not in reference or not comparison.get('actual_quote') or comparison['actual_quote'] not in actual or not comparison.get('reason'):raise ValueError('ASR comparison lacks exact two-sided evidence')
  if relation=='material_change' and normalize(comparison['reference_quote'])==normalize(comparison['actual_quote']):raise ValueError('ASR change cites identical phrases')
 kinds={i['kind'] for i in issues};definite=kinds-{'uncertain'};enough=len(groups)>=2
 status='rejected' if definite or not enough or relation=='material_change' else 'needs_reconciliation' if 'uncertain' in kinds or relation=='uncertain' else 'accepted'
 reasons=[i['reason']+'：'+i['quote'] for i in issues]
 if not enough:reasons.append('独立商品事实类别不足两类')
 if relation!='equivalent':reasons.append('转写语义变化或待核对：'+comparison.get('reason',''))
 gate={'status':status,'reasons':reasons}
 audit={'decision':{'accepted':'pass','rejected':'reject','needs_reconciliation':'uncertain'}[status],'opening':'incomplete' if 'opening_incomplete' in kinds else 'complete','ending':'incomplete' if 'ending_incomplete' in kinds else 'complete','topic':'mixed' if 'mixed_product' in kinds else 'single_product','content':'filler_or_promotion' if kinds&{'chatter','promotion'} else 'product_only','comparison':relation,'information_score':4 if enough else 2,'completeness_score':2 if kinds&{'opening_incomplete','ending_incomplete'} else 4,'fact_ids':list(dict.fromkeys(i for g in groups.values() for i in g)),'reason':'; '.join(reasons) if reasons else '程序判定：至少两类可定位商品事实，无已报告内容缺损，转写语义一致','program_evidence_version':VERSION,'program_reference_sha256':fingerprint(reference),'program_actual_sha256':fingerprint(actual),'program_fact_groups':list(groups.values()),'program_gate':gate,'score_source':'program_criteria_mapping_v1'}
 critic={'decision':audit['decision'],'issues':[{'kind':'incomplete' if x['kind'].endswith('_incomplete') else x['kind'],'quote':x['quote'],'reason':x['reason'],'evidence_ids':x['evidence_ids']} for x in issues],'distinct_fact_groups':list(groups.values()),'program_evidence_version':VERSION,'program_reference_sha256':fingerprint(reference),'program_actual_sha256':fingerprint(actual),'program_gate':gate}
 return {'audit':audit,'critic':critic,'gate':gate}

def binding_payload(out,reference,actual,role):
 payload={'reference':reference,'actual':actual,'fact_units':fact_units(actual),'role':role}
 for parent in (Path(out),*Path(out).parents):
  request=parent/'review_round_request.json'
  if request.exists():
   payload['review_round_sha256']=fingerprint(request.read_text());break
 return payload

def run(out,reference,actual,role,check,seed):
 if role not in ('audit','critic'):raise ValueError('Unknown text review role')
 from .source_quote_positions import VERSION as POSITIONS
 target='audit_enums' if role=='audit' else 'independent_text_review_v2'
 meta=Path(out)/(target+'_derived.json')
 if meta.exists() and (Path(out)/(target+'.json')).exists() and json.loads(meta.read_text()).get('quote_contract')==POSITIONS:
  saved=json.loads(meta.read_text())
  if (saved.get('reference'),saved.get('actual'),saved.get('role'))!=(reference,actual,role):raise ValueError('Frozen review text binding changed')
  from .sentence_production import verify_call
  return verify_call(out,target)
 from .source_quote_retry_once import auth_path
 if auth_path(out,role).exists():raise ValueError('Explicit one-shot review pending or uncertain; authorized runner/reconciliation only')
 from .source_quote_adaptation import marker,run as run_adaptation
 if marker(out,role).exists():return run_adaptation(out,reference,actual,role,check)
 from .source_quote_positions import use_positions,run as run_positions
 if use_positions(out,role):return run_positions(out,reference,actual,role,check,seed)
 from .product_identity_routing import TEXT_RULE
 from .selection_json_repair import confirmed_invalid_json
 out=Path(out);target='audit_enums' if role=='audit' else 'independent_text_review_v2';previous=None
 payload=binding_payload(out,reference,actual,role)
 for n in (1,2):
  label=f'{role}_evidence_v1_{n:02d}'
  prompt='只返回商品事实证据、具体问题证据和两次转写的语义对应证据；禁止输出decision、通过/拒绝结论、分数或四项布尔判断，最终结论由程序计算。只看文字，不听音、不改原话。facts用给定F编号和逐字quote，按真实属性分类；同一类别换说法只算一类，展示引导和闲聊不是商品事实，不能重复引用凑数。外层绒面结构与内层远红外发热分别属于fabric_texture与thermal_heating，抗菌与抗静电也分别计类。issues列出所有实际缺损；引用必须来自实际台词，首尾不完整须说明缺少哪部分，不能只因这件/它或缺商品名判不完整。禁止为了通过而漏报真实问题。两次转写如仅标点、口语等不改实际含义，comparison可equivalent；数字、否定、商品属性实质变化必须给双方对应原话。独立复核角色须重新查看原文，不继承首审结论。'+TEXT_RULE
  prompt+='引用规则：quote必须逐字复制actual，不能改写或删去中间字。跨句引用必须列齐所涉及的全部F编号；优先使用单句内最短且完整的属性引用。'
  if previous:prompt+='\n上一轮仅程序校验错误需修复：'+previous
  prompt+='\nEVIDENCE_BINDING_JSON\n'+json.dumps(payload,ensure_ascii=False)
  try:
   raw=seed(out,label,prompt,SCHEMA,check);derived=derive(reference,actual,raw);value=derived[role]
   atomic_json(out/(target+'.json'),value);atomic_json(out/(target+'_derived.json'),{'version':VERSION,'node':label,'reference':reference,'actual':actual,'role':role})
   return value
  except (ValueError,RuntimeError) as e:
   if isinstance(e,RuntimeError) and not confirmed_invalid_json(out,label,e):raise
   previous=str(e);atomic_json(out/(label+'_validation_error.json'),{'error':previous})
   if n==2:raise ValueError('Evidence-only corrections exhausted: '+previous) from e

def verify_derived(out,label,verify_node):
 out=Path(out);meta=json.loads((out/(label+'_derived.json')).read_text())
 from .source_quote_positions import VERSION as POSITIONS,verify as verify_positions
 if meta.get('quote_contract')==POSITIONS:return verify_positions(out,label,meta,verify_node)
 expected_role={'audit_enums':'audit','independent_text_review_v2':'critic'}.get(label)
 if meta.get('version')!=VERSION or meta.get('role')!=expected_role or meta.get('node') not in (f'{expected_role}_evidence_v1_01',f'{expected_role}_evidence_v1_02'):raise ValueError('Derived evidence identity changed')
 inp=json.loads((out/(meta['node']+'_input.json')).read_text());payload=json.loads(inp['prompt'].split('\nEVIDENCE_BINDING_JSON\n',1)[1])
 if payload!=binding_payload(out,meta['reference'],meta['actual'],meta['role']):raise ValueError('Derived text binding differs from model input')
 raw=verify_node(out,meta['node']);value=derive(meta['reference'],meta['actual'],raw)[meta['role']]
 if value!=json.loads((out/(label+'.json')).read_text()):raise ValueError('Program-derived verdict changed')
 return value

def quality(reference,actual,audit,critic,units,enum_pass):
 for value in (audit,critic):
  if value.get('program_evidence_version')!=VERSION or value.get('program_reference_sha256')!=fingerprint(reference) or value.get('program_actual_sha256')!=fingerprint(actual):return {'status':'needs_reconciliation','reasons':['Program evidence binding differs']}
 gates=[audit['program_gate'],critic['program_gate']]
 if gates[0]['status']!=gates[1]['status']:return {'status':'needs_reconciliation','reasons':['Independent evidence reviews disagree']}
 if gates[0]['status']=='accepted' and not enum_pass(reference,actual,audit,units):return {'status':'rejected','reasons':['Deterministic text, boundary or similarity gate failed']}
 return {'status':gates[0]['status'],'reasons':list(dict.fromkeys(x for g in gates for x in g['reasons']))}


def window_row(option,raw,positions=False,policy=None):
 if set(raw)!={'window_id','product','facts','issues'} or raw['window_id']!=option['id']:raise ValueError('Window evidence identity changed or model supplied verdict')
 if positions:
  from .source_quote_positions import extract,VERSION as POSITIONS
  evidence,receipt=extract(option['reference'],option['reference'],{'facts':raw['facts'],'issues':raw['issues'],'comparison':{'relation':'equivalent','reference_span':None,'actual_span':None,'reason':'同一窗口原文，无第二次转写'}})
 else:evidence={'facts':raw['facts'],'issues':raw['issues'],'comparison':{'relation':'equivalent','reference_quote':'','actual_quote':'','reason':'同一窗口原文，无第二次转写'}}
 derive_window=derive
 if policy:
  from .candidate_policy import SUPPORTED,derive as content_derive
  derive_window=lambda r,a,e:content_derive(r,a,e,policy=policy)
  if policy not in SUPPORTED:raise ValueError('Unknown window content policy')
 derived=derive_window(option['reference'],option['reference'],evidence);a=derived['audit'];status=derived['gate']['status'];quote=evidence['facts'][0]['quote'] if evidence['facts'] else evidence['issues'][0]['quote'] if evidence['issues'] else option['reference']
 row={'window_id':option['id'],'decision':{'accepted':'select','rejected':'reject','needs_reconciliation':'uncertain'}[status],'product':raw['product'] or '画面中展示的服装','opening_complete':a['opening']=='complete','ending_complete':a['ending']=='complete','same_product':a['topic']=='single_product','product_only':a['content']=='product_only','fact_groups':a['program_fact_groups'],'quote':quote,'reason_code':'qualified' if status=='accepted' else 'uncertain' if status=='needs_reconciliation' else 'insufficient_facts' if len(a['program_fact_groups'])<2 else 'incomplete' if not a['opening']=='complete' or not a['ending']=='complete' else 'mixed_product' if a['topic']=='mixed' else 'promotion','reason':a['reason'],'program_evidence_version':VERSION,'model_evidence':raw}
 if positions:row.update(program_quote_contract=POSITIONS,program_source_quotes=receipt)
 if policy:row['candidate_policy']=policy
 return row

def enabled_windows(folder):
 folder=Path(folder);marker=folder/'evidence_only_windows.json'
 if marker.exists():
  if json.loads(marker.read_text())!={'version':VERSION}:raise ValueError('Window evidence policy changed')
  return True
 if list(folder.glob('window_checks_*_input.json')):return False
 p=ROOT/'config/text_evidence_policy.json'
 if folder.resolve().is_relative_to(ROOT) and p.exists() and json.loads(p.read_text()).get('enabled') is True:
  atomic_json(marker,{'version':VERSION});return True
 return False

def window_batch(options,model,positions=False,policy=None):
 rows=model.get('checks');lookup={w['id']:w for w in options}
 if not isinstance(rows,list) or len(rows)!=len(options) or {x.get('window_id') for x in rows}!=set(lookup):raise ValueError('Window evidence coverage missing or repeated')
 return {'checks':[window_row(lookup[x['window_id']],x,positions,policy) for x in rows]}
