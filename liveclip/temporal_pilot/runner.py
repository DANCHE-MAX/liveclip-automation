"""Child process: one guarded stage, with no external delivery capabilities."""
import json
import os
from pathlib import Path
import signal
import sqlite3
import sys
import threading
import time
from .contracts import parse_job, MODEL, REVISION, STEPS
from .gates import read, check_caches, semantic_gate, review_gate, final_gate, reconcile_exports
from .store import Store
from liveclip.clipping_sop import digest, require_phase_gate
from liveclip.doubao_audio import atomic_json
from liveclip.source_runs import claim_owner, assert_owner
from liveclip.workflow_locks import check_control, hold_resources, WorkflowHeld
from liveclip.execution_recovery import RecoveryWait


def validate_source_journal(path,sha):
    from liveclip.clipping_sop import VERSION
    state=read(path)
    if state.get('version')!=VERSION or state.get('status') not in ('running','complete'):
        raise ValueError('Unrecognized or failed source journal')
    if len(state.get('steps',[]))<6 or any(not row.get('artifacts') for row in state['steps'][:6]):
        raise ValueError('Every source step requires actual evidence')
    require_phase_gate(path,'semantic',sha)


def validate_source(job):
    source=Path(job['source']); root=Path(job['root'])
    if digest(source)!=job['source_sha256']: raise ValueError('Source hash differs')
    validate_source_journal(job['sop_state'],job['source_sha256'])
    with sqlite3.connect('file:'+job['registry']+'?mode=ro',uri=True) as db:
        rows=db.execute("SELECT stream,peak FROM windows WHERE path=? AND sha256=? AND status='complete'",(str(source),job['source_sha256'])).fetchall()
    if not rows: raise ValueError('Complete original registration missing')
    from liveclip.daily_bundle import media_probe
    media=media_probe(source)
    if not media['audio'] or not media['video'] or not 358<=media['duration']<=365:
        raise ValueError('Original must contain full six-minute audio/video')
    return rows


def inspect_prior(job):
    # Fail closed on old formal reports. No new output is written into this tree.
    root=Path(job['root'])
    for p in (root/'outputs').rglob('review_report.json'):
        v=read(p)
        if v.get('source_sha256')==job['source_sha256']:
            raise ValueError('Source has a historical run; read-only reconciliation required')
    # Explicit legacy queue/manifest references also disqualify the source.
    needles=(job['source_sha256'],job['source'])
    for pattern in ('**/run_state.json','**/*queue*.json','**/resume_state.json','**/backfill_state.json'):
        for p in (root/'outputs').glob(pattern):
            text=p.read_text()
            if any(n in text for n in needles):
                from .acquisition_reference import verified_download_reference
                if not verified_download_reference(p,job):raise ValueError('Source referenced by legacy work queue')


def prepare(job):
    root=Path(job['root']); out=Path(job['output'])
    validate_source(job)
    store=Store(root)
    try: previous=store.get(job['id'])
    except ValueError: previous=None
    if previous:
        if previous['job']!=job: raise ValueError('Manifest changed')
        assert_owner(root/'data/source_runs.sqlite3',job['source_sha256'],MODEL,job['id'])
        return
    inspect_prior(job)
    if out.exists() and any(out.iterdir()): raise ValueError('Unadmitted output already exists')
    claim_owner(root/'data/source_runs.sqlite3',job['source_sha256'],MODEL,out,job['id'])
    store.register(job)
    out.mkdir(parents=True,exist_ok=True)
    atomic_json(out/'manifest.json',job)


def execute_step(job, step):
    if step not in STEPS: raise ValueError('Unknown step')
    root=Path(job['root'])
    if step=='register':
        from liveclip.media_lifecycle import enabled,resume_registered_delivery
        if enabled(root):
            completed=resume_registered_delivery(job)
            if completed is not None:return completed
    normalized=parse_job(job,root)
    if job!=normalized: raise ValueError('Job paths or identity changed')
    out=Path(job['output']); store=Store(root)
    try:
        from .discovery import check_execution
        check_execution(root)
        from liveclip.parallel_clipping import stage_slot,render_slot
        from contextlib import nullcontext
        with stage_slot(root,job['source_sha256']), (render_slot(root,lambda:check_execution(root)) if step=='export' else nullcontext()):
            check_execution(root)
            if step=='admit':
                prepare(job); result={'status':'ok'}
            else:
                saved=store.get(job['id'])
                if saved['job']!=job: raise ValueError('Job does not match local admission')
                assert_owner(root/'data/source_runs.sqlite3',job['source_sha256'],MODEL,job['id'])
                validate_source(job)
                check_control(root)
                if job.get('processor') in ('doubao_product_v1','speech_sentence_pause_v2'):
                    from .product_adapter import execute
                    result=execute(job,step)
                elif job.get('processor')=='audio_grounded_v1':
                    from .quality_adapter import execute
                    result=execute(job,step)
                elif step in ('semantic','review','export'):
                    check_caches(out)
                    from liveclip.doubao_clips import run, PIPELINE_REVISION
                    if PIPELINE_REVISION!=REVISION: raise ValueError('Pipeline revision changed')
                    path=out/'review_report.json'
                    if path.exists():
                        report=read(path)
                        if report.get('source_sha256')!=job['source_sha256'] or report.get('model')!=MODEL:
                            raise ValueError('Report identity differs')
                        if report.get('status') in ('failed','review_incomplete'):
                            raise ValueError('Failed/incomplete report requires reconciliation')
                        if step=='export':
                            reconcile_exports(report,out,root/'data/daily_clip_exports.sqlite3')
                            atomic_json(path,report)
                    report=run(Path(job['source']),out,registry=Path(job['registry']),phase=step,
                               sop_state=Path(job['sop_state']),request_interval=60,
                               execution_owner=job['id'],control_check=lambda:check_execution(root))
                    status=report['status']
                    if status=='no_qualifying_clips':
                        # Semantic empty result still needs source/receipt verification.
                        if step=='semantic': semantic_gate(job)
                        elif step=='review': review_gate(job)
                        result={'status':'no_qualifying_clips','report':str(path)}
                    elif status=='daily_limit_reached':result={'status':'waiting_quota','report':str(path)}
                    elif status in ('semantic_ready','review_ready','complete'):result={'status':'ok','report':str(path)}
                    else:result={'status':'needs_reconciliation','reason':status,'report':str(path)}
                elif step=='verify_semantic': semantic_gate(job); result={'status':'ok'}
                elif step=='verify_review': review_gate(job); result={'status':'ok'}
                else: result={'status':'complete','result':final_gate(job)}
            store.update(job['id'],result['status'],{'step':step,**result})
            return result
    except RecoveryWait as exc:
        result={'status':'waiting_resource','reason':str(exc),'recovery_not_before':exc.not_before}
        store.update(job['id'],result['status'],{'step':step,**result});return result
    except (WorkflowHeld,BlockingIOError):
        return {'status':'waiting_resource','reason':'Paused or clipping resource busy'}
    except Exception as exc:
        # Error class only: provider text could contain credentials. Detailed evidence stays local.
        result={'status':'blocked_input' if step=='admit' else 'needs_reconciliation',
                'reason':type(exc).__name__+': '+str(exc)[:400]}
        try:store.update(job['id'],result['status'],{'step':step,**result})
        except ValueError:pass
        return result


def parent_watchdog(parent):
    started=time.monotonic()
    while True:
        time.sleep(2)
        if os.getppid()!=parent or time.monotonic()-started>1800:
            os.killpg(os.getpgrp(),signal.SIGKILL)


def main():
    parent=os.getppid()
    threading.Thread(target=parent_watchdog,args=(parent,),daemon=True).start()
    envelope=json.loads(sys.stdin.read())
    result=execute_step(envelope['job'],envelope['step'])
    atomic_json(Path(envelope['result_path']),result)

if __name__=='__main__':main()
