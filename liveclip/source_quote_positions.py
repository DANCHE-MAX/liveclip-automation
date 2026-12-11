"""Models select positions; only deterministic code creates evidence quotations."""
import hashlib
import copy
import json
from pathlib import Path

from .doubao_audio import atomic_json
from .sentence_pause import enum, fact_units, normalize, obj, text

VERSION = 'source_quote_positions_v2'
SPAN = obj({'unit_id': text(), 'start': {'type': ['integer', 'null']},
            'end': {'type': ['integer', 'null']}})
SPANS = {'type': 'array', 'items': SPAN, 'minItems': 1}
CATEGORIES = ['fabric_texture', 'layer_structure', 'thermal_heating', 'antibacterial',
              'antistatic', 'fit_cut', 'size_fit', 'wearing_scene', 'season_weather',
              'care', 'color', 'craft']
KINDS = ['opening_incomplete', 'ending_incomplete', 'chatter', 'promotion',
         'mixed_product', 'uncertain']
FACT = obj({'category': enum(CATEGORIES), 'spans': SPANS})
ISSUE = obj({'kind': enum(KINDS), 'spans': SPANS, 'reason': text(), 'missing_part': text()})
BASE = {'facts': {'type': 'array', 'items': FACT},
        'issues': {'type': 'array', 'items': ISSUE}}
COMPARISON = obj({'relation': enum(['equivalent', 'material_change', 'uncertain']),
                  'reference_span': {'anyOf': [SPAN, {'type': 'null'}]},
                  'actual_span': {'anyOf': [SPAN, {'type': 'null'}]}, 'reason': text()})
SCHEMA = obj({**BASE, 'comparison': COMPARISON})
WINDOW_SCHEMA = obj({'checks': {'type': 'array', 'items': obj({
    'window_id': text(), 'product': text(), **BASE})}})
RULES = '''只返回原文位置，不输出引文quote、转写、decision或分数。
spans每项为unit_id、start、end：整单元取start=null,end=null；局部取从0开始的字符范围[start,end)，不计标点外的另行文字，不改字。
同一单元含不同属性时可用不同字符范围；不同单元分别返回spans，程序逐项提取，不把非连续原文拼成一句。
事实按真实属性分类，同类别重复只算一类；展示引导不是事实。列出所有真实缺损、闲聊、价格促销、跨商品与不确定问题，不为通过而漏报。
首尾不完整须说明missing_part，不能仅因这件/它或未报商品名判缺损。事实与问题只能引用给定F编号。
两次转写比较只返回relation及位置：reference_span用REFERENCE，actual_span用ACTUAL；null表示未引用。文字不同时必须给双方对应范围，可用null/null边界选择各自整段。
独立复核须重新检查原文，不继承首审结论。所有语义与声画、导出门槛保持不变。'''


def fingerprint(value):
    data = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(data.encode()).hexdigest()


def units(value):
    rows = []
    for row in fact_units(value):
        offset = value[row['text_start']:row['text_end']].index(row['text'])
        start = row['text_start'] + offset
        rows.append({**row, 'text_start': start, 'text_end': start + len(row['text']),
                     'length': len(row['text']),
                     'characters': {str(i): c for i, c in enumerate(row['text'])}})
    return rows


def payload(reference, actual, role):
    return {'contract': VERSION, 'reference': reference, 'actual': actual,
            'fact_units': units(actual), 'role': role}


def model_units(actual):
    # Global offsets belong in audit receipts, not in a local-offset model task.
    return [{k: v for k, v in row.items() if k not in ('text_start', 'text_end')}
            for row in units(actual)]


def compact_payload(reference, actual, role):
    return {'contract': VERSION, 'input_layout': 'unit_local_offsets_v1',
            'reference': reference, 'actual': actual, 'role': role,
            'fact_units': model_units(actual),
            'comparison_units': {'REFERENCE': {'text': reference, 'length': len(reference)},
                                 'ACTUAL': {'text': actual, 'length': len(actual)}}}


def request_schema(actual,policy=None):
    schema = copy.deepcopy(SCHEMA)
    from .candidate_policy import RECOVERY,RECOVERY_V6,STABLE,RECOVERY_CATEGORIES
    if policy in (RECOVERY,RECOVERY_V6,STABLE):
        schema['properties']['facts']['items']['properties']['category']=enum([*CATEGORIES,*RECOVERY_CATEGORIES])
    ids = [u['id'] for u in units(actual)]
    if ids:
        for kind in ('facts', 'issues'):
            span = copy.deepcopy(SPAN)
            span['properties']['unit_id'] = enum(ids)
            schema['properties'][kind]['items']['properties']['spans']['items'] = span
    for side, unit_id in [('reference_span', 'REFERENCE'), ('actual_span', 'ACTUAL')]:
        span = copy.deepcopy(SPAN)
        span['properties']['unit_id'] = enum([unit_id])
        schema['properties']['comparison']['properties'][side] = {'anyOf': [span, {'type': 'null'}]}
    return schema


def bound_request(folder, label, reference, actual, role, previous):
    path = folder / (label + '_input.json')
    if path.exists():
        frozen = json.loads(path.read_text())
        bound = json.loads(frozen['prompt'].split('\nSOURCE_POSITIONS_JSON\n', 1)[1])
        if bound not in (payload(reference, actual, role), compact_payload(reference, actual, role)):
            raise ValueError('Frozen position request text binding changed')
        return frozen['prompt'], frozen['schema']
    from .product_identity_routing import TEXT_RULE
    from .candidate_policy import bind, rules
    policy = bind(folder,role,[role+'_source_positions_v2_*_input.json',role+'_evidence_v1_*_input.json'])
    prompt = RULES + TEXT_RULE + '\n优先只选编号：整单元使用start=null,end=null。只有截取单元内局部属性才用局部字符编号；严禁把全文位置当作单元内位置。比较双方只能用REFERENCE和ACTUAL编号。'
    if policy:prompt += '\n'+rules(policy)
    if previous:
        prompt += '\n上一轮仅位置校验失败：' + previous
    diagnostics=folder/'recovery_diagnostics.json'
    if diagnostics.exists():
        prompt+='\n程序诊断信息，仅用于核实已有证据中的矛盾，不继承通过/拒绝结论。独立核查实际原文；末尾仅少语气词啊不等于缺少主体或谓语，完整主体之后的短展示语气可作软提示。诊断：'+diagnostics.read_text()
    prompt += '\nSOURCE_POSITIONS_JSON\n' + json.dumps(compact_payload(reference, actual, role), ensure_ascii=False)
    return prompt, request_schema(actual,policy)


def selected(source, rows, selector, origin):
    if not isinstance(selector, dict) or set(selector) != {'unit_id', 'start', 'end'}:
        raise ValueError('Position selector must contain only unit_id/start/end')
    lookup = {row['id']: row for row in rows}
    if not isinstance(selector['unit_id'], str) or selector['unit_id'] not in lookup:
        raise ValueError('Unknown source unit ID')
    row = lookup[selector['unit_id']]
    start, end = selector['start'], selector['end']
    if start is None and end is None:
        start, end = 0, len(row['text'])
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(row['text']):
        raise ValueError('Invalid source character range')
    absolute_start, absolute_end = row['text_start'] + start, row['text_start'] + end
    quote = source[absolute_start:absolute_end]
    if quote != row['text'][start:end] or not normalize(quote):
        raise ValueError('Source range has no exact meaningful text')
    return {'origin': origin, 'unit_id': row['id'], 'start': start, 'end': end,
            'source_start': absolute_start, 'source_end': absolute_end, 'quote': quote}


def extract(reference, actual, raw):
    if not isinstance(raw, dict) or set(raw) != {'facts', 'issues', 'comparison'}:
        raise ValueError('Position response may contain only facts/issues/comparison')
    canonical = {'facts': [], 'issues': [], 'comparison': {}}
    extracts = []
    rows = units(actual)
    for kind, fields in [('facts', {'category', 'spans'}),
                         ('issues', {'kind', 'spans', 'reason', 'missing_part'})]:
        if not isinstance(raw[kind], list):
            raise ValueError('Missing position evidence arrays')
        for index, item in enumerate(raw[kind]):
            if not isinstance(item, dict) or set(item) != fields:
                raise ValueError('Evidence must use positions without model-written quotes')
            if not isinstance(item['spans'], list) or not item['spans']:
                raise ValueError('Evidence positions missing')
            for number, selector in enumerate(item['spans']):
                span = selected(actual, rows, selector, 'actual')
                extracts.append({**span, 'kind': kind, 'item': index, 'span': number})
                canonical[kind].append({**{k: v for k, v in item.items() if k != 'spans'},
                                        'evidence_ids': [span['unit_id']], 'quote': span['quote']})
    comparison = raw['comparison']
    if not isinstance(comparison, dict) or set(comparison) != {
            'relation', 'reference_span', 'actual_span', 'reason'}:
        raise ValueError('ASR comparison must use source positions')
    canonical['comparison'] = {'relation': comparison['relation'], 'reason': comparison['reason']}
    for origin, source, unit_id in [('reference', reference, 'REFERENCE'), ('actual', actual, 'ACTUAL')]:
        selector = comparison[origin + '_span']
        quote = ''
        if selector is not None:
            span = selected(source, [{'id': unit_id, 'text': source, 'text_start': 0}], selector, origin)
            extracts.append({**span, 'kind': 'comparison'})
            quote = span['quote']
        canonical['comparison'][origin + '_quote'] = quote
    receipt = {'contract': VERSION, 'reference_sha256': fingerprint(reference),
               'actual_sha256': fingerprint(actual), 'model_response_sha256': fingerprint(raw),
               'extracts': extracts, 'canonical_evidence': canonical}
    return canonical, receipt


def use_positions(folder, role):
    folder = Path(folder)
    marker = folder / (role + '_source_positions.json')
    if marker.exists():
        if json.loads(marker.read_text()) != {'version': VERSION}:
            raise ValueError('Frozen source-position policy changed')
        return True
    pattern = 'window_checks_*_input.json' if role == 'window' else role + '_evidence_v1_*_input.json'
    if list(folder.glob(pattern)):
        return False
    atomic_json(marker, {'version': VERSION})
    return True


def save_derived(folder, reference, actual, role, node, raw, *, migration=None, explicit_retry=None, replayed_evidence=None):
    from .evidence_text_review import VERSION as LEGACY_VERSION, derive
    canonical, receipt = extract(reference, actual, raw)
    policy = derivation_policy(folder,role)
    if policy:
        from .candidate_policy import derive
    value = {**derive_for_policy(reference, actual, canonical,policy)[role], 'program_quote_contract': VERSION}
    target = 'audit_enums' if role == 'audit' else 'independent_text_review_v2'
    receipt['node'] = node
    meta = {'version': LEGACY_VERSION, 'quote_contract': VERSION, 'node': node,
            'reference': reference, 'actual': actual, 'role': role}
    if policy:meta['candidate_policy'] = policy
    if migration is not None:
        meta['legacy_adaptation'] = migration
    if explicit_retry is not None:
        meta['explicit_retry'] = explicit_retry
    if replayed_evidence is not None:
        meta['replayed_evidence'] = replayed_evidence
    for suffix, data in [('_source_quotes.json', receipt), ('_derived.json', meta), ('.json', value)]:
        path = folder / (target + suffix)
        if path.exists():
            if json.loads(path.read_text()) != data:
                raise ValueError('Frozen program-extracted evidence changed')
        else:
            atomic_json(path, data)
    return value


def run(folder, reference, actual, role, check, seed):
    from .selection_json_repair import confirmed_invalid_json
    folder = Path(folder)
    target='audit_enums' if role=='audit' else 'independent_text_review_v2'
    meta_path=folder/(target+'_derived.json')
    if meta_path.exists() and json.loads(meta_path.read_text()).get('replayed_evidence'):
        from .sentence_production import verify_call
        meta=json.loads(meta_path.read_text())
        if meta.get('reference')!=reference or meta.get('actual')!=actual or meta.get('role')!=role:
            raise ValueError('Replayed evidence text changed')
        return verify_call(folder,target)
    previous = None
    for number in (1, 2):
        label = f'{role}_source_positions_v2_{number:02d}'
        prompt, schema = bound_request(folder, label, reference, actual, role, previous)
        failure = None
        try:
            raw = seed(folder, label, prompt, schema, check)
        except RuntimeError as error:
            if not confirmed_invalid_json(folder, label, error):
                raise
            failure = error
        else:
            # Seed/provenance errors propagate. Only a completed response's
            # position/shape validation can spend the bounded correction slot.
            try:
                canonical, receipt = extract(reference, actual, raw)
                from .evidence_text_review import derive
                if derivation_policy(folder,role):
                    from .candidate_policy import derive
                derive_for_policy(reference, actual, canonical,derivation_policy(folder,role))
            except ValueError as error:
                failure = error
            else:
                return save_derived(folder, reference, actual, role, label, raw)
        previous = str(failure)
        atomic_json(folder / (label + '_validation_error.json'), {'error': previous})
        if number == 2:
            raise ValueError('Source-position corrections exhausted: ' + previous) from failure


def verify(folder, target, meta, verify_node):
    from .evidence_text_review import derive, VERSION as LEGACY_VERSION
    folder = Path(folder)
    role = {'audit_enums': 'audit', 'independent_text_review_v2': 'critic'}.get(target)
    if role not in ('audit', 'critic') or role != meta.get('role') or meta.get('quote_contract') != VERSION or meta.get('version') != LEGACY_VERSION:
        raise ValueError('Source-position derivation identity changed')
    node = meta['node']
    if meta.get('replayed_evidence') is not None:
        from .evidence_replay import verify as verify_replay
        raw,inp=verify_replay(folder,meta['reference'],meta['actual'],role,meta)
    elif meta.get('legacy_adaptation') is not None:
        from .source_quote_adaptation import verify as verify_adaptation
        raw = verify_adaptation(folder, meta['reference'], meta['actual'], role, verify_node, meta)
    else:
        if meta.get('explicit_retry') is not None:
            from .source_quote_retry_once import verify_authorization
            verify_authorization(folder, meta['reference'], meta['actual'], role, meta)
        elif node not in [f'{role}_source_positions_v2_{n:02d}' for n in (1, 2)]:
            raise ValueError('Source-position node identity changed')
        inp = json.loads((folder / (node + '_input.json')).read_text())
        bound = json.loads(inp['prompt'].split('\nSOURCE_POSITIONS_JSON\n', 1)[1])
        if bound not in (payload(meta['reference'], meta['actual'], role),
                         compact_payload(meta['reference'], meta['actual'], role)):
            raise ValueError('Position source binding changed')
        raw = verify_node(folder, node)
    canonical, receipt = extract(meta['reference'], meta['actual'], raw)
    receipt['node'] = node
    if receipt != json.loads((folder / (target + '_source_quotes.json')).read_text()):
        raise ValueError('Program-extracted quotation receipt changed')
    if meta.get('candidate_policy'):
        if meta['candidate_policy']!=derivation_policy(folder,role):raise ValueError('Candidate derivation policy changed')
        from .candidate_policy import rules
        if not meta.get('replayed_evidence') and rules(meta['candidate_policy']) not in inp['prompt']:raise ValueError('Content policy missing from frozen request')
    value = {**derive_for_policy(meta['reference'], meta['actual'], canonical,meta.get('candidate_policy'))[role], 'program_quote_contract': VERSION}
    if value != json.loads((folder / (target + '.json')).read_text()):
        raise ValueError('Program-derived verdict changed')
    return value


def authorize_adaptation(folder, reference, actual, role, node, authorization, verify_node):
    from .source_quote_adaptation import authorize
    return authorize(folder, reference, actual, role, node, authorization, verify_node)


def derivation_policy(folder,role):
    from .candidate_policy import SUPPORTED
    path=Path(folder)/(role+'_candidate_policy.json')
    if not path.exists():return None
    version=json.loads(path.read_text()).get('version')
    if version not in SUPPORTED:raise ValueError('Candidate policy changed')
    return version

def derive_for_policy(reference,actual,canonical,policy):
    if policy:
        from .candidate_policy import derive
        return derive(reference,actual,canonical,policy=policy)
    from .evidence_text_review import derive
    return derive(reference,actual,canonical)
