"""One separate cached correction node; preserve the invalid original response."""
from pathlib import Path
import json
from .doubao_audio import atomic_json

def confirmed_invalid_json(out,label,error):
 if 'Invalid Ark JSON' in str(error):return True
 if 'Ark request requires reconciliation' not in str(error):return False
 from .execution_recovery import matching_receipt
 out=Path(out);pin=out/(label+'_input.json');owner=next((p for p in (out,*out.parents) if p.name=='product_v1'),out)
 receipt=matching_receipt(owner/'model_cache',json.loads(pin.read_text())) if pin.exists() else None
 return bool(receipt and json.loads(receipt.read_text()).get('status')=='invalid_json')

def choose(out,label,prompt,schema,check,seed):
 try:return seed(out,label,prompt,schema,check)
 except (ValueError,RuntimeError) as e:
  out=Path(out)
  if not confirmed_invalid_json(out,label,e):raise
  out.mkdir(parents=True,exist_ok=True)
  atomic_json(out/(label+'_json_repair_policy.json'),{'version':'single_json_repair_v1','original_label':label,'repair_label':label+'_json_repair_01','max_new_nodes':1})
  correction=prompt+'\n输出格式修正：上次返回JSON语法无效。只输出一个符合schema的JSON对象，不写解释，不重复括号；最多8条choices，每条reason控制在50字内。没有合格片段返回{\"choices\":[]}，不能用互动、售后保障、价格促销凑商品事实。原有质量要求不变。'
  return seed(out,label+'_json_repair_01',correction,schema,check)
