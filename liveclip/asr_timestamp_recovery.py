"""Explicitly authorized, single cached ASR correction; never clamp model times."""
import math,hashlib,json
from pathlib import Path

def validate_timestamps(transcript,duration):
    segments=transcript.get('segments')
    if not isinstance(segments,list) or not 1<=len(segments)<=100:raise ValueError('Invalid ASR sentence groups')
    previous=0
    for s in segments:
        if not all(type(s.get(k)) in (int,float) and math.isfinite(s[k]) for k in ('start','end')) or not (0<=s['start']<s['end']<=duration and previous-s['start']<=1e-6) or not isinstance(s.get('text'),str) or not s['text'].strip():raise ValueError('Invalid ASR sentence timestamps')
        previous=s['end']

def correction_prompt(base,duration):
    return base+f'\n时间戳纠正（一次）：上一结果的句尾时间超出了音频范围。附件实际音频时长为{duration}秒。请重新听取整段音频，依据真实发声重新给出完整转写和逐句时间；所有start/end必须在0至{duration}秒内且不重叠。不得简单截断越界时间、等比例缩放或保留没有在音频中出现的文字。'

def recover(transcript,report,output,wav,client,prompt,options,schema,max_tokens,media_duration):
    raise RuntimeError('Seed ASR recovery disabled; migrate to Doubao Speech')
    from .doubao_audio import review_cached,atomic_json
    from scripts.media_pipeline import probe
    auth=report['asr_timestamp_recovery'];output=Path(output);wav=Path(wav)
    receipt=output/'model_cache'/auth['receipt_name']
    if receipt.parent!=output/'model_cache' or not auth.get('authorized_by') or auth.get('max_corrections')!=1 or auth.get('source_sha256')!=report['source_sha256']:raise ValueError('Invalid timestamp recovery authorization')
    original=json.loads(receipt.read_text())
    if hashlib.sha256(receipt.read_bytes()).hexdigest()!=auth['receipt_sha256'] or original.get('status')!='complete' or original.get('decision')!=transcript or original.get('audio_sha256')!=hashlib.sha256(wav.read_bytes()).hexdigest():raise ValueError('Original ASR receipt differs')
    duration=min(media_duration,probe(wav)['duration'])
    try:validate_timestamps(transcript,duration)
    except ValueError:pass
    else:return transcript
    corrected=review_cached(client,correction_prompt(prompt,duration),wav,output/'model_cache',max_output_tokens=max_tokens,schema=schema,**options)
    validate_timestamps(corrected,duration)
    if not isinstance(corrected.get('transcript'),str) or len(corrected['transcript'].strip())<100:raise ValueError('Corrected ASR text missing')
    atomic_json(output/'asr_timestamp_recovery_result.json',{'status':'validated','source_sha256':report['source_sha256'],'audio_duration':duration,'original_receipt_sha256':auth['receipt_sha256'],'segments':len(corrected['segments']),'last_end':corrected['segments'][-1]['end']})
    return corrected
