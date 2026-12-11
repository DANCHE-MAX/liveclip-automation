"""Versioned content standard shared by new selection and text-review nodes.

Legacy frozen requests retain their original derivation. This policy never edits
ASR text or a model receipt, and only proves a small, explicit equivalence class.
"""
import copy,json,re
from pathlib import Path
from .doubao_audio import atomic_json
from .sentence_pause import normalize,content_flags
VERSION='candidate_content_v3'
LENIENT='candidate_content_v4'
RECOVERY='candidate_content_recovery_v5'
RECOVERY_V6='candidate_content_recovery_v6'
STABLE='candidate_content_v7'
SUPPORTED=(VERSION,LENIENT,RECOVERY,RECOVERY_V6,STABLE)
RECOVERY_CATEGORIES=('purchase_guidance','returns_service')
RULES='''统一商品片段口径 candidate_content_v3：每段必须是同一商品、完整开头与结论、至少两个不同的具体商品事实。优先15–20秒，最长30秒；宁可不选，不用重复夸赞凑时长。展示引导可以保留，但不能计作商品事实；两项属性可以在同一句，不能重复引用同一属性计数。过滤重复催单、无关闲聊、物流、价格优惠、断码与时效促销；“主播真不是吹牛”“还不想花钱变帅”和明星名单不能作为商品事实。不因“这件/它”、缺商品名或缺外部商品资料拒绝片段，商品事实须有本片段实际原话。首尾缺损必须指明缺失内容。ASR比较仅表示两次转写语义是否一致，不表示与其他商品作对比；标点和有限口语指示词差异不算属性改变。否定、数量、尺码和真实商品属性变化仍须核对，不能靠高相似度放行。'''
LENIENT_RULES="""统一宽松商品片段口径 candidate_content_v4：优先少错杀。片段有可定位的商品相关内容、基本可独立理解就保留为候选；一个具体卖点、款式/尺码/人群指导或清楚的购买说明即可，不要求两类事实。不必表现力强或始终看镜头。少量闲聊、优惠、价格、库存、感谢、下单和口语只记录软问题，不机械过滤整段；纯无关聊天且找不到商品内容不能冒充可用。首尾真正切断主体意思时指出缺少哪部分，进入修剪/核对；这件/它、口语或尾部小残句不影响已完成主体时只建议优化。转写轻微差异不因字面不同拒绝；关键数字、否定、实质含义无法确认时保留待核对，不猜改、不补零。引用必须定位到真实原文，缺证据仍保留未知。模型只给事实和问题证据，程序计算。正式媒体身份、时长、重叠、声画验收仍须完成；人工明确拒绝的既有片段不自动翻案。此口径优先于通用提示中的两事实、禁止促销等旧内容要求。"""

def rules(version):
 if version==STABLE:return rules(RECOVERY_V6)+'\n正式生产口径 candidate_content_v7：沿用已验证宽松证据标准；软问题只排序，不以主观总分推翻硬性证据或人工否决。'
 if version==RECOVERY_V6:return rules(RECOVERY)+'\n受控修复v6：整段主体已完整时，仅缺啊/呀/呢/吧/哦/哈等语气词作软提示，不得伪报缺少谓语；好吧/行等开场应答和而等连接词不改变商品事实。数值、否定、退换条件或真实主句缺损仍保持硬约束。'
 if version==RECOVERY:return LENIENT_RULES+'\n受控修复 candidate_content_recovery_v5：颜色、尺码、穿搭选择、明确的购买或退换货说明同样是可定位内容，分别可标为原类别、purchase_guidance、returns_service。重复同一句证据只计一次，不重复凑事实。关键数值、否定、退换条件含义不一致仍待核对；少一个语气词或助词不自动意味着商品事实变化。只引用本片实际文字，不补属性。'
 if version==LENIENT:return LENIENT_RULES
 if version==VERSION:return RULES
 raise ValueError('Unknown content policy')

def active_version(folder):
 p=Path(__file__).resolve().parents[1]/'config/candidate_content_policy.json'
 if Path(folder).resolve().is_relative_to(p.parents[1]) and p.exists():
  version=json.loads(p.read_text()).get('version')
  if version not in SUPPORTED:raise ValueError('Unsupported active content policy')
  return version
 return VERSION

# Only unambiguous sales/chatter fragments; never match a generic price/color/link word.
BANNED=('主播真不是吹牛','还不想花钱变帅','今天最后一天','聊两句物流','现在这个价','现在这价','感谢下单','凑单退款','断码清仓','仅限今天')

def content_issues(text):
 norm=normalize(text)
 return list(dict.fromkeys([*content_flags(text),*(p for p in BANNED if normalize(p) in norm)]))

def protected_tokens(value):
 # Preserve complete numeric/operator runs, including .5, 1.5, percentages,
 # ranges, scientific notation, fractions and signs. Never strip punctuation
 # out of a number before comparing it. Chinese quantity words are protected
 # where they carry an explicit unit, not ordinary phrases like 一定.
 numbers=re.findall(r'[+＋−-]?(?:\d*[.．]\d+|\d+)(?:[eE][+＋−-]?\d+)?[%％]?',value)
 operators=re.findall(r'[+＋−–—±%％/／~～×÷=<>≤≥≠⁻⁺-]',value)
 quantities=re.findall(r'[一二三四五六七八九十百千万零〇两]+(?=[个件层重码寸米毫米厘米度斤号]|[aA]?级)',value)
 return numbers+operators+quantities

def comparison_proof(reference,actual):
 a,b=normalize(reference),normalize(actual)
 if not a or not b or protected_tokens(reference)!=protected_tokens(actual):return None
 method='normalized_identical'
 if a!=b:
  # Anchored demonstrative before an explicit product noun. Do not strip 个 globally.
  canonical=lambda s:re.sub(r'这个(?=面料|款式|衣服|版型|颜色|价)', '这',s)
  if canonical(a)!=canonical(b):return None
  method='demonstrative_before_product_noun'
 from .evidence_text_review import fingerprint
 return {'policy':VERSION,'relation':'equivalent','method':method,
         'reference_sha256':fingerprint(reference),'actual_sha256':fingerprint(actual)}

def derive(reference,actual,evidence,*,policy=VERSION):
 if policy==STABLE:
  value=derive_recovery(reference,actual,evidence,policy=RECOVERY_V6)
  for role in ('audit','critic'):
   value[role]['candidate_policy']=STABLE
   if 'comparison_proof' in value[role]:value[role]['comparison_proof']['policy']=STABLE
  return value
 if policy==RECOVERY_V6:return derive_recovery(reference,actual,evidence,policy=RECOVERY_V6)
 if policy==RECOVERY:return derive_recovery(reference,actual,evidence)
 if policy==LENIENT:return derive_lenient(reference,actual,evidence)
 if policy!=VERSION:raise ValueError("Unknown content policy")
 from .evidence_text_review import derive as legacy
 canonical=copy.deepcopy(evidence);proof=comparison_proof(reference,actual)
 if proof:
  canonical['comparison']={'relation':'equivalent','reference_quote':reference,'actual_quote':actual,'reason':'程序核验：'+proof['method']}
 numeric_change=protected_tokens(reference)!=protected_tokens(actual)
 if numeric_change and normalize(reference)==normalize(actual):
  # Legacy punctuation normalization cannot distinguish 1.5 from 15.
  canonical['comparison']={'relation':'equivalent','reference_quote':reference,'actual_quote':actual,'reason':'交给独立数值词法门核对'}
 value=legacy(reference,actual,canonical)
 if numeric_change:
  if value['gate']['status']!='rejected':value['gate']['status']='needs_reconciliation'
  value['gate']['reasons'].append('数值/符号词法变化，需核对实际音频，不能用标点归一化放行')
  value['audit']['comparison']='uncertain'
 flags=list(dict.fromkeys(content_issues(reference)+content_issues(actual)))
 if flags:
  value['gate']['status']='rejected';value['gate']['reasons']+=['包含明确闲聊或促销原话：'+x for x in flags]
 for role in ('audit','critic'):
  value[role]['program_gate']=copy.deepcopy(value['gate'])
  value[role]['decision']={'accepted':'pass','rejected':'reject','needs_reconciliation':'uncertain'}[value['gate']['status']]
  value[role]['candidate_policy']=VERSION
  if proof:value[role]['comparison_proof']=proof
 if flags:value['audit']['content']='filler_or_promotion'
 return value

def bind(folder,role,prior_patterns):
 """Opt in only before the first submitted request of a role; freeze thereafter."""
 folder=Path(folder);marker=folder/(role+'_candidate_policy.json')
 if marker.exists():
  version=json.loads(marker.read_text()).get('version')
  if version not in SUPPORTED:raise ValueError('Candidate policy changed')
  return version
 if any(list(folder.glob(pattern)) for pattern in prior_patterns):return None
 version=active_version(folder);atomic_json(marker,{'version':version});return version


def filter_selected(selected,*,policy=VERSION):
 if policy in (LENIENT,RECOVERY,RECOVERY_V6,STABLE):return list(selected),[]
 if policy!=VERSION:raise ValueError("Unknown selection policy")
 """Deterministic pre-admission of clear banned phrases, before paid clip ASR."""
 kept=[];excluded=[]
 for row in selected:
  flags=content_issues(row['reference'])
  if flags:excluded.append({'window_id':row['id'],'quote':row['reference'],'reasons':flags})
  else:kept.append(row)
 return kept,excluded


def derive_lenient(reference,actual,evidence,*,categories=None):
 from .evidence_text_review import derive as validate_evidence
 canonical=copy.deepcopy(evidence);proof=comparison_proof(reference,actual)
 if proof:canonical['comparison']={'relation':'equivalent','reference_quote':reference,'actual_quote':actual,'reason':'程序核验：'+proof['method']}
 if protected_tokens(reference)!=protected_tokens(actual) and normalize(reference)==normalize(actual):canonical['comparison']={'relation':'equivalent','reference_quote':reference,'actual_quote':actual,'reason':'数值另行核对'}
 value=validate_evidence(reference,actual,canonical,categories=categories);kinds={x['kind'] for x in canonical['issues']};facts=value['audit']['program_fact_groups']
 issues=[x['reason']+'：'+x['quote'] for x in canonical['issues'] if x['kind'] in ('opening_incomplete','ending_incomplete','mixed_product','uncertain')]
 numeric=protected_tokens(reference)!=protected_tokens(actual);relation=canonical['comparison']['relation']
 if kinds&{'opening_incomplete','ending_incomplete','mixed_product'}:status='rejected'
 elif not facts or 'uncertain' in kinds or relation!='equivalent' or numeric:status='needs_reconciliation'
 else:status='accepted'
 if not facts:issues.append('商品内容证据不足，保留待核对，不当作已确认无商品')
 if numeric or relation!='equivalent':issues.append('关键转写差异需核对，不按文字相似度直接放行')
 warnings=[x['reason']+'：'+x['quote'] for x in canonical['issues'] if x['kind'] in ('chatter','promotion')]+content_issues(actual)
 gate={'status':status,'reasons':list(dict.fromkeys(issues))}
 for role in ('audit','critic'):
  value[role]['candidate_policy']=LENIENT;value[role]['soft_warnings']=list(dict.fromkeys(warnings));value[role]['program_gate']=copy.deepcopy(gate);value[role]['decision']={'accepted':'pass','rejected':'reject','needs_reconciliation':'uncertain'}[status]
  if proof:value[role]['comparison_proof']={**proof,'policy':LENIENT}
 value['audit']['content']='product_only' # Soft sales/chatter does not invalidate the product facts.
 value['audit']['information_score']=4 if facts else 2
 value['audit']['reason']='宽松口径：'+('; '.join(gate['reasons']) if gate['reasons'] else '商品内容已定位，软问题只用于排序')
 if numeric:value['audit']['comparison']='uncertain'
 value['gate']=gate;return value

def comparison_proof_recovery(reference,actual):
 proof=comparison_proof(reference,actual)
 if proof:return {**proof,'policy':RECOVERY}
 if protected_tokens(reference)!=protected_tokens(actual):return None
 def canonical(s):
  s=normalize(s)
  s=re.sub(r'你看啊$', '你看',s)
  s=s.replace('给你做的是','给你做是')
  s=re.sub(r'然后(?:的话|说)(?=您)', '然后',s)
  s=re.sub(r'感谢老板(?:下单|现在)(?=我们)', '感谢老板',s)
  return s
 if not canonical(reference) or canonical(reference)!=canonical(actual):return None
 from .evidence_text_review import fingerprint
 return {'policy':RECOVERY,'relation':'equivalent','method':'bounded_oral_particle_equivalence_v1',
         'reference_sha256':fingerprint(reference),'actual_sha256':fingerprint(actual)}

def derive_recovery(reference,actual,evidence,*,policy=RECOVERY):
 from .evidence_text_review import CATEGORIES,quoted_span
 from .sentence_pause import fact_units
 canonical=copy.deepcopy(evidence);kept=[];seen=set();removed=[]
 unit_rows=fact_units(actual);known={u['id'] for u in unit_rows};allowed=[*CATEGORIES,*RECOVERY_CATEGORIES]
 for n,fact in enumerate(canonical['facts']):
  ids=fact.get('evidence_ids');quote=fact.get('quote')
  if (not isinstance(ids,list) or not ids or len(ids)!=len(set(ids)) or not set(ids)<=known
      or fact.get('category') not in allowed or not isinstance(quote,str)
      or not quoted_span(actual,unit_rows,ids,quote)):
   raise ValueError('Invalid recovery fact evidence')
  key=normalize(quote)
  if key in seen:removed.append(n);continue
  seen.add(key);kept.append(fact)
 canonical['facts']=kept
 proof=comparison_proof_recovery_v6(reference,actual) if policy==RECOVERY_V6 else comparison_proof_recovery(reference,actual)
 downgraded=[]
 if policy==RECOVERY_V6 and proof:
  for n,issue in enumerate(canonical['issues']):
   missing=normalize(issue.get('missing_part',''))
   if issue['kind'] in ('opening_incomplete','ending_incomplete') and re.fullmatch(r'(?:句末的?)?(?:叹词|语气词)[啊呀呢吧哦哈]',missing):
    issue['kind']='chatter';issue['reason']='仅语气词差异，保留为软提示：'+issue['reason'];downgraded.append(n)
 if proof:canonical['comparison']={'relation':'equivalent','reference_quote':reference,'actual_quote':actual,'reason':'程序核验：'+proof['method']}
 value=derive_lenient(reference,actual,canonical,categories=allowed)
 for role in ('audit','critic'):
  value[role]['candidate_policy']=policy
  value[role]['deduplicated_fact_indices']=removed
  if proof:value[role]['comparison_proof']=proof
  if policy==RECOVERY_V6:value[role]['downgraded_particle_issue_indices']=downgraded
 return value

def comparison_proof_recovery_v6(reference,actual):
 proof=comparison_proof_recovery(reference,actual)
 if proof:return {**proof,'policy':RECOVERY_V6}
 if protected_tokens(reference)!=protected_tokens(actual):return None
 def canonical(s):
  s=normalize(s)
  s=re.sub(r'^(?:好吧那|好吧|行)(?=我们快下班)', '行',s)
  s=re.sub(r'而(?=那个蓝色)', '',s)
  return s
 if not canonical(reference) or canonical(reference)!=canonical(actual):return None
 from .evidence_text_review import fingerprint
 return {'policy':RECOVERY_V6,'relation':'equivalent','method':'bounded_opening_connective_equivalence_v1','reference_sha256':fingerprint(reference),'actual_sha256':fingerprint(actual)}
