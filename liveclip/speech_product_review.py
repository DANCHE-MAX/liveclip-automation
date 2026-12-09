"""Provider-word localization and Speech ASR; Seed performs judgement only."""
import base64,hashlib,json,subprocess
from pathlib import Path
from .speech_transcription import POLICY,span_bounds,recognize,verify_receipt
from .doubao_product import call,similarity
from .doubao_audio import atomic_json
from .clipping_sop import digest
from scripts.media_pipeline import probe

def review(job,candidate,transcript,out,check):
    from .product_review import FF,audio_clip,AUDIT,read
    if transcript.get('asr_policy')!=POLICY:raise ValueError('Legacy transcript requires explicit speech migration')
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    if (out/'identity.json').exists() and read(out/'identity.json').get('policy')!=POLICY:
        raise ValueError('Legacy candidate requires explicit migration; retain old receipts')
    check();source=Path(job['source'])
    if digest(source)!=job['source_sha256']:raise ValueError('Source changed')
    base=Path(job['output'])
    speech=verify_receipt(base/'doubao_asr/speech',base/'source_audio.wav')
    if transcript['words']!=speech['words'] or transcript['transcript']!=speech['text']:
        raise ValueError('Source Speech evidence changed')
    from .asr_validation import normalize
    a,b=candidate['character_span'];full=normalize(transcript['transcript'])
    if normalize(candidate['text'])!=full[a:b]:raise ValueError('Selection changed source text')
    start,end=span_bounds(transcript,[a,b])
    identity={'policy':POLICY,'source_sha256':job['source_sha256'],'candidate':candidate,
              'start':start,'end':end,'transcript_sha256':hashlib.sha256(json.dumps(transcript,sort_keys=True).encode()).hexdigest()}
    if (out/'identity.json').exists() and read(out/'identity.json')!=identity:raise ValueError('Frozen candidate changed')
    atomic_json(out/'identity.json',identity)
    if not 0<end-start<=60:
        result={'id':candidate['id'],'title':candidate['title'],'status':'rejected','reason':'Provider-word span exceeds 60-second product limit'}
        atomic_json(out/'result.json',result);return result
    d=out/'speech_v2';d.mkdir(exist_ok=True);video=d/'candidate.mp4'
    if not video.exists():
        check();temp=d/'candidate.partial.mp4'
        subprocess.run([FF,'-v','error','-y','-ss',str(start),'-i',str(source),'-t',str(end-start),'-map','0:v:0','-map','0:a:0','-c:v','libx264','-preset','fast','-crf','19','-c:a','aac','-b:a','192k','-movflags','+faststart',str(temp)],check=True);temp.replace(video)
    media=probe(video);subprocess.run([FF,'-v','error','-i',str(video),'-f','null','-'],check=True)
    audio=d/'audio.wav';audio_clip(video,audio,0,media['duration'])
    actual=recognize(audio,d/'speech',check)['text']
    frames=d/'frames';frames.mkdir(exist_ok=True)
    if not list(frames.glob('*.jpg')):
        check();subprocess.run([FF,'-v','error','-y','-i',str(video),'-vf','fps=1/4,scale=320:-2','-frames:v','16',str(frames/'%03d.jpg')],check=True)
    images=['data:image/jpeg;base64,'+base64.b64encode(f.read_bytes()).decode() for f in sorted(frames.glob('*.jpg'))]
    if not images:raise ValueError('No visual evidence')
    audit=call(d,'audit','目标原文：'+candidate['text']+'\n豆包语音模型独立转写：'+actual+'\n只判断首尾完整性、多余邻句、声画一致与商品可见，不转写、不改字。asr_corrections必须为空数组。',audio,AUDIT,
        '你仅负责审核判断。所有转写和时间戳来自豆包语音模型，禁止转写、纠错或编造时间。转写有疑问时拒绝，不用改字提高相似度。',check,images=images,tokens=4000)
    score=similarity(candidate['text'],actual)
    accepted=not audit['asr_corrections'] and score>=.9 and 0<media['duration']<=60 and all(audit[k] is True for k in ('opening_complete','ending_complete','visual_matches','product_visible')) and audit['unwanted_adjacent_speech'] is False
    result={'policy':POLICY,'id':candidate['id'],'title':candidate['title'],'status':'accepted' if accepted else 'rejected',
            'start':start,'end':end,'duration':media['duration'],'original_text':candidate['text'],'actual_transcript':actual,
            'similarity':score,'raw_similarity':score,'audit':audit,'video':str(video),'sha256':digest(video),'evidence':str(d),
            'reference_corrections_applied':[],'asr_corrections_applied':[]}
    atomic_json(out/'result.json',result);return result

def verify(result):
    from .product_review import read
    d=Path(result['evidence']);identity=read(d.parent/'identity.json')
    if identity['policy']!=POLICY or result['start']!=identity['start'] or result['end']!=identity['end']:raise ValueError('Speech cut identity changed')
    actual=verify_receipt(d/'speech',d/'audio.wav')['text'];audit=read(d/'audit.json');inp=read(d/'audit_input.json')
    images=['data:image/jpeg;base64,'+base64.b64encode(f.read_bytes()).decode() for f in sorted((d/'frames').glob('*.jpg'))]
    if audit!=result['audit'] or digest(d/'audio.wav')!=inp['audio_sha256'] or [hashlib.sha256(x.encode()).hexdigest() for x in images]!=inp['images']:raise ValueError('Audit media changed')
    cache_owner=next((a for a in (d,*d.parents) if a.name=='product_v1'),d)
    receipts=list((cache_owner/'model_cache').glob('*.json'))
    if not any((r:=read(p)).get('status')=='complete' and r.get('decision')==audit and r.get('audio_sha256')==inp['audio_sha256'] and r.get('image_sha256')==inp['images'] and r.get('prompt_sha256')==hashlib.sha256(inp['prompt'].encode()).hexdigest() and r.get('system_prompt_sha256')==hashlib.sha256(inp['system'].encode()).hexdigest() for p in receipts):raise ValueError('No matching judgement receipt')
    score=similarity(identity['candidate']['text'],actual)
    if result['actual_transcript']!=actual or result['original_text']!=identity['candidate']['text'] or abs(score-result['similarity'])>1e-12 or score<.9:raise ValueError('Speech comparison changed')
    if audit['asr_corrections'] or result['reference_corrections_applied'] or result['asr_corrections_applied']:raise ValueError('Seed must not correct ASR')
    if not all(audit[k] is True for k in ('opening_complete','ending_complete','visual_matches','product_visible')) or audit['unwanted_adjacent_speech'] is not False:raise ValueError('Audit failed')
    if digest(result['video'])!=result['sha256'] or not 0<probe(result['video'])['duration']<=60:raise ValueError('Final media changed')
