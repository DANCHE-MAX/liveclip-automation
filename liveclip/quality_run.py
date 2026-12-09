"""Explicit, resumable quality comparison. Completed baseline is immutable."""
import argparse,base64,hashlib,json,math,subprocess,sys,wave
from pathlib import Path
from .quality_pipeline import VERSION,windows,resolve,choose,repair_bounds
from .doubao_audio import atomic_json,review_cached
from .clipping_sop import digest
from .model import Client
from .policy import validate_candidate,validate_visual
from .workflow_locks import hold_resources,check_control
from .temporal_pilot.gates import read,check_caches,receipt_for,reconcile_exports
from . import doubao_clips as old
from . import llm_prompts, semantic_units

ROOT=Path(__file__).resolve().parents[1]
SELECT='''从下列本地逐词识别的直播内容中选最多2段可独立理解的完整商品讲解，每段不超过28秒。覆盖本窗口有价值的内容，不凑数。允许一个讲清楚的核心卖点；避免价格促销、物流、闲聊和半句话。文字可能识别错误，不要改写或发明词。只返回开头和结尾的词id，禁止自己估算时间。开头不依赖前文，结尾必须讲完，不能在因为/但是/虽然等从句中间结束。semantic_complete仅在完整时为true。reason解释其完整性和价值。'''
SCHEMA={'type':'object','properties':{'clips':{'type':'array','items':{'type':'object','properties':{'first_id':{'type':'integer'},'last_id':{'type':'integer'},'semantic_complete':{'type':'boolean'},'reason':{'type':'string'}},'required':['first_id','last_id','semantic_complete','reason'],'additionalProperties':False}}},'required':['clips'],'additionalProperties':False}
EXACT=old.EXACT_PROMPT.replace('至少两个具体商品事实','至少一个讲解充分、具体且有用的商品事实；单一核心卖点讲清楚可以通过，不能以事实数量不足两个拒绝')

def check_runtime():
    from .temporal_pilot.discovery import check_execution
    check_execution(ROOT)

def prepared(baseline,alignment,out):
    baseline=Path(baseline).resolve();out=Path(out).resolve();alignment=Path(alignment).resolve()
    r=read(baseline/'review_report.json');local=read(alignment);source=Path(r['source'])
    if local.get('status')!='complete' or local.get('source_sha256')!=digest(source) or local.get('audio_sha256')!=digest(baseline/'source_audio.wav'):
        raise ValueError('Alignment identity differs from source')
    duration=old.probe(source)['duration']
    with wave.open(str(baseline/'source_audio.wav')) as wav:audio_duration=wav.getnframes()/wav.getframerate()
    if abs(audio_duration-duration)>.2:raise ValueError('Source audio coverage differs')
    from .asr_validation import validate_alignment
    validate_alignment(local,duration)
    words=[];previous=0
    for w in local['words']:
        if not isinstance(w.get('word'),str) or not math.isfinite(w['start']) or not math.isfinite(w['end']) or not 0<=w['start']<=w['end']<=duration+.1 or w['start']<previous-.1:
            raise ValueError('Invalid grounded words')
        previous=w['start']
        if w['end']>w['start'] and w['word'].strip():words.append({**w,'id':len(words)})
    if not words:raise ValueError('No recognized speech')
    identity={'version':VERSION,'source_sha256':r['source_sha256'],'baseline_report_sha256':digest(baseline/'review_report.json'),'alignment_sha256':digest(alignment),'source':str(source),'model':r['model'],'duration':duration,'audio_duration':audio_duration}
    out.mkdir(parents=True,exist_ok=True)
    p=out/'identity.json'
    if p.exists():
        previous_identity=read(p)
        for key in ('llm_system_policy','llm_system_hashes','semantic_policy'):
            if key in previous_identity:identity[key]=previous_identity[key]
        llm_prompts.for_output(out,'selection')
        if previous_identity!=identity:raise ValueError('Quality run identity changed')
    else:
        identity.update(llm_system_policy=llm_prompts.POLICY,llm_system_hashes=llm_prompts.hashes())
        if (out/'semantic_policy.json').exists():
            if read(out/'semantic_policy.json')!={'policy':semantic_units.POLICY}:raise ValueError('Unknown semantic policy')
            identity['semantic_policy']=semantic_units.POLICY
            identity['llm_system_hashes']=llm_prompts.hashes(semantic_units.POLICY)
    atomic_json(p,identity)
    gaps=read(baseline/'quiet_gaps.json')
    if (out/'quiet_gaps.json').exists() and read(out/'quiet_gaps.json')!=gaps:raise ValueError('Gap evidence changed')
    atomic_json(out/'quiet_gaps.json',gaps)
    if semantic_units.active(identity):words=semantic_units.annotate(words,local['segments'])
    return r,words,identity

def selection_input(part,identity):
    return semantic_units.prompt(part) if semantic_units.active(identity) else SELECT+'\n'+json.dumps(part,ensure_ascii=False)

def selected_choice(c,part,identity):
    if semantic_units.active(identity):return {**semantic_units.resolve(c,part,identity['duration']),'timing_method':identity['semantic_policy']}
    return resolve(c,part,identity['duration'])

def selection(baseline,alignment,out):
    r,words,identity=prepared(baseline,alignment,out);out=Path(out);check_caches(out)
    path=out/'selection.json'
    if path.exists():
        result=read(path);verify_selection(result,words,out,identity);return result
    client=Client('doubao');rows=[];coverage=[];rejected=[]
    for index,(a,b) in enumerate(windows(identity['duration'])):
        part=semantic_units.window_words(words,a,b) if semantic_units.active(identity) else [w for w in words if a<=w['start']<b]
        entry={'window':index,'start':a,'end':b,'word_count':len(part)}
        if part:
            prompt=selection_input(part,identity)
            decision=review_cached(client,prompt,None,out/'model_cache',max_output_tokens=2000,schema=semantic_units.SCHEMA if semantic_units.active(identity) else SCHEMA,min_interval_seconds=60,before_submit=check_runtime,system_prompt=llm_prompts.for_output(out,'selection'))
            if not isinstance(decision.get('clips'),list) or len(decision['clips'])>2:raise ValueError('Invalid window selection')
            entry['receipt']=str(selection_receipt(out,decision,prompt));entry['decision']=decision
            for c in decision['clips']:
                try:rows.append({**selected_choice(c,part,identity),'window':index})
                except ValueError as e:rejected.append({'window':index,'choice':c,'reason':str(e)})
        else:entry['status']='no_recognized_words'
        coverage.append(entry);atomic_json(out/'coverage.partial.json',coverage)
        print(json.dumps({'window_completed':index,'of':len(windows(identity['duration']))}),flush=True)
    result={**identity,'coverage':coverage,'rejected':rejected,'candidates':[{**c,'candidate_index':i,'semantic_evidence':c['reason']} for i,c in enumerate(choose(rows))]}
    atomic_json(path,result);return result

def selection_receipt(out,decision,prompt):
    for p in (out/'model_cache').glob('*.json'):
        r=read(p)
        if r.get('status')=='complete' and r.get('decision')==decision and r.get('audio_sha256') is None and r.get('prompt_sha256')==hashlib.sha256(prompt.encode()).hexdigest() and r.get('system_prompt_sha256')==llm_prompts.sha_for_output(out,'selection'):return p
    raise ValueError('Window lacks matching request receipt')

def verify_selection(result,words,out,identity):
    if any(result.get(k)!=v for k,v in identity.items()):raise ValueError('Selection identity differs')
    expected=windows(identity['duration']);coverage=result.get('coverage',[])
    if [(c['start'],c['end']) for c in coverage]!=expected:raise ValueError('Incomplete full-source coverage')
    rows=[];rejected=[]
    for index,((a,b),entry) in enumerate(zip(expected,coverage)):
        part=semantic_units.window_words(words,a,b) if semantic_units.active(identity) else [w for w in words if a<=w['start']<b]
        if entry['window']!=index or entry['word_count']!=len(part):raise ValueError('Coverage differs')
        if not part:
            if entry.get('status')!='no_recognized_words':raise ValueError('Empty window unknown')
            continue
        decision=entry['decision']
        receipt=selection_receipt(out,decision,selection_input(part,identity))
        if receipt.resolve()!=Path(entry['receipt']).resolve():raise ValueError('Window receipt changed')
        if not isinstance(decision.get('clips'),list) or len(decision['clips'])>2:raise ValueError('Invalid selection')
        for c in decision['clips']:
            try:rows.append({**selected_choice(c,part,identity),'window':index})
            except ValueError as e:rejected.append({'window':index,'choice':c,'reason':str(e)})
    candidates=[{**c,'candidate_index':i,'semantic_evidence':c['reason']} for i,c in enumerate(choose(rows))]
    if candidates!=result['candidates'] or rejected!=result['rejected']:raise ValueError('Candidate admission changed')

def exact_review(source,out,c,index):
    raise RuntimeError('Legacy quality review requires explicit Doubao Speech migration')
    folder=out/f'candidate_{index:02d}';folder.mkdir(exist_ok=True)
    bounds={'source_sha256':digest(source),'start':c['start'],'end':c['end']}
    if (folder/'bounds.json').exists() and read(folder/'bounds.json')!=bounds:raise ValueError('Attempt media identity changed')
    atomic_json(folder/'bounds.json',bounds);ffmpeg=old.imageio_ffmpeg.get_ffmpeg_exe();duration=c['end']-c['start']
    # Interrupted media extraction is local-only; incomplete artifacts are not paid evidence.
    if not (folder/'media.json').exists():
        if (folder/'review.json').exists():raise ValueError('Review without media proof')
        subprocess.run([ffmpeg,'-v','error','-y','-ss',str(c['start']),'-i',str(source),'-t',str(duration),'-vn','-ac','1','-ar','16000','-c:a','pcm_s16le',str(folder/'audio.wav')],check=True)
        for f in folder.glob('*.jpg'):f.unlink()
        subprocess.run([ffmpeg,'-v','error','-ss',str(c['start']),'-i',str(source),'-t',str(duration),'-vf','fps=1,scale=384:-2',str(folder/'%03d.jpg')],check=True)
        atomic_json(folder/'media.json',{'audio':digest(folder/'audio.wav'),'frames':{f.name:digest(f) for f in sorted(folder.glob('*.jpg'))}})
    media=read(folder/'media.json');frames=sorted(folder.glob('*.jpg'))
    if media!={'audio':digest(folder/'audio.wav'),'frames':{f.name:digest(f) for f in frames}} or len(frames)<max(1,math.floor(duration)):raise ValueError('Media proof mismatch')
    images=['data:image/jpeg;base64,'+base64.b64encode(f.read_bytes()).decode() for f in frames]
    exact=review_cached(Client('doubao'),EXACT+'\n实际时长：'+str(duration),folder/'audio.wav',out/'model_cache',images,max_output_tokens=4000,schema=old.EXACT_SCHEMA,min_interval_seconds=60,before_submit=check_runtime,system_prompt=llm_prompts.for_output(out,'exact'))
    if read(out/'identity.json').get('semantic_policy')=='grounded_units_v5':
        try:check_exact_consistency(exact,c,read(out/'identity.json')['duration'])
        except old.ReviewIncomplete:raise
        except ValueError:
            atomic_json(folder/'initial_inconsistent_exact.json',exact)
            exact=review_cached(Client('doubao'),exact_correction_prompt(exact,duration),folder/'audio.wav',out/'model_cache',images,max_output_tokens=4000,schema=old.EXACT_SCHEMA,min_interval_seconds=60,before_submit=check_runtime,system_prompt=llm_prompts.for_output(out,'exact'))
            try:check_exact_consistency(exact,c,read(out/'identity.json')['duration'])
            except ValueError as error:
                atomic_json(folder/'failed_exact_correction.json',exact)
                raise old.ReviewIncomplete('Bounded exact consistency correction failed: '+str(error)) from error
    atomic_json(folder/'review.json',exact)
    return exact,media

def assess(exact,c,duration):
    old.require_boundary(exact)
    for key in ('candidate','visual_review'):
        if not isinstance(exact.get(key),dict) or not set(old.EXACT_SCHEMA['properties'][key]['required']).issubset(exact[key]):raise old.ReviewIncomplete('Incomplete exact evidence')
    clip=validate_candidate({**exact['candidate'],'first_id':0,'last_id':0},[{'id':0,'start':c['start'],'end':c['end'],'text':exact['transcript']}],duration,min_facts=1)
    return {**clip,'visual_review':validate_visual(exact['visual_review']),'semantic_evidence':c['reason'],'timing_method':'local_word_ids_then_exact_review','end_method':'exact_audio_review'}

def review(baseline,alignment,out,max_new_candidates=None):
    selected=selection(baseline,alignment,out);out=Path(out);source=Path(selected['source']);path=out/'review_report.json'
    report=read(path) if path.exists() else {'status':'reviewing','source':str(source),'source_sha256':selected['source_sha256'],'source_duration':selected['duration'],'model':selected['model'],'quality_version':VERSION,'accepted':[],'rejected':[],'processed':[],'attempts':[]}
    if report['status']!='reviewing':
        if not (out/'review_result.json').exists():
            if report['status'] not in ('review_ready','no_qualifying_clips'):raise ValueError('Missing immutable review result')
            verify_reviews(out,report);atomic_json(out/'review_result.json',report)
        return report
    gaps=read(Path(baseline)/'quiet_gaps.json')
    newly_processed=0
    for original in selected['candidates']:
        key=original['candidate_index']
        if key in report['processed']:continue
        if max_new_candidates is not None and newly_processed>=max_new_candidates:
            atomic_json(path,report);return report
        newly_processed+=1
        if any(max(original['start'],c['start'])<min(original['end'],c['end']) for c in report['accepted']):
            report['rejected'].append({'candidate_index':key,'reason':'Overlap with accepted clip'});report['processed'].append(key);atomic_json(path,report);continue
        c=original
        for attempt in range(2):
            index=key*2+attempt;exact,media=exact_review(source,out,c,index)
            context_repair=None
            from . import context_semantics as context
            modern=semantic_units.active(selected)
            if modern:decision,words=context.check(source,out,c,index,alignment,selected['duration'])
            record={'candidate':key,'attempt':attempt,'media_index':index,'start':c['start'],'end':c['end']}
            try:
                clip=assess(exact,c,selected['duration'])
                from . import context_semantics as context
                if not modern:decision,words=context.check(source,out,c,index,alignment,selected['duration'])
                try:context.verify(out,c,index)
                except old.ReviewIncomplete:raise
                except ValueError:
                    if attempt==0:
                        try:context_repair=context.repair_plan(out,original,index,selected['duration'])
                        except old.ReviewIncomplete:raise
                        except ValueError:pass
                    raise
                if any(max(clip['start'],x['start'])<min(clip['end'],x['end']) for x in report['accepted']):raise ValueError('Repaired candidate overlaps accepted speech')
                clip.update(candidate_index=index);report['accepted'].append(clip);record['status']='accepted'
                report['attempts'].append(record);break
            except old.ReviewIncomplete:raise
            except ValueError as e:
                record.update(status='rejected',reason=str(e));report['attempts'].append(record)
                if modern and attempt==0 and context_repair is None and (exact.get('boundary_complete') is False or semantic_units.outcome(decision) is False):
                    try:context_repair=context.repair_plan(out,original,index,selected['duration'])
                    except old.ReviewIncomplete:raise
                    except ValueError:pass
                if attempt==0 and context_repair is not None:
                    c=context_repair;continue
                if not modern and attempt==0 and exact.get('boundary_complete') is False:
                    try:c=repair_bounds(original,gaps,selected['duration'])
                    except ValueError:pass
                    else:continue
                report['rejected'].append(record);break
        report['processed'].append(key);atomic_json(path,report)
        print(json.dumps({'candidate_completed':key,'accepted':len(report['accepted'])}),flush=True)
    report['status']='review_ready' if report['accepted'] else 'no_qualifying_clips';atomic_json(out/'review_result.json',report);atomic_json(path,report);return report

def export(baseline,alignment,out):
    out=Path(out);report=review(baseline,alignment,out)
    if report['status']=='no_qualifying_clips':return report
    verify_reviews(out,report)
    from .daily_clip_limit import DailyClipLimit
    quota=DailyClipLimit(ROOT/'data/daily_clip_exports.sqlite3')
    reconcile_exports(report,out,quota.path)
    old._export_phase(report,Path(report['source']),out,quota,control_check=check_runtime)
    atomic_json(out/'review_report.json',report)
    return report

def verify_reviews(out,report):
    selection=read(out/'selection.json');gaps=read(out/'quiet_gaps.json')
    for field in ('source','source_sha256','model'):
        if report.get(field)!=selection.get(field):raise ValueError('Review source identity differs')
    if report.get('quality_version')!=VERSION or report.get('source_duration')!=selection.get('duration'):raise ValueError('Review policy or duration differs')
    snapshot=out/'review_result.json'
    if snapshot.exists():
        frozen=read(snapshot)
        for field in ('rejected','attempts','processed'):
            if report.get(field)!=frozen.get(field):raise ValueError('Frozen review evidence changed')
        if len(report['accepted'])!=len(frozen['accepted']) or any(any(actual.get(k)!=v for k,v in approved.items()) for actual,approved in zip(report['accepted'],frozen['accepted'])):raise ValueError('Frozen accepted evidence changed')
    ids=[c['candidate_index'] for c in selection['candidates']]
    if report['processed']!=ids:raise ValueError('Not all candidates reviewed')
    by_id={c['candidate_index']:c for c in selection['candidates']}
    outcomes={}
    for record in report['attempts']:
        key=record['candidate'];attempt=record['attempt']
        if key not in by_id or attempt not in (0,1) or record['media_index']!=key*2+attempt or (key,attempt) in outcomes:raise ValueError('Invalid or repeated attempt')
        c=by_id[key]
        if attempt:
            previous=outcomes.get((key,0))
            if not previous:raise ValueError('Repair without previous attempt')
            from . import context_semantics as context
            ctx=out/f'candidate_{key*2:02d}'/context.DIRECTORY/'decision.json'
            if ctx.exists():
                decision,words=context.verify(out,c,key*2,require_pass=False)
                try:context.verify(out,c,key*2)
                except old.ReviewIncomplete:raise
                except ValueError:pass
                else:
                    if not (semantic_units.active(selection) and previous['boundary_complete'] is False):raise ValueError('Repair without failed context')
                c=context.verify_plan(out,c,key*2,report['source_duration'])
            else:
                if previous['boundary_complete'] is not False:raise ValueError('Repair without failed boundary')
                if gaps is None:raise ValueError('Repair gaps missing')
                c=repair_bounds(c,gaps,report['source_duration'])
        if (record['start'],record['end'])!=(c['start'],c['end']):raise ValueError('Attempt interval changed')
        folder=out/f"candidate_{record['media_index']:02d}";exact=read(folder/'review.json')
        bounds=read(folder/'bounds.json')
        if selection.get('semantic_policy')=='grounded_units_v5':verify_exact_consistency(out,folder,exact,c,selection['duration'])
        if bounds!={'source_sha256':report['source_sha256'],'start':c['start'],'end':c['end']}:raise ValueError('Attempt bounds changed')
        frames=sorted(folder.glob('*.jpg'));media=read(folder/'media.json')
        if media!={'audio':digest(folder/'audio.wav'),'frames':{f.name:digest(f) for f in frames}} or len(frames)<max(1,math.floor(c['end']-c['start'])):raise ValueError('Attempt media changed')
        images=['data:image/jpeg;base64,'+base64.b64encode(f.read_bytes()).decode() for f in frames]
        receipt_for(out,exact,media['audio'],[hashlib.sha256(s.encode()).hexdigest() for s in images],expected_system_sha=llm_prompts.sha_for_output(out,'exact'))
        outcomes[(key,attempt)]=exact
        try:
            assess(exact,c,report['source_duration'])
            from . import context_semantics as context
            context.verify(out,c,record['media_index'])
        except old.ReviewIncomplete:raise
        except ValueError as e:
            if record['status']!='rejected' or record['reason']!=str(e):raise ValueError('Rejection does not match evidence')
        else:
            if record['status']=='rejected':
                prior=[x for x in report['accepted'] if x['candidate_index']//2<key]
                if record.get('reason')!='Repaired candidate overlaps accepted speech' or not any(max(c['start'],x['start'])<min(c['end'],x['end']) for x in prior):raise ValueError('Unproven rejection')
            elif record['status']!='accepted' or not any(x['candidate_index']==record['media_index'] for x in report['accepted']):raise ValueError('Missing accepted outcome')
    accepted_ids=[x['candidate_index'] for x in report['accepted']]
    if len(accepted_ids)!=len(set(accepted_ids)) or any(not any(r['media_index']==i and r['status']=='accepted' for r in report['attempts']) for i in accepted_ids):raise ValueError('Accepted outcome lacks unique attempt')
    for key in ids:
        records=[x for x in report['attempts'] if x['candidate']==key]
        if records:
            if [r['attempt'] for r in records]!=list(range(len(records))):raise ValueError('Attempt sequence differs')
            last=records[-1]
            if last['status']=='rejected' and last not in report['rejected']:raise ValueError('Missing final rejection')
            if last['status']=='accepted' and last['media_index'] not in accepted_ids:raise ValueError('Missing final acceptance')
        if not records:
            if {'candidate_index':key,'reason':'Overlap with accepted clip'} not in report['rejected']:raise ValueError('Missing overlap rejection')
            c=by_id[key];prior=[x for x in report['accepted'] if x['candidate_index']//2<key]
            if not any(max(c['start'],x['start'])<min(c['end'],x['end']) for x in prior):raise ValueError('Unreviewed candidate')
    for c in report['accepted']:
        from . import context_semantics as context
        context.verify(out,c,c['candidate_index'])
        folder=out/f"candidate_{c['candidate_index']:02d}";exact=read(folder/'review.json');bounds=read(folder/'bounds.json')
        if bounds!={'source_sha256':report['source_sha256'],'start':c['start'],'end':c['end']}:raise ValueError('Accepted interval changed')
        expected=assess(exact,{'start':c['start'],'end':c['end'],'reason':by_id[c['candidate_index']//2]['reason']},report['source_duration'])
        if any(c.get(k)!=v for k,v in expected.items()):raise ValueError('Accepted decision changed')
        images=['data:image/jpeg;base64,'+base64.b64encode(f.read_bytes()).decode() for f in sorted(folder.glob('*.jpg'))]
        receipt_for(out,exact,digest(folder/'audio.wav'),[hashlib.sha256(s.encode()).hexdigest() for s in images],expected_system_sha=llm_prompts.sha_for_output(out,'exact'))

def main():
    p=argparse.ArgumentParser();p.add_argument('phase',choices=['select','review','export']);p.add_argument('--baseline',type=Path,required=True);p.add_argument('--alignment',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    manifest=read(a.baseline/'manifest.json')
    from .source_runs import assert_owner
    from .temporal_pilot.runner import validate_source
    validate_source(manifest);assert_owner(ROOT/'data/source_runs.sqlite3',manifest['source_sha256'],manifest['model'],manifest['id'])
    with hold_resources(ROOT,['clipping'],manifest['id']):
        check_runtime()
        result={'select':selection,'review':review,'export':export}[a.phase](a.baseline,a.alignment,a.output)
        print(json.dumps({'status':result.get('status','selected'),'accepted':len(result.get('accepted',[]))}),flush=True)
if __name__=='__main__':main()


def check_exact_consistency(exact,c,duration):
    if exact.get('accept') is not False:return
    # Diagnostic only: never return a publishable candidate from this check.
    try:assess({**exact,'accept':True},c,duration)
    except old.ReviewIncomplete:raise
    except ValueError:return
    raise ValueError('Contradictory exact total: accept=false while all required detailed checks pass')

def exact_correction_prompt(previous,duration):
    return EXACT+'\nActual duration: '+str(duration)+'\nPrevious response contradicts itself: accept=false but boundary/content/visual checks all pass. Re-audit the attached actual media once, preserving all thresholds. Do not flip the total just to pass; if rejected, identify the actual failing detailed check and source evidence. Return full JSON. Previous response: '+json.dumps(previous,ensure_ascii=False)

def verify_exact_consistency(out,folder,exact,c,duration):
    check_exact_consistency(exact,c,duration)
    path=folder/'initial_inconsistent_exact.json'
    if not path.exists():return
    first=read(path)
    try:check_exact_consistency(first,c,duration)
    except old.ReviewIncomplete:raise
    except ValueError:pass
    else:raise ValueError('Exact correction without contradiction')
    audio_hash=digest(folder/'audio.wav');images=['data:image/jpeg;base64,'+base64.b64encode(f.read_bytes()).decode() for f in sorted(folder.glob('*.jpg'))];image_hashes=[hashlib.sha256(s.encode()).hexdigest() for s in images]
    for decision,prompt in ((first,EXACT+'\n实际时长：'+str(c['end']-c['start'])),(exact,exact_correction_prompt(first,c['end']-c['start']))):
        path=receipt_for(out,decision,audio_hash,image_hashes,expected_system_sha=llm_prompts.sha_for_output(out,'exact'))
        if read(path)['prompt_sha256']!=hashlib.sha256(prompt.encode()).hexdigest():raise ValueError('Exact correction receipt prompt differs')
