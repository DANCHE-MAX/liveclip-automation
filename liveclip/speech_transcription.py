"""Exclusive speech recognition gateway. Seed selects/reviews; it never transcribes."""
import hashlib,json,time
from pathlib import Path
from .doubao_audio import atomic_json
from .doubao_speech_standard import recognize_standard
from .tos_audio import upload_audio
from .asr_validation import normalize
POLICY='doubao_speech_2_word_times_v1'

def recognize(audio,out,check,*,recovery=False):
    out=Path(out);check()
    url=None
    if not (out/'receipt.json').exists():url=upload_audio(audio,out/'tos',check)
    def gate_for_saved():
        from .execution_recovery import RetryGate
        state=json.loads((out/'receipt.json').read_text())
        return RetryGate(out/'query_recovery.json',{'request_id':state['request_id'],'audio_sha256':state['identity']['audio_sha256']})
    if recovery and (out/'receipt.json').exists() and json.loads((out/'receipt.json').read_text())['status']!='complete':gate_for_saved().ready()
    for attempt in range(25):
        check()
        try:result=recognize_standard(audio,out,url,check)
        except RuntimeError:
            from .execution_recovery import speech_retry_safe
            if recovery and (out/'receipt.json').exists() and speech_retry_safe(json.loads((out/'receipt.json').read_text())):gate_for_saved().fail('Speech network failure; query saved task only')
            raise
        url=None
        if result.get('status')!='pending':
            if recovery:gate_for_saved().success()
            return result
        if attempt<24:time.sleep(5)
    if recovery:gate_for_saved().fail('Speech still pending; continue querying saved task')
    raise RuntimeError('Doubao Speech still pending; retain request ID, query later without resubmission')

def transcribe(source,audio,out,check,*,recovery=False):
    out=Path(out);identity_path=out/'identity.json'
    if identity_path.exists() and json.loads(identity_path.read_text()).get('asr_policy')!=POLICY:
        raise ValueError('Legacy ASR requires explicit migration; no automatic replay')
    identity={'asr_policy':POLICY,'source_sha256':hashlib.sha256(Path(source).read_bytes()).hexdigest(),
              'audio_sha256':hashlib.sha256(Path(audio).read_bytes()).hexdigest()}
    if identity_path.exists() and json.loads(identity_path.read_text())!=identity:raise ValueError('Speech input changed')
    atomic_json(identity_path,identity)
    r=recognize(audio,out/'speech',check,recovery=recovery)
    raw=json.loads((out/'speech/response.json').read_text())
    segments=[{'id':i,'start':u['start_time']/1000,'end':u['end_time']/1000,'text':u['text']}
              for i,u in enumerate(raw['result']['utterances']) if normalize(u['text'])]
    chunks=[{'start':0,'end':r['duration'],'decision':{'utterances':[s['text'] for s in segments]}}]
    result={**r,**identity,'status':'complete','transcript':r['text'],'segments':segments,'sentences':segments,
            'chunks':chunks,'audio_coverage_seconds':r['duration'],'alignment_ready':True,
            'asr_provider':'doubao_speech_2_standard','timing_status':'provider_word_timestamps','local_asr_used':False}
    atomic_json(out/'transcript.json',result);return result

def span_bounds(transcript,span):
    a,b=span
    if type(a) is not int or type(b) is not int or not 0<=a<b:raise ValueError('Invalid character span')
    starts={};ends={};cursor=0;previous=0
    for word in transcript['words']:
        start,end=word['start'],word['end']
        import math
        if any(type(v) not in (int,float) or not math.isfinite(v) for v in (start,end)) or not 0<=start<end or start<previous:raise ValueError('Invalid provider word times')
        previous=end;n=len(normalize(word['text']))
        if not n:continue
        starts[cursor]=start;cursor+=n;ends[cursor]=end
    if a not in starts or b not in ends:raise ValueError('Selection splits provider word; no interpolated timing')
    return starts[a],ends[b]

def quote_bounds(transcript,candidate):
    full=normalize(transcript['transcript']);first=normalize(candidate['first_words']);last=normalize(candidate['last_words'])
    if not first or not last or full.count(first)!=1:raise ValueError('Missing or ambiguous source quote')
    a=full.index(first);minimum=a+max(0,len(first)-len(last));positions=[];pos=full.find(last,minimum)
    while pos>=0:
        positions.append(pos);pos=full.find(last,pos+1)
    if len(positions)!=1:raise ValueError('Missing or ambiguous end quote')
    return span_bounds(transcript,[a,positions[0]+len(last)])

def verify_copy(decision,text):
    if decision.get('transcript')!=text:
        from .doubao_clips import ReviewIncomplete
        raise ReviewIncomplete('Seed changed Speech transcript; no correction or invented ASR permitted')

def verify_receipt(out,audio):
    from .doubao_speech import validate_result
    out=Path(out);receipt=json.loads((out/'receipt.json').read_text())
    data=(out/'response.json').read_bytes();sha=hashlib.sha256(Path(audio).read_bytes()).hexdigest()
    if receipt['status']!='complete' or receipt['identity']['resource']!='volc.seedasr.auc' or receipt['identity']['audio_sha256']!=sha or hashlib.sha256(data).hexdigest()!=receipt['response_sha256']:
        raise ValueError('Speech receipt identity differs')
    return validate_result(json.loads(data),receipt['identity']['duration'])

def exact_review(client,prompt,audio,cache,images,schema,check,**options):
    from .doubao_audio import review_cached
    actual=recognize(audio,Path(audio).parent/'speech_exact',check)
    # Audio may be used for downstream boundary judgement, never transcription.
    instruction=('只负责审核，不执行语音转写或ASR纠错。唯一转写来自豆包语音模型；'
        '输出transcript必须逐字复制提供的原文，不得依据听感改字；有疑问应拒绝。\n'
        '检查完整商品讲解、至少两个商品事实、首尾完整和声画一致；拒绝促销、物流闲聊及半句。\n'
        'information_score和completeness_score统一采用1至5分，禁止采用0至1比例分。'
        '1分很差、2分较差、3分一般、4分良好、5分优秀；分别独立评分，不因希望通过而抬分。'
        '程序仅接受两项均不低于4分的候选；拒绝且无可评内容时可填0。'
        'filler_ratio、product_visible_ratio、empty_ratio仍采用0至1比例，不是质量分。\n'
        'facts.quote必须逐字复制transcript中的连续原文，包含原标点，不得概括或改字。'
        'first_id和last_id都填写0。transcript连标点也必须原样复制豆包语音原文。\n'
        '豆包语音原文：'+actual['text'])
    decision=review_cached(client,instruction,audio,cache,images,max_output_tokens=4000,schema=schema,
                           before_submit=check,**options)
    verify_copy(decision,actual['text']);return decision
