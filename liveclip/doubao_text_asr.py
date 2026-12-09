"""Direct Doubao audio transcription with truthful window-level provenance."""
import hashlib,json,wave
from pathlib import Path
from .doubao_source_asr import windows,SYSTEM
from .doubao_audio import atomic_json,review_cached
from .clipping_sop import digest
from .asr_validation import normalize
from .model import Client
POLICY='doubao_speech_2_word_times_v1'
PROMPT='''请直接听所附音频，从头到尾逐字转写全部语音，使用简体中文。不得摘要、筛选、润色、删掉重复话语或根据服装常识补写。听不清的词写[听不清]；音频边缘未说完的句子保持未完成，不补结尾。不要参考其他识别文字。utterances按自然句或连续的句群分段，保留所有原话及语气词，不逐字拆段、不按秒数硬断句。只输出utterances字符串数组，不输出时间戳、总转写、理由或额外字段。没有语音才返回空数组。'''
SCHEMA={'type':'object','properties':{'utterances':{'type':'array','items':{'type':'string'}}},'required':['utterances'],'additionalProperties':False}
def validate(decision):
    if not isinstance(decision,dict) or set(decision)!={'utterances'} or not isinstance(decision['utterances'],list):raise ValueError('Invalid pure-text ASR response')
    if any(not isinstance(x,str) or not x.strip() for x in decision['utterances']):raise ValueError('Empty/invalid utterance')
    text=normalize(''.join(decision['utterances']))
    if any(text.count(x)>=2 for x in ('请用简体中文转写','以下是中文服装直播')):raise ValueError('ASR prompt echo')
    return decision

def merge(chunks,duration):
    if [(c['start'],c['end']) for c in chunks]!=windows(duration):raise ValueError('Incomplete source audio coverage')
    sentences=[]
    for i,c in enumerate(chunks):
        validate(c['decision'])
        for text in c['decision']['utterances']:
            sentences.append({'id':len(sentences),'text':text,'start':None,'end':None,'audio_window_start':c['start'],'audio_window_end':c['end'],'chunk':i,'uncertain':'[听不清]' in text})
    return {'transcript':'\n'.join(s['text'] for s in sentences),'sentences':sentences,'chunks':chunks,'audio_coverage_seconds':duration,'timing_status':'audio_window_only_no_sentence_timestamps','alignment_ready':False,'asr_provider':'doubao','asr_policy':POLICY,'local_asr_used':False}

def transcribe(source,audio,out,before_submit):
    from .speech_transcription import transcribe as speech_transcribe
    return speech_transcribe(source,audio,out,before_submit)


GROUP_SYSTEM='你是台词排版节点，不是改写节点。只能添加标点和段落边界，必须逐字保留输入原话及顺序；不能纠错、总结、补主语、删语气词或补全残句。'
GROUP_PROMPT='将连续台词整理成自然句和完整的讲解句群。不同话题可另起段，跨音频窗口的连续句可合在一起；不要按固定时长分段。只加标点和换段，不改任何汉字、数字或英文字母，不删重复或促销闲聊。完整句群标complete，原片开头或结尾残句标incomplete，不能通过补标点冒充说完。所有paragraphs.text依次拼接去除标点空白后必须与原文逐字一致。'
GROUP_SCHEMA={'type':'object','properties':{'paragraphs':{'type':'array','items':{'type':'object','properties':{'text':{'type':'string'},'boundary_status':{'type':'string','enum':['complete','incomplete']}},'required':['text','boundary_status'],'additionalProperties':False}}},'required':['paragraphs'],'additionalProperties':False}
def validate_groups(decision,source):
    rows=decision.get('paragraphs')
    if not isinstance(rows,list) or any(not isinstance(r.get('text'),str) or not normalize(r['text']) or r.get('boundary_status') not in ('complete','incomplete') for r in rows):raise ValueError('Invalid sentence grouping')
    if normalize(''.join(r['text'] for r in rows))!=normalize(source['transcript']):raise ValueError('Sentence grouping changed or omitted spoken words')
    cursor=0;windows_index=[]
    for c in source['chunks']:
        length=len(normalize(''.join(c['decision']['utterances'])));windows_index.append((cursor,cursor+length,c['start'],c['end']));cursor+=length
    cursor=0;result=[]
    for i,r in enumerate(rows):
        end=cursor+len(normalize(r['text']));linked=[[a,b] for lo,hi,a,b in windows_index if cursor<hi and end>lo]
        if not linked:raise ValueError('Paragraph lacks source audio window')
        result.append({'id':i,**r,'start':None,'end':None,'source_audio_windows':linked,'normalized_character_span':[cursor,end]});cursor=end
    return result

def group_sentences(out,before_submit):
    out=Path(out);source=json.loads((out/'transcript.json').read_text())
    decision=review_cached(Client('doubao'),GROUP_PROMPT+'\n原始台词：\n'+source['transcript'],None,out/'model_cache',max_output_tokens=10000,schema=GROUP_SCHEMA,min_interval_seconds=60,before_submit=before_submit,system_prompt=GROUP_SYSTEM)
    try:rows=validate_groups(decision,source)
    except ValueError:
        repaired=restore_dropped_characters(decision,source)
        rows=validate_groups(repaired,source)
        atomic_json(out/'formatting_repair.json',{'method':'restore_pure_omissions_from_original_asr','before':decision,'after':repaired,'asr_characters_preserved':True,'cloud_retry':False})
    result={'status':'complete','source_sha256':source['source_sha256'],'asr_provider':'doubao','asr_policy':POLICY,'local_asr_used':False,'alignment_ready':False,'source_transcript_sha256':digest(out/'transcript.json'),'paragraphs':rows}
    atomic_json(out/'sentence_groups.json',result);return result

def restore_dropped_characters(decision,source):
    """Lossless formatting repair only: copy omissions from exact original ASR."""
    import copy,difflib
    original=normalize(source['transcript']);proposed=normalize(''.join(r['text'] for r in decision['paragraphs']))
    changes=[x for x in difflib.SequenceMatcher(None,original,proposed,autojunk=False).get_opcodes() if x[0]!='equal']
    if not changes or any(tag!='delete' for tag,*_ in changes):raise ValueError('Only pure omissions can be restored from original ASR')
    # Limit deterministic recovery to isolated omissions, not a summarized rewrite.
    if sum(j-i for _,i,j,_,_ in changes)>max(2,len(original)//100):raise ValueError('Formatting omitted too much source text')
    result=copy.deepcopy(decision);locations=[]
    for paragraph,row in enumerate(result['paragraphs']):
        for offset,char in enumerate(row['text']):
            for _ in normalize(char):locations.append((paragraph,offset))
    for _,i,j,k,_ in reversed(changes):
        if k<len(locations):paragraph,offset=locations[k]
        else:paragraph=len(result['paragraphs'])-1;offset=len(result['paragraphs'][paragraph]['text'])
        text=result['paragraphs'][paragraph]['text'];result['paragraphs'][paragraph]['text']=text[:offset]+original[i:j]+text[offset:]
    if normalize(''.join(r['text'] for r in result['paragraphs']))!=original:raise ValueError('Formatting restoration failed')
    return result
