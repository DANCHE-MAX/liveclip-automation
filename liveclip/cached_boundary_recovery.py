"""Explicit, cache-only recovery of semantic timing failures. No Ark client."""
import argparse
from datetime import datetime,timezone
import fcntl
import hashlib
import json
from pathlib import Path
import sqlite3

from .doubao_audio import atomic_json
from .clipping_sop import StepJournal, REQUIRED_CHECKS, digest
from .local_boundaries import align_candidate,transcript_anchor


def load(path):return json.loads(Path(path).read_text())


def load_pcm_audio(path):
    import wave
    import numpy as np
    with wave.open(str(path),'rb') as w:
        if (w.getnchannels(),w.getsampwidth(),w.getframerate(),w.getcomptype())!=(1,2,16000,'NONE'):
            raise ValueError('Registered 16k mono PCM audio required')
        return np.frombuffer(w.readframes(w.getnframes()),dtype='<i2').astype(np.float32)/32768


def verify_completed_cache(output,report):
    output=Path(output)
    audio_sha=digest(output/'source_audio.wav')
    transcript=load(output/'source_transcript.json');selection=load(output/'source_review.json')
    receipts=[]
    for use in report.get('usage',[]):
        p=Path(use['receipt_path']);r=load(p)
        if r.get('status')!='complete' or r.get('model')!=report['model']:
            raise ValueError('Existing model cache incomplete or wrong model')
        receipts.append((p,r))
    asr=[(p,r) for p,r in receipts if r.get('audio_sha256')==audio_sha and r.get('decision')==transcript]
    select=[(p,r) for p,r in receipts if r.get('audio_sha256') is None and r.get('decision')==selection]
    if len(asr)!=1 or len(select)!=1:raise ValueError('Matching completed ASR and selection cache required; never call Ark')
    if report.get('source_audio_sha256',audio_sha)!=audio_sha:raise ValueError('Source audio hash changed')
    return transcript,selection,[{'path':str(p.resolve()),'sha256':digest(p)} for p,r in asr+select]


def recognize_offline(output,source,cache):
    """Explicit local inference only. Cached words are bound to source/audio/model."""
    raise RuntimeError('Local ASR disabled by user policy; use Doubao Speech')
    output=Path(output);cache=Path(cache);source=Path(source)
    from .asr_validation import validate_alignment,POLICY
    identity={'source_sha256':digest(source),'audio_sha256':digest(output/'source_audio.wav')}
    if cache.exists():
        old=load(cache)
        if old.get('status')!='complete' or any(old.get(k)!=v for k,v in identity.items()):
            raise ValueError('Local alignment cache mismatch')
        validate_alignment(old)
        return old
    from faster_whisper import WhisperModel
    snapshot=Path.home()/'.cache/huggingface/hub/models--Systran--faster-whisper-small/snapshots/536b0662742c02347bc0e980a01041f333bce120'
    weight_sha=digest(snapshot/'model.bin')
    if weight_sha!='3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671':
        raise ValueError('Offline model weights differ')
    model=WhisperModel(str(snapshot),device='cpu',compute_type='int8',cpu_threads=8,local_files_only=True)
    audio=load_pcm_audio(output/'source_audio.wav');duration=len(audio)/16000
    errors=[]
    for attempt in (1,2):
        attempt_path=cache.with_name(cache.stem+f'.attempt{attempt}.json')
        if attempt_path.exists():
            result=load(attempt_path)
            if any(result.get(k)!=v for k,v in identity.items()) or result.get('asr_policy')!=POLICY:raise ValueError('ASR attempt identity changed')
        else:
            # No instructional initial_prompt. Recovery changes decoding locally only.
            segments,info=model.transcribe(audio,language='zh',beam_size=5,
                word_timestamps=True,vad_filter=attempt==2,initial_prompt=None,
                condition_on_previous_text=False)
            words=[];rows=[]
            for segment in segments:
                rows.append({'start':segment.start,'end':segment.end,'text':segment.text})
                words.extend({'word':w.word,'start':w.start,'end':w.end,'probability':w.probability} for w in segment.words)
                print(json.dumps({'local_audio_processed_until':segment.end,'attempt':attempt},ensure_ascii=False),flush=True)
            result={'status':'complete',**identity,'method':'faster_whisper_small_cpu_int8_offline',
                'model_sha256':weight_sha,'words':words,'segments':rows,'asr_policy':POLICY,
                'processed_duration':duration,'attempt':attempt,'initial_prompt':None,
                'created_at':datetime.now(timezone.utc).isoformat(),'ark_requests':0}
            atomic_json(attempt_path,result)
        try:result['validation']=validate_alignment(result,duration)
        except ValueError as error:
            errors.append(str(error))
            atomic_json(cache.with_name(cache.stem+'.validation_failed.json'),{'status':'needs_reconciliation','errors':errors,'attempt':attempt,'cloud_requests':0})
            continue
        atomic_json(cache,result);return result
    raise ValueError('Local ASR failed both bounded attempts: '+'; '.join(errors))


def force_existing_text(output,local_path,cache):
    """Align already transcribed text to audio, with independent local anchors."""
    raise RuntimeError('Local alignment disabled by user policy; use Doubao Speech')
    from faster_whisper import WhisperModel
    from faster_whisper.tokenizer import Tokenizer
    from faster_whisper.audio import pad_or_trim
    output=Path(output);cache=Path(cache);report=load(output/'review_report.json')
    transcript,selection,receipts=verify_completed_cache(output,report);local=load(local_path)
    if local.get('audio_sha256')!=digest(output/'source_audio.wav') or local.get('source_sha256')!=report['source_sha256']:
        raise ValueError('Independent local anchors not bound to source')
    if cache.exists():
        old=load(cache)
        if old.get('independent_alignment_sha256')!=digest(local_path) or old.get('source_sha256')!=report['source_sha256']:
            raise ValueError('Forced alignment cache changed')
        return old
    model_path=Path.home()/'.cache/huggingface/hub/models--Systran--faster-whisper-small/snapshots/536b0662742c02347bc0e980a01041f333bce120'
    if digest(model_path/'model.bin')!=local['model_sha256']:raise ValueError('Local model SHA changed')
    model=WhisperModel(str(model_path),device='cpu',compute_type='int8',cpu_threads=8,local_files_only=True)
    tokenizer=Tokenizer(model.hf_tokenizer,model.model.is_multilingual,task='transcribe',language='zh')
    audio=load_pcm_audio(output/'source_audio.wav');results={}
    for index,c in enumerate(selection['clips']):
        anchor=transcript_anchor(c,transcript['transcript'],local['words'])
        begin=max(0,anchor['context_start']-.6);end=min(len(audio)/16000,anchor['context_end']+.6)
        if end-begin>30:raise ValueError('Forced alignment context exceeds local model window')
        samples=audio[int(begin*16000):int(end*16000)]
        features=pad_or_trim(model.feature_extractor(samples),length=3000)
        encoded=model.encode(features)
        words=model.find_alignment(tokenizer,[tokenizer.encode(anchor['text'])],encoded,min(3000,len(samples)//160))[0]
        for w in words:
            w['start']=float(w['start'])+begin;w['end']=float(w['end'])+begin
            w['probability']=float(w['probability']);w.pop('tokens',None)
        results[str(index)]={'words':words,'anchor':anchor,'audio_window':[begin,end]}
        print(json.dumps({'forced_candidate_complete':index}),flush=True)
    result={'status':'complete','source_sha256':report['source_sha256'],'audio_sha256':local['audio_sha256'],
        'model_sha256':local['model_sha256'],'method':'known_cached_text_forced_alignment_with_independent_audio_anchors_v1',
        'independent_alignment_sha256':digest(local_path),'candidates':results,'ark_requests':0}
    atomic_json(cache,result);return result


def recover(output,alignment_path,previous_journal,journal,authorization,registry,gaps_path=None):
    output=Path(output).resolve();authorization=Path(authorization).resolve()
    from .workflow_locks import check_control
    check_control(Path(__file__).resolve().parents[1])
    with (output/'run.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        report_path=output/'review_report.json';report=load(report_path);auth=load(authorization)
        if not (auth.get('authorized_by')=='user' and auth.get('no_cloud_asr') is True
                and auth.get('output')==str(output) and auth.get('prior_report_sha256')==digest(report_path)):
            raise ValueError('Exact cache-only recovery authorization required')
        if report.get('status')!='review_incomplete' or not report.get('error','').startswith('Candidate timing cannot be verified') or report.get('accepted') or report.get('rejected'):
            raise ValueError('Only unreviewed semantic timing failure can recover here')
        source=Path(report['source']);sha=digest(source)
        if sha!=report['source_sha256']:raise ValueError('Source SHA changed')
        with sqlite3.connect('file:'+str(Path(registry).resolve())+'?mode=ro',uri=True) as db:
            rows=db.execute("SELECT stream,peak FROM windows WHERE path=? AND sha256=? AND status='complete'",(str(source),sha)).fetchall()
        if not rows:raise ValueError('Complete matching source registration required')
        from .source_runs import bind_source_run
        bind_source_run(Path(registry).parent/'source_runs.sqlite3',sha,report['model'],output)
        transcript,selection,receipts=verify_completed_cache(output,report)
        alignment=load(alignment_path)
        if alignment.get('status')!='complete' or alignment.get('source_sha256')!=sha or alignment.get('audio_sha256')!=digest(output/'source_audio.wav'):
            raise ValueError('Local alignment not bound to source audio')
        from .doubao_clips import require_semantic_selection
        from scripts.media_pipeline import probe
        duration=probe(source)['duration'];gaps=load(output/'quiet_gaps.json')
        if gaps_path:
            gap_record=load(gaps_path)
            if gap_record.get('source_sha256')!=sha:raise ValueError('Quiet-gap evidence not source-bound')
            gaps=gap_record['gaps']
        candidates=[];unresolved=[]
        for index,c in enumerate(selection['clips']):
            try:
                require_semantic_selection(c,transcript['transcript'])
                if 'candidates' in alignment:
                    actual=alignment['candidates'][str(index)]
                    candidate=align_candidate({**c,'audio_locator':actual['anchor'],'forced_alignment':True},actual['words'],gaps,duration)
                else:candidate=align_candidate(c,alignment['words'],gaps,duration)
                candidates.append({**candidate,'candidate_index':index})
            except ValueError as error:unresolved.append({'candidate_index':index,'reason':str(error)})
        audit=Path(journal).parent;audit.mkdir(parents=True,exist_ok=True)
        inspection={'source_sha256':sha,'candidates':candidates,'unresolved':unresolved,
            'completed_receipts':receipts,'authorization':str(authorization),'alignment_sha256':digest(alignment_path),
            'ark_requests':0,'created_at':datetime.now(timezone.utc).isoformat()}
        if (audit/'boundary_inspection.json').exists():
            prior=load(audit/'boundary_inspection.json')
            history=audit/('boundary_inspection_'+digest(audit/'boundary_inspection.json')[:16]+'.json')
            if not history.exists():atomic_json(history,prior)
        atomic_json(audit/'boundary_inspection.json',inspection)
        if unresolved:raise ValueError('Local quote boundaries unresolved; original failed run preserved')
        old=load(previous_journal)
        if old.get('status')!='failed' or old.get('failed_step')!=7 or len(old.get('steps',[]))!=6:
            raise ValueError('Original step-seven failure journal required')
        if Path(journal).exists() or (output/'semantic_result.json').exists():
            raise ValueError('Recovery artifacts already exist; reconcile without overwriting')
        # Frozen old failure and model receipts are retained, never reset.
        backup=audit/'prior_review_report.json';atomic_json(backup,report)
        for row in old['steps']:
            for proof in row['artifacts']:
                if digest(proof['path'])!=proof['sha256']:raise ValueError('Original SOP evidence changed')
            StepJournal(journal).record(row['step'],row['checks'],[p['path'] for p in row['artifacts']])
        semantic={'status':'semantic_ready','source_sha256':sha,'candidates':candidates,
            'source_asr_sha256':digest(output/'source_transcript.json'),'recovery_inspection':str((audit/'boundary_inspection.json').resolve())}
        atomic_json(output/'semantic_result.json',semantic)
        StepJournal(journal).record(7,{k:True for k in REQUIRED_CHECKS[7]},[output/'semantic_result.json',audit/'boundary_inspection.json',authorization,alignment_path]+([gaps_path] if gaps_path else []))
        report.update(status='semantic_ready',semantic_candidates=candidates,source_duration=duration,
            boundary_recovery={'authorization':str(authorization),'prior_report':str(backup.resolve()),'sop_state':str(Path(journal).resolve()),
                               'cloud_asr_forbidden':True,'completed_asr_reused':True,'completed_selection_reused':True})
        for k in ('error','error_type','no_automatic_paid_retry'):report.pop(k,None)
        atomic_json(report_path,report)
        return {'status':'semantic_ready','candidates':len(candidates),'ark_requests':0}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--alignment',type=Path,required=True);p.add_argument('--recognize',action='store_true')
    p.add_argument('--force',type=Path,help='Independent offline words; align existing cached text without generating ASR')
    p.add_argument('--gaps',type=Path,help='Source-bound measured quiet intervals for local alignment')
    p.add_argument('--previous-journal',type=Path);p.add_argument('--journal',type=Path);p.add_argument('--authorization',type=Path)
    p.add_argument('--registry',type=Path,default=Path('data/downloaded_windows.sqlite3'))
    a=p.parse_args()
    if a.recognize:
        from .workflow_locks import check_control
        check_control(Path(__file__).resolve().parents[1])
        report=load(a.output/'review_report.json');verify_completed_cache(a.output,report)
        print(json.dumps({'status':recognize_offline(a.output,report['source'],a.alignment)['status'],'ark_requests':0}));return
    if a.force:
        from .workflow_locks import check_control
        check_control(Path(__file__).resolve().parents[1])
        print(json.dumps({'status':force_existing_text(a.output,a.force,a.alignment)['status'],'ark_requests':0}));return
    if not all((a.previous_journal,a.journal,a.authorization)):p.error('Recovery requires previous-journal, journal and authorization')
    print(json.dumps(recover(a.output,a.alignment,a.previous_journal,a.journal,a.authorization,a.registry,a.gaps)))


if __name__=='__main__':main()
