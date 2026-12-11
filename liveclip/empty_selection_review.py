"""Evidence-bound window checks after an empty selection, never final approval."""
import json
from pathlib import Path
from .sentence_pause import obj,text,enum,fact_units
from .doubao_audio import atomic_json
VERSION='empty_selection_review_v1'
CODES=['qualified','chatter','promotion','incomplete','mixed_product','insufficient_facts','uncertain']
ROW=obj({'window_id':text(),'decision':enum(['select','reject','uncertain']),'product':text(),'opening_complete':{'type':'boolean'},'ending_complete':{'type':'boolean'},'same_product':{'type':'boolean'},'product_only':{'type':'boolean'},'fact_groups':{'type':'array','items':{'type':'array','items':text()}},'quote':text(),'reason_code':enum(CODES),'reason':text()})
SCHEMA=obj({'checks':{'type':'array','items':ROW}})

def validate_batch(options,decision):
 rows=decision.get('checks');ids=[o['id'] for o in options]
 if not isinstance(rows,list) or len(rows)!=len(ids) or {x.get('window_id') for x in rows}!=set(ids):raise ValueError('Window coverage missing or repeated')
 lookup={w['id']:w for w in options};result=[]
 for row in rows:
  w=lookup[row['window_id']]
  if row.get('program_evidence_version')=='evidence_only_text_v1':
   from .evidence_text_review import window_row
   from .source_quote_positions import VERSION as POSITIONS
   if row!=window_row(w,row['model_evidence'],row.get('program_quote_contract')==POSITIONS,row.get('candidate_policy')):raise ValueError('Program-derived window verdict changed')
   result.append(row);continue
  quote=row.get('quote');groups=row.get('fact_groups');units={x['id'] for x in fact_units(w['reference'])}
  if not isinstance(quote,str) or not quote.strip() or quote not in w['reference']:raise ValueError('Window evidence quote invented')
  if not isinstance(groups,list) or any(not isinstance(g,list) or not g for g in groups):raise ValueError('Invalid product fact groups')
  flat=[x for g in groups for x in g]
  if len(flat)!=len(set(flat)) or any(x not in units for x in flat):raise ValueError('Unknown or duplicate fact evidence IDs')
  flags=[row.get(k) for k in ('opening_complete','ending_complete','same_product','product_only')]
  if any(type(x) is not bool for x in flags):raise ValueError('Missing window quality findings')
  if row.get('decision') not in ('select','reject','uncertain') or row.get('reason_code') not in CODES or not row.get('reason'):raise ValueError('Missing window decision evidence')
  qualified=all(flags) and len(groups)>=2
  if row['decision']=='select' and (not qualified or row['reason_code']!='qualified' or not row.get('product')):raise ValueError('Window selection contradicts required gates')
  if row['reason_code']=='insufficient_facts' and len(groups)>=2:raise ValueError('Fact count contradicts insufficient_facts')
  if row['decision']=='reject' and qualified:raise ValueError('Rejection contradicts positive window findings')
  result.append(row)
 return sorted(result,key=lambda x:ids.index(x['window_id']))

def review(options,out,check,seed,maximum):
 out=Path(out);out.mkdir(parents=True,exist_ok=True);all_rows=[]
 correction=out/'priority_repairs.json'
 if correction.exists():
  from .targeted_window_repairs import validate
  result=validate(options,json.loads(correction.read_text()),maximum)
  atomic_json(out/'targeted_result.json',result);return result
 for index in range(0,len(options),10):
  batch=options[index:index+10];folder=out/f'batch_{index//10:03d}';folder.mkdir(exist_ok=True);previous=None
  from .evidence_text_review import enabled_windows,WINDOW_SCHEMA,window_batch
  evidence_mode=enabled_windows(folder)
  from .source_quote_positions import use_positions,WINDOW_SCHEMA as POSITION_SCHEMA,RULES,units,model_units
  positions=evidence_mode and use_positions(folder,'window')
  from .candidate_policy import bind,rules
  policy=bind(folder,'window',['window_source_positions_v2_*_input.json','window_checks_*_input.json']) if positions else None
  layout=folder/'window_local_offsets.json'
  if positions and not layout.exists() and not list(folder.glob('window_source_positions_v2_*_input.json')):atomic_json(layout,{'version':'unit_local_offsets_v1'})
  if layout.exists() and json.loads(layout.read_text())!={'version':'unit_local_offsets_v1'}:raise ValueError('Window source-position layout changed')
  for attempt in (1,2):
   check();payload=[{'window_id':w['id'],'text':w['reference'],'duration':w['end']-w['start'],'fact_units':model_units(w['reference']) if positions and layout.exists() else units(w['reference']) if positions else fact_units(w['reference'])} for w in batch]
   prompt='上游返回空选，需要逐窗口诊断，不是要求凑数。只看转写文字，不听音频，不改时间或原话。对给定每个window_id逐一输出checks，不能遗漏。select仅表示建议进入独立音画审核，不代表通过。要求完整首尾、同一商品、无促销感谢下单/操作闲聊、至少两个独立具体商品事实；同一事实换句话说不能算两组。完整商品属性句不因这个/这件等指示词机械拒绝。fact_groups只引用当前窗口F编号，按真实独立含义分组，不能混入展示引导或重复计数。quote必须逐字复制当前窗口台词，不得编造；reason说明据此取舍。需要保留不确定性时返回uncertain，不为结束任务而放行。所有布尔字段与decision、reason_code、事实组数必须一致。无合格内容可全部reject，但必须逐个给出真实依据。\n'+json.dumps(payload,ensure_ascii=False)
   if evidence_mode:
    prompt='对每个给定window_id只列商品事实facts与实际问题issues，并注明product；不要输出decision、布尔合格判断、分数或通过/拒绝结论，由程序计算。事实按真实商品属性分类：外层绒面fabric_texture、层次layer_structure、发热thermal_heating、抗菌antibacterial、抗静电antistatic、版型fit_cut、尺码size_fit、场景wearing_scene、季节season_weather、护理care、颜色color、工艺craft；同类重复说法只算一类。每条事实必须引用当前窗口F编号和逐字quote，不得把展示引导当事实。问题kind仅可opening_incomplete/ending_incomplete/chatter/promotion/mixed_product/uncertain；首尾缺损必须指出missing_part，其他问题missing_part可空。只看所给台词，不听音、不改写，不因这件或缺商品名判缺损。两项独立属性可在同一句内，不要合成一个含糊总事实。逐窗口输出完整checks，不遗漏，不编造引用。\n'+json.dumps(payload,ensure_ascii=False)
   if previous:prompt+='\n上一轮程序校验失败：'+previous+'。只修正上述错误，不降低标准。'
   if positions:
    prompt=RULES+'\n逐窗口返回checks及window_id、product、facts、issues；本节点不需要comparison，不输出任何引文或最终结论。\n'+json.dumps(payload,ensure_ascii=False)
    if previous:prompt+='\n上一轮仅位置校验失败：'+previous
   if policy:prompt+='\n'+rules(policy)
   label=f'window_source_positions_v2_{attempt:02d}' if positions else f'window_checks_{attempt:02d}'
   from .product_identity_routing import prompt_rule
   prompt=prompt_rule(folder,label,prompt)
   try:
    model_decision=seed(folder,label,prompt,POSITION_SCHEMA if positions else WINDOW_SCHEMA if evidence_mode else SCHEMA,check)
    decision=window_batch(batch,model_decision,positions,policy) if evidence_mode else model_decision
    rows=validate_batch(batch,decision);all_rows+=rows;atomic_json(out/'progress.json',{'checked':len(all_rows),'total':len(options),'suggested':sum(x['decision']=='select' for x in all_rows),'uncertain':sum(x['decision']=='uncertain' for x in all_rows)});break
   except (ValueError,RuntimeError) as e:
    from .selection_json_repair import confirmed_invalid_json
    if isinstance(e,RuntimeError) and not confirmed_invalid_json(folder,label,e):raise
    if any(x in str(e) for x in ('Pinned model input changed','Frozen request identity changed','Saved decision lacks matching')):raise
    previous=str(e);atomic_json(folder/f'validation_error_{attempt:02d}.json',{'error':previous})
    if attempt==2:
     # Preserve invalid model output; isolate only affected windows, never promote it.
     salvaged=[];raw_rows=model_decision.get('checks',[]) if isinstance(locals().get('model_decision'),dict) else []
     for option in batch:
      matches=[x for x in raw_rows if x.get('window_id')==option['id']]
      try:
       if len(matches)!=1:raise ValueError('Missing or repeated window verdict')
       candidate=window_batch([option],{'checks':matches},positions,policy) if evidence_mode else {'checks':matches}
       salvaged+=validate_batch([option],candidate)
      except ValueError as failure:
       salvaged.append({'window_id':option['id'],'decision':'quarantined','validation_error':str(failure),'raw_verdict':matches})
     all_rows+=salvaged
     atomic_json(folder/'isolated_windows.json',{'status':'partial_validation','checks':salvaged,'attempts':2})
     atomic_json(out/'progress.json',{'checked':len(all_rows),'total':len(options),'suggested':sum(x['decision']=='select' for x in all_rows),'quarantined':sum(x['decision']=='quarantined' for x in all_rows)})

 lookup={w['id']:w for w in options};chosen=[]
 for row in all_rows:
  from .product_identity_routing import defer_identity
  if row['decision']!='select' and not defer_identity(row,lookup[row['window_id']]['reference']):continue
  w=lookup[row['window_id']]
  if any(w['start']<lookup[c['window_id']]['end'] and w['end']>lookup[c['window_id']]['start'] for c in chosen):continue
  chosen.append({'window_id':w['id'],'product':row['product'],'reason':row['reason']})
  if len(chosen)>=maximum:break
 result={'version':VERSION,'window_count':len(options),'checks':all_rows,'choices':chosen,'suggested_only':True,'identity_deferred_to_visual':[x['window_id'] for x in all_rows if defer_identity(x,lookup[x['window_id']]['reference'])]}
 atomic_json(out/'result.json',result);return result
