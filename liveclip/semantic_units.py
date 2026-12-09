"""Opt-in full-utterance selection and deterministic consistency checks."""
import json,re
POLICY='grounded_units_v5'
def norm(text):return re.sub(r'[^\w\u4e00-\u9fff]','',text).lower()
def active(identity):return identity.get('semantic_policy') in ('grounded_units_v2','grounded_units_v3','grounded_units_v4',POLICY)

def annotate(words,segments):
    result=[]
    for w in words:
        matches=[i for i,s in enumerate(segments) if s['start']-.001<=w['start'] and w['end']<=s['end']+.001]
        if len(matches)!=1:raise ValueError('Word lacks unique ASR utterance boundary')
        result.append({**w,'unit':matches[0]})
    return result

def units(words):
    rows={}
    for w in words:
        row=rows.setdefault(w['unit'],{'unit':w['unit'],'first_id':w['id'],'last_id':w['id'],'start':w['start'],'end':w['end'],'text':''})
        row.update(last_id=w['id'],end=w['end']);row['text']+=w['word']
    return list(rows.values())

PROMPT='''从整段直播识别内容中找最多2个完整、独立、有具体商品信息的讲解单元。先理解完整原话再选择范围，不能挑卖点关键词或一句话里的几个词。每个unit只是语音短语，不代表完整句；必须合并必要相邻短语，保留条件/主语、列举、谓语及结论。例：“十度以上的话 / 把它当外套 / 里面搭长袖 / 背心 / Polo T恤都行”必须整体选择；不能只选“外套里面搭长袖背心”。不能仅选“显白”“容易显胖”等片语。不能把两个话题拼接。不选促销闲聊。原文可能有识别错字，不准改写；quote必须逐字拼接first_unit至last_unit的全部text。开头与结尾不能依赖窗口外缺失内容；完整意思超过30秒则放弃，不缩成片语。具体商品事实和语义完整必须同时成立。最多2段但允许0段，不凑数。'''
SCHEMA={'type':'object','properties':{'clips':{'type':'array','items':{'type':'object','properties':{'first_unit':{'type':'integer'},'last_unit':{'type':'integer'},'quote':{'type':'string'},'reason':{'type':'string'},'opening_complete':{'type':'boolean'},'ending_complete':{'type':'boolean'},'specific_fact':{'type':'boolean'}},'required':['first_unit','last_unit','quote','reason','opening_complete','ending_complete','specific_fact'],'additionalProperties':False}}},'required':['clips'],'additionalProperties':False}
def prompt(words):return PROMPT+'\n'+json.dumps(units(words),ensure_ascii=False)
def resolve(choice,words,duration):
    if any(choice.get(k) is not True for k in ('opening_complete','ending_complete','specific_fact')):raise ValueError('Incomplete meaningful unit')
    rows=units(words);ids=[r['unit'] for r in rows];a=choice.get('first_unit');b=choice.get('last_unit')
    if type(a)!=int or type(b)!=int or a not in ids or b not in ids or a>b:raise ValueError('Invalid utterance IDs')
    selected=[r for r in rows if a<=r['unit']<=b];text=''.join(r['text'] for r in selected)
    if norm(choice.get('quote',''))!=norm(text):raise ValueError('Selection quote omits or invents source words')
    start,end=selected[0]['start'],selected[-1]['end']
    if not 0<=start<end<=duration or end-start>30:raise ValueError('Complete unit exceeds bounds')
    if not choice.get('reason','').strip():raise ValueError('Missing unit explanation')
    return {**choice,'first_id':selected[0]['first_id'],'last_id':selected[-1]['last_id'],'start':start,'end':end,'text':text,'semantic_complete':True,'timing_method':POLICY,'first_words':selected[0]['text'],'last_words':selected[-1]['text']}

def check_consistency(decision,transcript):
    fields=('opening_complete','ending_complete','requires_previous','next_completes_required_structure')
    if any(type(decision.get(k)) is not bool for k in (*fields,'complete')):raise ValueError('Missing structured judgment')
    expected=decision['opening_complete'] and decision['ending_complete'] and not decision['requires_previous'] and not decision['next_completes_required_structure']
    if expected!=decision['complete']:raise ValueError('contradictory semantic judgment')
    text=norm(transcript)
    for key,head in (('start_evidence',True),('end_evidence',False)):
        quote=norm(decision.get(key,''))
        if not quote or not (text.startswith(quote) if head else text.endswith(quote)):raise ValueError('Context evidence not anchored to actual candidate '+key)

def whole_word_bounds(choice,words,c,duration):
    ids={w['id']:w for w in words};a=choice.get('first_id');b=choice.get('last_id')
    if type(a)!=int or type(b)!=int or a not in ids or b not in ids or a>b:raise ValueError('Invalid repair IDs')
    lo,hi=ids[a]['unit'],ids[b]['unit'];selected=[w for w in words if lo<=w['unit']<=hi]
    start=min(c['start'],selected[0]['start']);end=max(c['end'],selected[-1]['end'])
    if not 0<=start<end<=duration or end-start>30:raise ValueError('Complete semantic unit exceeds 30 seconds')
    if start==c['start'] and end==c['end']:raise ValueError('No actual semantic boundary repair')
    return {**c,'start':start,'end':end,'context_first_id':selected[0]['id'],'context_last_id':selected[-1]['id']}

def window_words(words,a,b):
    allowed={r['unit'] for r in units(words) if a<=r['start'] and r['end']<=b}
    return [w for w in words if w['unit'] in allowed]

def context_prompt(bounds,words):
    before=bounds['start']-bounds['context_start'];length=bounds['end']-bounds['start']
    relative=[]
    for w in words:
        role='before' if w['end']<=bounds['start'] else 'after' if w['start']>=bounds['end'] else 'candidate'
        offset=0 if role=='before' else 4 if role=='after' else 2
        relative.append({**w,'start':round(w['start']-bounds['context_start']+offset,3),'end':round(w['end']-bounds['context_start']+offset,3),'role':role})
    return '''音频按【前文 → 2秒静音 → 实际候选 → 2秒静音 → 后文】拼接，静音是分界标记，不是原片停顿。只判断中间候选是否独立完整，不能把前后文当作片内内容，也不能因后文同商品新角度而拒绝。依据实际声音核对candidate_exact_audio_transcript；本地words仅供定位，错字不能推翻实际音频。start_evidence必须从实际候选转写首字开始引用，end_evidence必须引用到其末字，不得引用候选外的话。complete必须与四个布尔判断一致。若转写与声音实质不符，transcript_matches_audio=false；不可编造一致。修复first_id/last_id要包含必要条件、主语、列举后谓语及结论，定位到完整短语；禁止只挑几个关键词。'''+ '\n'+json.dumps({'audio_layout':{'before':[0,round(before,3)],'candidate':[round(before+2,3),round(before+2+length,3)],'after_start':round(before+4+length,3)},'candidate_exact_audio_transcript':bounds['candidate_transcript'],'words':relative},ensure_ascii=False)

def insert_context_separators(path,bounds):
    import wave
    from pathlib import Path
    path=Path(path)
    with wave.open(str(path),'rb') as f:
        params=f.getparams();raw=f.readframes(f.getnframes())
    width=params.nchannels*params.sampwidth;rate=params.framerate
    a=round((bounds['start']-bounds['context_start'])*rate)*width;b=round((bounds['end']-bounds['context_start'])*rate)*width
    if not 0<=a<b<=len(raw):raise ValueError('Context split exceeds source audio')
    silence=bytes(2*rate*width)
    temporary=path.with_suffix('.split.wav')
    with wave.open(str(temporary),'wb') as f:f.setparams(params);f.writeframes(raw[:a]+silence+raw[a:b]+silence+raw[b:])
    temporary.replace(path)


def outcome(decision):
    fields=('opening_complete','ending_complete','requires_previous','next_completes_required_structure')
    if any(type(decision.get(k)) is not bool for k in fields):raise ValueError('Missing atomic semantic checks')
    return decision['opening_complete'] and decision['ending_complete'] and not decision['requires_previous'] and not decision['next_completes_required_structure']
