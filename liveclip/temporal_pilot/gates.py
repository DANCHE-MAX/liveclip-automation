"""Recompute gates from local evidence; never make a model request."""
import hashlib
import json
import math
from pathlib import Path
import sqlite3
from liveclip.clipping_sop import StepJournal, REQUIRED_CHECKS, digest
from liveclip.doubao_audio import atomic_json


def read(path):
    path=Path(path)
    if path.is_symlink() or not path.is_file(): raise ValueError('Missing or symlink evidence: '+str(path))
    return json.loads(path.read_text())


def append_gate(path, step, artifacts):
    path=Path(path); artifacts=list(map(Path,artifacts))
    for p in artifacts:
        if p.is_symlink() or not p.is_file(): raise ValueError('Missing gate evidence')
    if path.exists():
        state=read(path)
        if state.get('status')=='failed': raise ValueError('Failed journal requires reconciliation')
        for row in state['steps']:
            if not set(REQUIRED_CHECKS[row['step']]).issubset(row['checks']) or any(v is not True for v in row['checks'].values()):
                raise ValueError('Journal checks changed')
            for proof in row['artifacts']:
                p=Path(proof['path'])
                if p.is_symlink() or not p.is_file() or digest(p)!=proof['sha256']: raise ValueError('Journal evidence changed')
        if len(state['steps'])>=step:
            row=state['steps'][step-1]
            expected=[{'path':str(p.resolve()),'sha256':digest(p)} for p in artifacts]
            if row['step']!=step or row['artifacts']!=expected: raise ValueError('Gate replay differs')
            return
    StepJournal(path).record(step,{k:True for k in REQUIRED_CHECKS[step]},artifacts)


def check_caches(output):
    for p in (Path(output)/'model_cache').glob('*.json'):
        v=read(p)
        response=v.get('response',{})
        if v.get('status')=='sending' and response.get('status')=='completed' and response.get('model')==v.get('model'):
            from liveclip.model import decode_json
            text='\n'.join(c.get('text','') for item in response.get('output',[]) for c in item.get('content',[]) if c.get('type')=='output_text').strip()
            decision=decode_json(text)
            backup=p.parent/'recovery_originals'/p.name
            if not backup.exists():atomic_json(backup,v)
            v.update(status='complete',decision=decision,recovered_from_saved_response=True)
            atomic_json(p,v)
        if v.get('status')=='not_submitted' and v.get('reason')=='paused_before_network':continue
        if v.get('status')!='complete' or not isinstance(v.get('decision'),dict):
            raise ValueError('Paid request requires reconciliation: '+p.name)


_ANY_SYSTEM=object()

def receipt_for(output, decision, audio_hash, frames=(), *, expected_system_sha=_ANY_SYSTEM):
    for p in (Path(output)/'model_cache').glob('*.json'):
        r=read(p)
        if (r.get('status')=='complete' and r.get('decision')==decision
                and r.get('audio_sha256')==audio_hash and r.get('image_sha256',[])==list(frames)
                and (expected_system_sha is _ANY_SYSTEM or r.get('system_prompt_sha256')==expected_system_sha)):
            return p
    raise ValueError('Decision lacks matching completed model receipt')


def semantic_gate(job):
    from liveclip.doubao_clips import require_semantic_selection, finite
    out=Path(job['output']); result=read(out/'semantic_result.json'); report=read(out/'review_report.json')
    transcript=read(out/'source_transcript.json'); choice=read(out/'source_review.json')
    if result['source_sha256']!=job['source_sha256'] or result['candidates']!=report['semantic_candidates']:
        raise ValueError('Semantic identities differ')
    if result['source_asr_sha256']!=digest(out/'source_transcript.json'): raise ValueError('ASR evidence changed')
    speech_policy=transcript.get('timing_status')=='provider_word_timestamps'
    if speech_policy:
        from liveclip.speech_transcription import verify_receipt,quote_bounds
        verified=verify_receipt(out/'speech_source/speech',out/'source_audio.wav')
        if transcript['words']!=verified['words'] or transcript['transcript']!=verified['text']:raise ValueError('Speech transcript differs from provider')
        raw=read(out/'speech_source/speech/response.json')
        from liveclip.asr_validation import normalize
        segments=[{'id':i,'start':u['start_time']/1000,'end':u['end_time']/1000,'text':u['text']}
                  for i,u in enumerate(raw['result']['utterances']) if normalize(u['text'])]
        if transcript['segments']!=segments:raise ValueError('Speech segments differ from provider')
        receipts=[out/'speech_source/speech/receipt.json',out/'speech_source/speech/response.json',receipt_for(out,choice,None)]
    else:
        receipts=[receipt_for(out,transcript,digest(out/'source_audio.wav')),receipt_for(out,choice,None)]
    choices=choice.get('clips')
    if not isinstance(choices,list) or len(choices)>8:raise ValueError('Selection count invalid')
    candidates={c['candidate_index']:c for c in result['candidates']}
    if len(candidates)!=len(result['candidates']):raise ValueError('Duplicate semantic candidate')
    from liveclip.doubao_clips import safe_bounds, ReviewIncomplete
    gaps=read(out/'quiet_gaps.json')
    for index,original in enumerate(choices):
        try:
            require_semantic_selection(original,transcript['transcript'])
            if speech_policy:
                expected_start,expected_end=quote_bounds(transcript,original)
                if expected_end-expected_start>30:raise ValueError('Candidate exceeds 30-second limit')
            else:expected_start,expected_end=safe_bounds(original.get('start'),original.get('end'),gaps,report['source_duration'])
            nearby=''.join(s['text'] for s in transcript['segments'] if s['end']>=expected_start-.6 and s['start']<=expected_end+.6)
            require_semantic_selection(original,nearby)
        except ReviewIncomplete:raise
        except ValueError as error:
            rejection=next((r for r in report.get('rejected',[]) if r.get('candidate_index')==index),None)
            if index in candidates or not rejection or rejection.get('candidate')!=original or rejection.get('reason')!=str(error):
                raise ValueError('Rejected semantic candidate admitted or rejection evidence missing')
            continue
        expected={**original,'start':expected_start,'end':expected_end,'candidate_index':index}
        if speech_policy:expected['alignment']={'method':'doubao_speech_2_provider_word_timestamps'}
        if candidates.get(index)!=expected:raise ValueError('Semantic candidate differs from model selection')
    if set(candidates)-set(range(len(choices))):raise ValueError('Unknown candidate index')
    for c in result['candidates']:
        require_semantic_selection(c,transcript['transcript'])
        a,b=c['start'],c['end']
        if not finite(a) or not finite(b) or not 0<=a<b<=report['source_duration'] or b-a>30:
            raise ValueError('Invalid candidate interval')
        nearby=''.join(s['text'] for s in transcript['segments'] if s['end']>=a-.6 and s['start']<=b+.6)
        require_semantic_selection(c,nearby)
    append_gate(job['sop_state'],7,[out/'semantic_result.json',out/'source_transcript.json',*receipts])


def review_gate(job):
    import base64
    from liveclip.doubao_clips import require_boundary, EXACT_SCHEMA
    from liveclip.policy import validate_candidate, validate_visual
    out=Path(job['output']); report=read(out/'review_report.json'); result=read(out/'review_result.json')
    if result['source_sha256']!=job['source_sha256']: raise ValueError('Review source differs')
    # Export adds publication fields; the immutable review must remain a subset.
    if len(result['accepted'])!=len(report['accepted']): raise ValueError('Accepted count differs')
    if result.get('rejected')!=report.get('rejected'):raise ValueError('Rejected records differ')
    proofs=[out/'review_result.json']
    from liveclip.doubao_clips import ReviewIncomplete
    from liveclip.local_boundaries import speech_overlap
    accepted_ids={c['candidate_index'] for c in result['accepted']}
    rejected={c['candidate_index']:c for c in result.get('rejected',[])}
    candidates=report.get('semantic_candidates')
    if not isinstance(candidates,list):raise ValueError('Missing semantic candidates')
    for c in candidates:
        index=c['candidate_index']
        if index in accepted_ids:continue
        rejection=rejected.get(index)
        if not rejection:raise ValueError('Candidate lacks review outcome')
        if rejection.get('reason')=='Overlapping selected excerpt':
            earlier=[a for a in result['accepted'] if a['candidate_index']<index]
            if not speech_overlap(c['start'],c['end'],[(a['start'],a['end']) for a in earlier],report.get('verified_quiet_gaps',[])):
                raise ValueError('Unproven overlap rejection')
            continue
        folder=out/f'candidate_{index:02d}'
        exact=read(folder/'review.json');audio=folder/'audio.wav';frames=sorted(folder.glob('*.jpg'))
        if report.get('source_asr_policy',{}).get('version')=='doubao_speech_2_word_times_v1':
            from liveclip.speech_transcription import verify_receipt,verify_copy
            verify_copy(exact,verify_receipt(folder/'speech_exact',audio)['text'])
        media={'audio_sha256':digest(audio),'frame_sha256':[digest(p) for p in frames]}
        if media!=report['candidate_media'].get(str(index)) or len(frames)<max(1,math.floor(c['end']-c['start'])):raise ValueError('Rejected media evidence differs')
        image_hashes=[hashlib.sha256(('data:image/jpeg;base64,'+base64.b64encode(p.read_bytes()).decode()).encode()).hexdigest() for p in frames]
        receipt=receipt_for(out,exact,digest(audio),image_hashes)
        try:
            require_boundary(exact)
            for field in ('candidate','visual_review'):
                if not isinstance(exact.get(field),dict) or not set(EXACT_SCHEMA['properties'][field]['required']).issubset(exact[field]):raise ReviewIncomplete('Incomplete rejected review')
            validate_candidate(exact['candidate'],[{'id':0,'start':c['start'],'end':c['end'],'text':exact['transcript']}],report['source_duration'])
            validate_visual(exact['visual_review'])
        except ReviewIncomplete:raise
        except (ValueError,KeyError,TypeError):pass
        else:raise ValueError('Rejected candidate actually passed all checks')
        proofs.extend([folder/'review.json',audio,*frames,receipt])
    for approved,actual in zip(result['accepted'],report['accepted']):
        if any(actual.get(k)!=v for k,v in approved.items()): raise ValueError('Review identity changed')
        index=approved['candidate_index']; folder=out/f'candidate_{index:02d}'
        exact=read(folder/'review.json'); require_boundary(exact)
        if report.get('source_asr_policy',{}).get('version')=='doubao_speech_2_word_times_v1':
            from liveclip.speech_transcription import verify_receipt,verify_copy
            verify_copy(exact,verify_receipt(folder/'speech_exact',folder/'audio.wav')['text'])
        for field in ('candidate','visual_review'):
            if not set(EXACT_SCHEMA['properties'][field]['required']).issubset(exact[field]): raise ValueError('Incomplete review')
        candidate=validate_candidate(exact['candidate'],[{'id':0,'start':approved['start'],'end':approved['end'],'text':exact['transcript']}],report['source_duration'])
        if any(approved.get(k)!=candidate[k] for k in candidate): raise ValueError('Accepted candidate differs from evidence')
        if validate_visual(exact['visual_review'])!=approved['visual_review']: raise ValueError('Visual evidence differs')
        frames=sorted(folder.glob('*.jpg')); audio=folder/'audio.wav'
        if len(frames)<max(1,math.floor(approved['end']-approved['start'])): raise ValueError('Insufficient frames')
        media={'audio_sha256':digest(audio),'frame_sha256':[digest(p) for p in frames]}
        if media!=report['candidate_media'][str(index)]: raise ValueError('Reviewed media changed')
        image_hashes=[hashlib.sha256(('data:image/jpeg;base64,'+base64.b64encode(p.read_bytes()).decode()).encode()).hexdigest() for p in frames]
        receipt=receipt_for(out,exact,digest(audio),image_hashes)
        proofs.extend([folder/'review.json',audio,*frames,receipt])
    append_gate(job['sop_state'],8,proofs)


def reconcile_exports(report, output, quota_path):
    """Only repair a published clip with a committed quota record and media proof."""
    from liveclip.final_media import verify_export
    output=Path(output)
    for i,c in enumerate(report['accepted'],1):
        final=output/'clips'/f'clip_{i:02d}.mp4'
        if c.get('sha256'):
            if not final.is_file() or digest(final)!=c['sha256']: raise ValueError('Published file changed')
            continue
        if not final.exists():
            draft=output/'export_drafts'/f'clip_{i:02d}'/'clip_01.mp4'
            if c.get('publish_intent') or draft.exists() and not c.get('draft_ready'):
                raise ValueError('Uncertain publication/render requires reconciliation')
            continue
        sha=digest(final); run=str(output.resolve())+f'/clip_{i:02d}'
        row=None
        if Path(quota_path).exists():
            with sqlite3.connect('file:'+str(quota_path)+'?mode=ro',uri=True) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='clips'").fetchone():
                    row=db.execute('SELECT day,run FROM clips WHERE sha=?',(sha,)).fetchone()
        intent=c.get('publish_intent',{})
        if not row or row[1]!=run or row[0]!=intent.get('day') or sha!=intent.get('sha256'):
            raise ValueError('Unknown publication date/outcome; preserve quota and reconcile')
        verification=verify_export(report['source'],final,output/f"candidate_{c['candidate_index']:02d}"/'audio.wav',c['start'],c['end'],c['text'])
        c.update(sha256=sha,final_path=str(final.resolve()),duration_seconds=verification['actual_duration'],
                 final_verification=verification,export_day_bjt=row[0],publication_recovered_from_quota=True)


def final_gate(job):
    from liveclip.final_media import verify_export
    out=Path(job['output']); report=read(out/'review_report.json')
    if report['status']!='complete' or not report['accepted']: raise ValueError('Complete nonempty export required')
    proofs=[]; clips=[]
    for i,c in enumerate(report['accepted'],1):
        p=out/'clips'/f'clip_{i:02d}.mp4'
        if str(p.resolve())!=c['final_path'] or digest(p)!=c['sha256']: raise ValueError('Final hash/path differs')
        verification=verify_export(job['source'],p,out/f"candidate_{c['candidate_index']:02d}"/'audio.wav',c['start'],c['end'],c['text'])
        with sqlite3.connect('file:'+str(Path(job['registry']).parent/'daily_clip_exports.sqlite3')+'?mode=ro',uri=True) as db:
            counted=db.execute('SELECT day,run FROM clips WHERE sha=?',(c['sha256'],)).fetchone()
        if counted!=(c['export_day_bjt'],str(out.resolve())+f'/clip_{i:02d}'): raise ValueError('Final quota proof missing')
        clips.append({'path':str(p),'sha256':c['sha256'],'export_day_bjt':c['export_day_bjt'],'verification':verification})
        proofs.append(p)
    evidence=out/'final_evidence.json'
    value={'source_sha256':job['source_sha256'],'clips':clips}
    if evidence.exists():
        if read(evidence)!=value: raise ValueError('Final evidence changed')
    else: atomic_json(evidence,value)
    append_gate(job['sop_state'],9,[evidence,*proofs])
    from liveclip.material_worker import enqueue_report
    enqueue_report(Path(job['root']),out/'review_report.json')
    atomic_json(out/'result.json',{'status':'complete','source_sha256':job['source_sha256'],'clips':clips,'platform':'out_of_scope','delivery':'out_of_scope'})
    return str(out/'result.json')
