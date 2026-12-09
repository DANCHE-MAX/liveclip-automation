"""Export completed independent-audio reviews through the unchanged quality gates."""
import json
from pathlib import Path
import subprocess
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from liveclip.policy import validate_candidate,validate_visual
from scripts.media_pipeline import probe,write_json

BASE=Path(__file__).resolve().parents[1]/'outputs/补齐50_20261120/独立音频复筛'


def finalize(folder):
    review=json.loads((folder/'review_report.json').read_text())
    if review['status']=='running':return
    destination=folder/'validated'
    if (destination/'review_report.json').exists():return
    source=Path(review['source']);duration=probe(source)['duration'];candidates=[];rejected=[]
    for evidence in sorted(folder.glob('[0-9]*.json')):
        data=json.loads(evidence.read_text());result=data.get('review') or {}
        if not(result.get('accept') is True and result.get('boundary_complete') is True and result.get('boundary_reason')):continue
        try:
            # One whole audio excerpt = exactly one segment, regardless of the
            # model's incidental numeric IDs. No text or timestamps are altered.
            candidate={**result['candidate'],'first_id':0,'last_id':0}
            clip=validate_candidate(candidate,[dict(id=0,start=data['start'],end=data['end'],text=data['asr']['text'])],duration)
            clip['visual_review']=validate_visual(result['visual_review'])
            clip.update(asr_evidence=str(evidence),boundary_review=result['boundary_reason'],end_method='observed_quiet_gap_up_to_half_second')
            candidates.append(clip)
        except (ValueError,KeyError,TypeError) as error:rejected.append({'evidence':str(evidence),'reason':str(error)})
    accepted=[]
    for clip in sorted(candidates,key=lambda c:(-c['information_score'],-c['completeness_score'],abs(c['end']-c['start']-18),c['filler_ratio'],c['start'])):
        if not any(clip['start']<c['end'] and clip['end']>c['start'] for c in accepted):accepted.append(clip)
    accepted.sort(key=lambda c:c['start']);destination.mkdir(exist_ok=True)
    if not accepted:return
    write_json(destination/'selection.json',{'clips':accepted})
    subprocess.run([sys.executable,str(Path(__file__).with_name('media_pipeline.py')),'render',str(source),
        '--output',str(destination/'clips'),'--selection',str(destination/'selection.json')],check=True)
    write_json(destination/'review_report.json',{'status':'complete','source':str(source),'accepted':accepted,'rejected':rejected,
        'source_review_status':review['status'],'method':'whole_excerpt_asr_and_visual_validation','source_timing':'actual_audio_excerpt_not_inferred_text_alignment'})
    print(folder.name,'rendered',len(accepted),flush=True)

if __name__=='__main__':
    for folder in sorted(BASE.iterdir()):
        if folder.is_dir() and (folder/'review_report.json').exists():finalize(folder)
