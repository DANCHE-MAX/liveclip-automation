"""Image-only review with an explicit, clip-bound official color name.

An official color name is not an RGB class. User confirmation is retained as a
separate fact; it never overrides garment structure, visibility or completeness.
"""
import json,math
from pathlib import Path
from .clipping_sop import digest
from .doubao_audio import atomic_json
from .sentence_pause_pipeline import freeze
from .sentence_pause import visual_pass
from .visual_context import images
REVISION='official_color_name_v1'

def binding(result):
 p=Path(result['visual_product_binding']);b=json.loads(p.read_text())
 if b.get('version')!=REVISION or b.get('video_sha256')!=result['sha256'] or b.get('authority')!='user_confirmed' or not b.get('statement') or not b.get('official_color_name'):raise ValueError('Missing/mismatched user-confirmed product color')
 return b

def validate_frames(manifest,frames):
 return visual_pass(manifest,frames) and all(f.get('uncertain') is False for f in frames)

def review(result,d,check):
 from .sentence_production import call,verify_call,VISUAL
 d=Path(d);b=binding(result);rows=json.loads((d/'frame_manifest.json').read_text())
 if not rows or not math.floor(result['duration'])<=len(rows)<=math.ceil(result['duration'])+1:raise ValueError('Color review frame coverage incomplete')
 folder=d/'official_color_review';folder.mkdir(exist_ok=True)
 ident={'revision':REVISION,'video_sha256':result['sha256'],'frame_manifest_sha256':digest(d/'frame_manifest.json'),'binding_sha256':digest(result['visual_product_binding'])};freeze(folder/'identity.json',ident)
 proof=[]
 for offset in range(0,len(rows),10):
  chunk=rows[offset:offset+10];media=images(chunk)
  prompt='''只看图片，独立审核实际导出的商品切片，不听音频，不转写，不编造屏幕外事实。按给定id逐帧判断商品是否可见、款式/结构是否匹配、空镜或不确定。
业务事实：用户已确认该条素材中这件服装的商品链接官方配色名，见official_color_binding。它是商品命名而非屏幕RGB分类。蓝绿色/青色观感与官方“蓝色”名称之间，不能仅凭主观色相命名差异认定换商品；应依据可见面料、领型、拉链、标识和服装结构判断同款连续性。仍必须检查实际画面，不得凭用户确认假设每帧都有商品；不同款式/不同主体/不相符的结构必须拒绝，证据不足填uncertain。手持随衣标签、面料特写可作为产品演示，但不能凭不可读的标签编造认证或属性。
不要继承之前视觉节点的颜色结论。本轮只依据实际图像和明确的官方名称事实；理由描述真正看得见的证据。产品可见且匹配的比例仍须达到80%，空镜不超过15%，任何uncertain均不能通过。
'''+json.dumps({'official_color_binding':b,'transcript_for_product_identification_only':result['reference'],'frame_ids':[r['id'] for r in chunk]},ensure_ascii=False)
  response=call(folder,f'frames_{offset:03d}',prompt,None,VISUAL,'你是独立商品画面审核节点。只看图像，使用明确绑定的官方商品命名，不把商品命名当RGB类别。不得猜测不可见内容。只输出JSON。',check,images=media,tokens=5000,recovery=True)
  if verify_call(folder,f'frames_{offset:03d}',media)!=response:raise ValueError('Color review model identity missing')
  from .visual_coverage_recovery import complete
  proof+=complete(folder,f'frames_{offset:03d}',chunk,response,result['reference'],check,product_context=b)
 passed=validate_frames(rows,proof);record={**ident,'frames':proof,'status':'accepted' if passed else 'needs_reconciliation' if any(f.get('uncertain') is not False for f in proof) else 'rejected','pass':passed,'audio_inputs':0,'evidence':str(folder/'review.json')};atomic_json(folder/'review.json',record);return record

def verify(result,d,manifest):
 from .sentence_production import verify_call
 d=Path(d);b=binding(result);folder=d/'official_color_review';ident={'revision':REVISION,'video_sha256':result['sha256'],'frame_manifest_sha256':digest(d/'frame_manifest.json'),'binding_sha256':digest(result['visual_product_binding'])}
 if json.loads((folder/'identity.json').read_text())!=ident:raise ValueError('Official color review binding changed')
 proof=[]
 from .visual_coverage_recovery import complete
 for offset in range(0,len(manifest),10):
  chunk=manifest[offset:offset+10];base=verify_call(folder,f'frames_{offset:03d}',images(chunk))
  proof+=complete(folder,f'frames_{offset:03d}',chunk,base,result['reference'],None,product_context=b)
 record=json.loads((folder/'review.json').read_text())
 if any(record.get(k)!=v for k,v in ident.items()) or record['frames']!=proof or record['status']!='accepted' or record['pass'] is not True or not validate_frames(manifest,proof):raise ValueError('Official color review not accepted')
 return True
