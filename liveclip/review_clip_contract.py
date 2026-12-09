"""Versioned review inputs: evaluate selected media only; retain external context locally."""
import json
from pathlib import Path
from .doubao_audio import atomic_json
VERSION='selected_clip_only_v1'
INSTRUCTIONS='''\n本轮审核对象仅是reference/actual中的实际保留片段；外部上下文没有进入该视频，不能拿片段外的闲聊、已剪掉的互动或旧审核结论来判本片开头/内容不合格。旧上下文仅在本地冻结追溯，不提供给模型。
开头完整指实际台词的商品说明能独立表达，不要求正式开场白、重复商品名或“大家好”。“这个/这件/这条是蓝色、采用某种面料”等完整商品属性句，不因指示代词本身而判incomplete；“对/够用够用”、只剩回答而无问题、缺主谓宾或半句仍应拒绝。不要把“前一段是闲聊”当成本片不完整的证据。
comparison必须评估具体语义，不凭它/咱/你等字形差异自动拒绝，也不自动放行。只有商品属性、数字、尺码、否定、适用对象、实际商品主体等改变才判material_change；“这道工艺给它/给咱做到位”等口语受益指代不改变商品工艺时应判equivalent。不能因此忽略真正主语或否定变化；判断不清保留uncertain。
抗菌、抗静电、发热等不同属性应按真实独立含义分组，不能因同一句出现就合成一个事实，也不按字数拆分。至少两个独立事实、完整首尾、同一商品、无促销闲聊、两项评分均>=4等标准不变。不得修改ASR台词。所有quote必须逐字引用本轮实际台词或本轮首审理由，不能添加来源标签。'''

def inputs(out,label,reference,actual,context,correction):
 out=Path(out);out.mkdir(parents=True,exist_ok=True);policy=out/(label+'_clip_contract.json');prior=out/(label+'_input.json')
 if not policy.exists():
  if prior.exists():return context,correction,''
  atomic_json(policy,{'version':VERSION})
 if json.loads(policy.read_text())!={'version':VERSION}:raise ValueError('Unknown selected clip review contract')
 identity={'reference':reference,'actual':actual,'outside_context':context,'excluded_from_model':True}
 p=out/(label+'_clip_identity.json')
 if p.exists() and json.loads(p.read_text())!=identity:raise ValueError('Frozen selected clip identity/context changed')
 if not p.exists():atomic_json(p,identity)
 fresh=None if correction is None else {'attempt':correction['attempt'],'policy':VERSION,'instruction':'只依据本轮实际保留台词和本轮首审；不继承旧结论'}
 return [],fresh,INSTRUCTIONS
