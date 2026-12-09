"""Versioned, indexed evidence checks for new text critic calls only."""
import copy,json
from pathlib import Path
from .doubao_audio import atomic_json
VERSION='indexed_evidence_v1'

def sources(reference,audit,units):
 return {**{u['id']:u['text'] for u in units},**{'R'+u['id'][1:]:u['text'] for u in __import__('liveclip.sentence_pause',fromlist=['fact_units']).fact_units(reference)},'A000':audit.get('reason','')}

def validate(reference,actual,audit,units,critic):
 if 'evidence_version' not in critic:return [] # frozen legacy receipt
 if critic['evidence_version']!=VERSION:return ['Unknown evidence contract']
 table=sources(reference,audit,units);errors=[]
 for issue in critic.get('issues',[]):
  ids=issue.get('evidence_ids');quote=issue.get('quote')
  if not isinstance(ids,list) or not ids or len(ids)!=len(set(ids)) or any(i not in table for i in ids):
   errors.append('Invalid issue evidence IDs');continue
  if not isinstance(quote,str) or not quote.strip() or not any(quote in table[i] for i in ids):errors.append('Quote does not match indexed evidence')
  if issue.get('kind')!='contradiction' and not any(i.startswith(('F','R')) for i in ids):errors.append('Content issue cites only reviewer opinion')
 groups=critic.get('distinct_fact_groups',[])
 if any(i.get('kind')=='insufficient_facts' for i in critic.get('issues',[])) and len(groups)>=2:errors.append('Fact count contradicts insufficient_facts')
 if critic.get('decision')=='reject' and not critic.get('issues'):errors.append('Reject lacks indexed evidence')
 return errors

def contract(out,reference,audit,units,schema):
 out=Path(out);marker=out/'indexed_evidence_contract.json';prior=out/'independent_text_review_v2_input.json'
 if not marker.exists():
  if prior.exists():return schema,''
  atomic_json(marker,{'version':VERSION})
 if json.loads(marker.read_text())!={'version':VERSION}:raise ValueError('Evidence contract changed')
 schema=copy.deepcopy(schema);schema['properties']['evidence_version']={'type':'string','enum':[VERSION]};schema['required'].append('evidence_version')
 issue=schema['properties']['issues']['items'];issue['properties']['evidence_ids']={'type':'array','items':{'type':'string','enum':list(sources(reference,audit,units))},'minItems':1};issue['required'].append('evidence_ids')
 prompt='\n本节点输出 evidence_version=indexed_evidence_v1。每个issue必须提供evidence_ids，逐字quote必须在所列编号的单条文本中真实存在，不能跨条拼接、改写或用你自己的判断充当台词。F编号是实际切片台词，R编号是原转写，A000仅是首审理由；内容问题不能只引用A000。distinct_fact_groups只列真正商品事实组，感谢下单/展示引导不计；声称insufficient_facts时不得同时列出两组以上有效事实。不确定要明确uncertain，不要编造证据。证据索引：'+json.dumps(sources(reference,audit,units),ensure_ascii=False)
 return schema,prompt
