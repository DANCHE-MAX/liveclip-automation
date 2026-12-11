"""Missing spoken product name is deferred to visual review, never final approval."""
import re,json
from pathlib import Path
from .doubao_audio import atomic_json
VERSION='product_name_optional_visual_binding_v1'
TEXT_RULE='\n用户业务规则：每段台词不要求说出商品名称、品牌、SKU或服装种类；商品身份由后续画面核对。只因出现这件/衣服/颜色/尺码、未重报具体商品名，不得判开头结尾不完整、混合商品或非商品内容，也不得仅凭缺名称返回uncertain。请分别判断句子语法/首尾、是否明确换了商品、商品事实和闲聊。只有明确出现不同商品并切换讲解才判mixed。缺商品名不改变两个独立事实、完整首尾、无促销闲聊的标准。'
VISUAL_RULE='\n用户业务规则：视频中的商品可通过实际展示承接台词中的这件/衣服/它，不要求台词或画面重报商品名、SKU、品牌。请核对实际画面是否展示台词所指的商品及可见属性，不因缺少正式名称本身判uncertain。画面确实不可见、属性矛盾或混讲其他商品仍应指出；不能假定一定展示了商品。'

def defer_identity(row,reference):
 if row.get('decision')!='uncertain' or row.get('reason_code')!='uncertain':return False
 reason=row.get('reason','')
 missing=bool(re.search(r'未明确具体商品|未明确.{0,8}(商品|服装|衣服).{0,8}(名称|名字|种类|类型|款式)',reason))
 if not missing or any(x in reason for x in ('不完整','未完成','截断','混合','促销','闲聊','缺乏','不足','不一致')):return False
 if any(x in reference for x in ('感谢下单','感谢小宝下单','感谢我们','全场支持点单','有券可以用','飘个一','运费险','七天无理由')):return False
 return True

def prompt_rule(out,label,prompt,*,visual=False):
 out=Path(out);prior=out/(label+'_input.json');marker=out/(label+'_product_name_policy.json')
 if prior.exists() and not marker.exists():return prompt
 if not marker.exists():atomic_json(marker,{'version':VERSION})
 if json.loads(marker.read_text())!={'version':VERSION}:raise ValueError('Product identity policy changed')
 return prompt+(VISUAL_RULE if visual else TEXT_RULE)
