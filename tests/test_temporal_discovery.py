import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from liveclip.download_registry import DownloadRegistry
from liveclip.clipping_sop import StepJournal, REQUIRED_CHECKS


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.registry=DownloadRegistry(self.root/'data/downloaded_windows.sqlite3')
        self.now=1000;self.calls=[]

    def detector(self):
        from liveclip.temporal_pilot.discovery import Discovery
        def submit(path):
            from liveclip.temporal_pilot.contracts import identity
            value=json.loads(path.read_text());self.calls.append(value)
            return {'status':'submitted','id':identity(value['source_sha256'],value['model'])}
        return Discovery(self.root,clock=lambda:self.now,submit=submit)

    def video(self,name='a'):
        source=self.root/(name+'.mp4');source.write_bytes(name.encode())
        self.registry.register_existing(name,'2026-12-03T00:00:00+00:00',source)
        sha=hashlib.sha256(source.read_bytes()).hexdigest()
        proof=self.root/(name+'-proof.json');proof.write_text(json.dumps({'source_sha256':sha}))
        journal=StepJournal(self.root/(name+'-steps.json'))
        for step in range(1,7):journal.record(step,{k:True for k in REQUIRED_CHECKS[step]},[proof])
        return source,journal.path,sha

    def scan(self,d):
        with patch('liveclip.daily_bundle.media_probe',return_value={'duration':360,'audio':True,'video':True}):
            return d.scan()

    def test_new_handoff_uses_quality_processor_and_old_handoff_stays_frozen(self):
        d=self.detector();source,sop,sha=self.video();manifest=Path(d.handoff(source,sop))
        value=json.loads(manifest.read_text())
        self.assertEqual(value['processor'],'speech_sentence_pause_v2')
        self.assertEqual(d.handoff(source,sop),str(manifest))
        value.pop('processor');manifest.write_text(json.dumps(value))
        before=manifest.read_bytes();d.handoff(source,sop)
        self.assertEqual(manifest.read_bytes(),before)

    def test_history_is_baselined_and_mode_survives_restart(self):
        source,sop,sha=self.video();d=self.detector();self.scan(d)
        d.handoff(source,sop);d.set_mode('auto');self.now+=61;self.scan(self.detector())
        self.assertEqual(self.calls,[]);self.assertEqual(d.status()['mode'],'auto')
        self.assertEqual(d.status()['counts'].get('historical'),1)

    def test_only_detect_validates_without_admitting_or_submitting(self):
        d=self.detector();self.scan(d);source,sop,sha=self.video();d.handoff(source,sop)
        self.scan(d);self.now+=61;self.scan(d)
        self.assertEqual(d.status()['counts'].get('ready'),1);self.assertEqual(self.calls,[])
        self.assertFalse((self.root/'data/source_runs.sqlite3').exists())
        d.set_mode('auto');self.scan(d);self.scan(self.detector())
        self.assertEqual(len(self.calls),1)

    def test_download_requires_handoff_and_stable_complete_file(self):
        d=self.detector();self.scan(d);source,sop,sha=self.video();d.set_mode('auto')
        self.scan(d);self.now+=61;self.scan(d)
        self.assertEqual(self.calls,[]);self.assertEqual(d.status()['counts'].get('waiting_handoff'),1)
        d.handoff(source,sop);source.write_bytes(b'changed')
        self.scan(d);self.now+=61;self.scan(d)
        self.assertEqual(self.calls,[]);self.assertEqual(d.status()['counts'].get('blocked'),1)

    def test_one_broken_manifest_does_not_stop_other_sources(self):
        d=self.detector();self.scan(d)
        a,sa,ha=self.video('a');b,sb,hb=self.video('b')
        pa=d.handoff(a,sa);d.handoff(b,sb);Path(pa).write_text('{bad')
        d.set_mode('auto');self.scan(d);self.now+=61;self.scan(d)
        self.assertEqual(len(self.calls),1);self.assertEqual(self.calls[0]['source_sha256'],hb)

    def test_unknown_submission_retries_same_identity_after_restart(self):
        d=self.detector();self.scan(d);source,sop,sha=self.video();d.handoff(source,sop)
        d.set_mode('auto');self.scan(d);self.now+=61
        def timeout(path):
            self.calls.append(json.loads(path.read_text()));raise TimeoutError('lost response')
        d.submit=timeout;self.scan(d);self.assertEqual(d.status()['counts'].get('submission_unknown'),1)
        self.scan(self.detector());self.assertEqual(len(self.calls),2)
        self.assertEqual(self.calls[0],self.calls[1])

    def test_pause_blocks_new_and_existing_tasks_but_detect_allows_existing(self):
        from liveclip.temporal_pilot.discovery import check_execution
        from liveclip.workflow_locks import WorkflowHeld
        d=self.detector();self.scan(d);source,sop,sha=self.video();d.handoff(source,sop)
        d.set_mode('paused');self.scan(d);self.now+=61;self.scan(d)
        with self.assertRaises(WorkflowHeld):check_execution(self.root)
        self.assertEqual(self.calls,[])
        d.set_mode('detect');check_execution(self.root)

    def test_invalid_mode_and_missing_registry_fail_closed(self):
        d=self.detector()
        with self.assertRaises(ValueError):d.set_mode('typo')
        self.registry.path.unlink()
        with self.assertRaises(Exception):self.scan(d)
        self.assertEqual(self.calls,[])

    def test_handoff_rejects_failed_or_unregistered_source(self):
        d=self.detector();self.scan(d);source,sop,sha=self.video()
        v=json.loads(sop.read_text());v['status']='failed';sop.write_text(json.dumps(v))
        with self.assertRaises(Exception):d.handoff(source,sop)

    def test_pausing_between_validation_and_submission_prevents_submit(self):
        d=self.detector();self.scan(d);source,sop,sha=self.video();d.handoff(source,sop)
        d.set_mode('auto');self.scan(d);self.now+=61
        from liveclip.temporal_pilot.runner import validate_source
        def validate(job):
            result=validate_source(job);d.set_mode('paused');return result
        with patch('liveclip.temporal_pilot.discovery.validate_source',side_effect=validate):self.scan(d)
        self.assertEqual(self.calls,[])

    def test_actual_runner_obeys_discovery_pause_before_admission(self):
        from liveclip.temporal_pilot.runner import execute_step
        from liveclip.temporal_pilot.contracts import parse_job
        d=self.detector();self.scan(d);source,sop,sha=self.video()
        manifest=d.handoff(source,sop);job=parse_job(json.loads(Path(manifest).read_text()),self.root)
        d.set_mode('paused')
        with patch('liveclip.daily_bundle.media_probe',return_value={'duration':360,'audio':True,'video':True}):
            result=execute_step(job,'admit')
        self.assertEqual(result['status'],'waiting_resource')
        self.assertFalse((self.root/'data/source_runs.sqlite3').exists())

    def test_read_access_time_change_does_not_block_unchanged_video(self):
        import os
        d=self.detector();self.scan(d);source,sop,sha=self.video();d.handoff(source,sop)
        self.scan(d);self.now+=61
        from liveclip.temporal_pilot.runner import validate_source
        def validate(job):
            result=validate_source(job);s=source.stat();os.utime(source,ns=(s.st_atime_ns+2000000000,s.st_mtime_ns));return result
        with patch('liveclip.temporal_pilot.discovery.validate_source',side_effect=validate):self.scan(d)
        self.assertEqual(d.status()['counts'].get('ready'),1)

    def test_submit_receives_frozen_validated_manifest(self):
        d=self.detector();self.scan(d);source,sop,sha=self.video();inbox=Path(d.handoff(source,sop))
        self.scan(d);self.now+=61;d.set_mode('auto');received=[]
        def submit(path):
            original=json.loads(inbox.read_text());inbox.write_text(json.dumps({**original,'source_sha256':'f'*64}))
            value=json.loads(path.read_text());received.append(value)
            from liveclip.temporal_pilot.contracts import identity
            return {'status':'submitted','id':identity(value['source_sha256'],value['model'])}
        d.submit=submit;self.scan(d)
        self.assertEqual(received[0]['source_sha256'],sha)
        self.assertEqual(d.status()['counts'].get('submitted'),1)

    def test_missing_paused_database_or_mode_never_resumes(self):
        from liveclip.temporal_pilot.discovery import check_execution
        from liveclip.workflow_locks import WorkflowHeld
        d=self.detector();d.set_mode('paused');d.path.unlink()
        with self.assertRaises(WorkflowHeld):check_execution(self.root)
        with self.assertRaises(Exception):self.detector()

    def test_missing_mode_row_never_reinitialized(self):
        from liveclip.temporal_pilot.discovery import check_execution
        from liveclip.workflow_locks import WorkflowHeld
        d=self.detector();d.set_mode('paused')
        with d.db() as db:db.execute("DELETE FROM settings WHERE name='mode'")
        with self.assertRaises(Exception):self.detector()
        with self.assertRaises(WorkflowHeld):check_execution(self.root)

    def test_unobserved_records_are_baselined_after_registry_outage(self):
        d=self.detector();self.scan(d);saved=self.registry.path.read_bytes();self.registry.path.unlink()
        with self.assertRaises(Exception):self.scan(d)
        self.registry.path.write_bytes(saved);source,sop,sha=self.video();d.handoff(source,sop)
        d.set_mode('auto');self.scan(d);self.now+=61;self.scan(d)
        self.assertEqual(self.calls,[]);self.assertEqual(d.status()['counts'].get('historical'),1)

    def test_unobserved_records_are_baselined_after_registry_replacement(self):
        d=self.detector();self.scan(d);source,sop,sha=self.video();d.handoff(source,sop)
        saved=self.registry.path.read_bytes();self.registry.path.rename(self.registry.path.with_suffix('.old'))
        self.registry.path.write_bytes(saved);d.set_mode('auto');self.scan(d);self.now+=61;self.scan(d)
        self.assertEqual(self.calls,[]);self.assertEqual(d.status()['counts'].get('historical'),1)

    def test_handoff_and_worker_require_actual_proofs_for_every_step(self):
        from liveclip.temporal_pilot.runner import validate_source
        from liveclip.temporal_pilot.contracts import parse_job, MODEL, REVISION
        d=self.detector();self.scan(d);source,sop,sha=self.video()
        state=json.loads(sop.read_text());state['steps'][0]['artifacts']=[];sop.write_text(json.dumps(state))
        with self.assertRaises(Exception):d.handoff(source,sop)
        job=parse_job({'source':str(source),'source_sha256':sha,'sop_state':str(sop),'model':MODEL,'pipeline_revision':REVISION},self.root)
        with patch('liveclip.daily_bundle.media_probe',return_value={'duration':360,'audio':True,'video':True}):
            with self.assertRaises(Exception):validate_source(job)

    def test_noncanonical_handoff_journal_is_not_submitted(self):
        d=self.detector();self.scan(d);source,sop,sha=self.video();p=Path(d.handoff(source,sop))
        value=json.loads(p.read_text());value['sop_state']=str(sop);p.write_text(json.dumps(value))
        d.set_mode('auto');self.scan(d);self.now+=61;self.scan(d)
        self.assertEqual(self.calls,[]);self.assertEqual(d.status()['counts'].get('blocked'),1)

    def test_success_without_matching_workflow_id_is_unknown(self):
        d=self.detector();self.scan(d);source,sop,sha=self.video();d.handoff(source,sop)
        d.set_mode('auto');self.scan(d);self.now+=61;d.submit=lambda path:{'status':'submitted'}
        self.scan(d);self.assertEqual(d.status()['counts'].get('submission_unknown'),1)


    def test_configured_sentence_processor_applies_only_to_new_handoffs(self):
        d=self.detector();source,sop,sha=self.video('old');old=Path(d.handoff(source,sop));before=old.read_bytes()
        config=self.root/'config';config.mkdir(exist_ok=True)
        (config/'temporal_processor.json').write_text(json.dumps({'processor':'speech_sentence_pause_v2'}))
        fresh,proof,_=self.video('new');new=Path(d.handoff(fresh,proof))
        self.assertEqual(json.loads(new.read_text())['processor'],'speech_sentence_pause_v2')
        d.handoff(source,sop);self.assertEqual(old.read_bytes(),before)


class ExportPauseTests(unittest.TestCase):
    def test_pause_after_render_can_resume_without_uncertain_publication(self):
        from liveclip.doubao_clips import _export_phase
        from liveclip.temporal_pilot.gates import reconcile_exports
        from liveclip.daily_clip_limit import DailyClipLimit
        from liveclip.workflow_locks import WorkflowHeld
        with tempfile.TemporaryDirectory() as directory:
            out=Path(directory);source=out/'source.mp4';source.write_bytes(b'source')
            draft=out/'export_drafts/clip_01/clip_01.mp4'
            quota=DailyClipLimit(out/'quota.sqlite3')
            report={'source':str(source),'accepted':[{'candidate_index':0,'start':1,'end':10,'text':'reviewed'}]}
            checks=[]
            def control():
                checks.append(1)
                if len(checks)==2:raise WorkflowHeld('paused during render')
            def render(*args,**kwargs):draft.write_bytes(b'export')
            with patch('liveclip.doubao_clips.subprocess.run',side_effect=render),patch('liveclip.final_media.verify_export',return_value={'actual_duration':9}):
                with self.assertRaises(WorkflowHeld):_export_phase(report,source,out,quota,control)
                self.assertTrue(report['accepted'][0]['draft_ready'])
                self.assertNotIn('publish_intent',report['accepted'][0])
                reconcile_exports(report,out,quota.path)
                _export_phase(report,source,out,quota)
            self.assertEqual(report['status'],'complete')
            self.assertEqual(quota.status()['used'],1)
