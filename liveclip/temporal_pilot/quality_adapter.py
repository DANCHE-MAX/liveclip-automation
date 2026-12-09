"""Opt-in quality processor under the existing guarded Temporal stages."""
import subprocess,re
from pathlib import Path
from .gates import read,append_gate
from liveclip.doubao_audio import atomic_json
from liveclip.clipping_sop import digest,require_phase_gate
from liveclip import quality_run as q

def prepare_audio(job):
    base=Path(job['output']);base.mkdir(parents=True,exist_ok=True)
    wav=base/'source_audio.wav'
    if not wav.exists():
        temp=base/'source_audio.partial.wav'
        subprocess.run([q.old.imageio_ffmpeg.get_ffmpeg_exe(),'-v','error','-y','-i',job['source'],'-vn','-ac','1','-ar','16000','-c:a','pcm_s16le',str(temp)],check=True)
        temp.replace(wav)
    report=base/'review_report.json'
    expected={'status':'quality_baseline','source':job['source'],'source_sha256':job['source_sha256'],'model':job['model'],'processor':q.VERSION}
    if report.exists() and read(report)!=expected:raise ValueError('Quality baseline changed')
    if not report.exists():atomic_json(report,expected)
    if not (base/'quiet_gaps.json').exists():
        detection=subprocess.run([q.old.imageio_ffmpeg.get_ffmpeg_exe(),'-hide_banner','-nostats','-i',job['source'],'-vn','-af','silencedetect=noise=-35dB:d=0.16','-f','null','-'],check=True,capture_output=True,text=True)
        starts=[float(x) for x in re.findall(r'silence_start:\s*([\d.]+)',detection.stderr)]
        ends=[float(x) for x in re.findall(r'silence_end:\s*([\d.]+)',detection.stderr)]
        atomic_json(base/'quiet_gaps.json',[(a,b) for a,b in zip(starts,ends) if b>a])
    return base

def execute(job,step):
    base=Path(job['output']);out=base/'quality_v1';alignment=base/'local_words.json'
    if step=='semantic':
        prepare_audio(job)
        # Historical completed selections can be verified from immutable receipts.
        # Never generate new selections from a Whisper cache after the provider switch.
        if (out/'selection.json').exists():
            q.selection(base,alignment,out)
            return {'status':'ok'}
        if (out/'identity.json').exists():
            raise ValueError('Unfinished legacy selection requires explicit Doubao migration')
        from liveclip.doubao_text_asr import transcribe,POLICY
        choice={'provider':'doubao','policy':POLICY,'fallback':None,'source_sha256':job['source_sha256']}
        choice_path=base/'asr_choice.json'
        if choice_path.exists() and read(choice_path)!=choice:raise ValueError('Pinned ASR choice changed')
        atomic_json(choice_path,choice)
        result=transcribe(job['source'],base/'source_audio.wav',base/'doubao_asr',q.check_runtime)
        # Audio-window coverage is not precise speech alignment. Do not fake word IDs.
        return {'status':'needs_reconciliation','asr_provider':'doubao',
                'reason':'Doubao source transcription complete; precise audio alignment is required before selection',
                'transcript':str(base/'doubao_asr/transcript.json')}
    if step=='verify_semantic':
        q.selection(base,alignment,out)
        append_gate(job['sop_state'],7,[alignment,out/'identity.json',out/'selection.json',out/'quiet_gaps.json',*sorted((out/'model_cache').glob('*.json'))])
        return {'status':'ok'}
    if step=='review':
        require_phase_gate(job['sop_state'],'review',job['source_sha256'])
        r=q.review(base,alignment,out,max_new_candidates=1)
        return {'status':'waiting_resource' if r['status']=='reviewing' else 'ok','reason':'candidate checkpoint; continue remaining review' if r['status']=='reviewing' else 'review finished','report':str(out/'review_report.json')}
    if step=='verify_review':
        r=q.review(base,alignment,out);q.verify_reviews(out,r)
        append_gate(job['sop_state'],8,[out/'review_result.json',*sorted(out.glob('candidate_*/review.json')),*sorted(out.glob('candidate_*/context_v2/*')),*sorted((out/'model_cache').glob('*.json'))])
        return {'status':'no_qualifying_clips' if r['status']=='no_qualifying_clips' else 'ok','report':str(out/'review_report.json')}
    if step=='export':
        require_phase_gate(job['sop_state'],'export',job['source_sha256'])
        r=q.export(base,alignment,out)
        return {'status':'waiting_quota' if r['status']=='daily_limit_reached' else 'ok','report':str(out/'review_report.json')}
    if step=='register':
        r=read(out/'review_report.json');q.verify_reviews(out,r)
        if r['status']!='complete' or not r['accepted']:raise ValueError('No complete export')
        # Existing final gate also verifies quota, decoded audio and source frames.
        from .gates import final_gate
        result=final_gate({**job,'output':str(out)})
        return {'status':'complete','result':result}
    raise ValueError('Unknown quality stage')
