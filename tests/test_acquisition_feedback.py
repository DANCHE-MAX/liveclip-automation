import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from tests.cycle_fixtures import source,upload,zip_delivery,put,ACCOUNT


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name).resolve()

    def check(self,m):
        from liveclip.acquisition_feedback import source_feedback
        return source_feedback(self.root,m,ACCOUNT)

    def test_all_three_proofs_allow_feedback(self):
        m=source(self.root);upload(self.root,m);zip_delivery(self.root,m)
        self.assertTrue(self.check(m)['ready'])

    def test_missing_upload_does_not_allow_feedback(self):
        m=source(self.root);zip_delivery(self.root,m)
        r=self.check(m);self.assertFalse(r['ready']);self.assertIn('upload',r['reason'].lower())

    def test_missing_zip_does_not_allow_feedback(self):
        m=source(self.root);upload(self.root,m)
        r=self.check(m);self.assertFalse(r['ready']);self.assertIn('zip',r['reason'].lower())

    def test_no_qualifying_clips_with_complete_rejection_needs_no_upload_or_zip(self):
        m=source(self.root,zero=True);self.assertTrue(self.check(m)['ready'])

    def test_unknown_and_missing_review_are_not_zero(self):
        m=source(self.root,zero=True);Path(m['job']['output'],'review_report.json').unlink()
        self.assertFalse(self.check(m)['ready'])

    def test_wrong_upload_fingerprint_or_account_is_rejected(self):
        m=source(self.root);j=upload(self.root,m);zip_delivery(self.root,m)
        for change in [{'account':'other'}, {'upload_readback':dict(j['upload_readback'],signature='bad')}, {'video_id':'other'}]:
            with sqlite3.connect(self.root/'data/material_worker/queue.sqlite3') as c:c.execute('UPDATE jobs SET state=?',(json.dumps(j|change),))
            self.assertFalse(self.check(m)['ready'])

    def test_wrong_group_sender_or_deleted_message_is_rejected(self):
        m=source(self.root);upload(self.root,m);_,j,_,_=zip_delivery(self.root,m);original=json.loads((j/'message_readback.json').read_text())
        for change in [{'chat_id':'wrong'}, {'sender':{'id':'wrong'}}, {'deleted':True}]:
            put(j/'message_readback.json',{'messages':[original['messages'][0]|change]})
            self.assertFalse(self.check(m)['ready'])

    def test_wrong_remote_hash_and_partial_package_receipt_are_rejected(self):
        m=source(self.root);upload(self.root,m);folder,j,_,_=zip_delivery(self.root,m)
        dv=json.loads((j/'download_verification.json').read_text());put(j/'download_verification.json',dv|{'sha256':'b'*64})
        self.assertFalse(self.check(m)['ready']);put(j/'download_verification.json',dv)
        put(folder/'delivery_result.json',{'status':'partial','packages':[]})
        self.assertFalse(self.check(m)['ready'])

    def test_cleaned_local_zip_still_uses_frozen_inventory_and_cloud_readback(self):
        m=source(self.root);upload(self.root,m);_,j,p,inventory=zip_delivery(self.root,m)
        Path(p['path']).unlink();put(j/'retained_zip_inventory.json',{'package_sha256':p['sha256'],'manifest':inventory})
        put(j/'cleanup_receipt.json',{'status':'complete','package_sha256':p['sha256']})
        self.assertTrue(self.check(m)['ready'])

    def test_other_clip_in_zip_cannot_release_current_source(self):
        m=source(self.root);upload(self.root,m);_,j,p,inventory=zip_delivery(self.root,m)
        Path(p['path']).unlink();inventory['clips']=[{'sha256':'b'*64}];put(j/'retained_zip_inventory.json',{'package_sha256':p['sha256'],'manifest':inventory})
        self.assertFalse(self.check(m)['ready'])

    def test_unfinished_task_cannot_pass(self):
        m=source(self.root);upload(self.root,m);zip_delivery(self.root,m)
        with sqlite3.connect(self.root/'data/temporal_pilot/tasks.sqlite3') as c:c.execute("UPDATE tasks SET status='needs_reconciliation'")
        self.assertFalse(self.check(m)['ready'])

    def test_staged_zip_uses_exact_move_receipt(self):
        import hashlib
        m=source(self.root);upload(self.root,m);_,_,p,_=zip_delivery(self.root,m)
        old=Path(p['path']);target=self.root/'data/media/已发送/package.zip';target.parent.mkdir(parents=True);old.rename(target)
        key=hashlib.sha256(str(old).encode()).hexdigest()
        put(self.root/'data/media_lifecycle/moves'/(key+'.json'),{'source':str(old),'destination':str(target),'sha256':p['sha256'],'status':'moved'})
        self.assertTrue(self.check(m)['ready'])

    def test_boolean_summary_is_not_numeric_success(self):
        from unittest.mock import patch
        m=source(self.root)
        with patch('liveclip.clip_progress.summarize',return_value={'initial':True,'accepted':0,'rejected':1,'pending':0,'exported':0}):
            self.assertFalse(self.check(m)['ready'])

    def test_zip_must_include_source_and_exact_source_batch_count(self):
        m=source(self.root);upload(self.root,m);folder,j,p,inventory=zip_delivery(self.root,m)
        inventory['files']=[{'sha256':m['clip_sha']}]
        put(j/'retained_zip_inventory.json',{'package_sha256':p['sha256'],'manifest':inventory})
        self.assertFalse(self.check(m)['ready'])
        inventory['files'].append({'sha256':m['sha256']});put(j/'retained_zip_inventory.json',{'package_sha256':p['sha256'],'manifest':inventory})
        put(folder.parent/'complete.json',{'status':'complete','sources':True})
        self.assertFalse(self.check(m)['ready'])

    def test_legacy_inventory_requires_same_source_path(self):
        m=source(self.root);upload(self.root,m);zip_delivery(self.root,m)
        p=self.root/'data/clip_progress/state.json';v=json.loads(p.read_text());v['batches'][0]['sources'][0]['path']='other.mp4';put(p,v)
        self.assertFalse(self.check(m)['ready'])

    def test_null_upload_readback_returns_blocked_instead_of_crashing(self):
        m=source(self.root);v=upload(self.root,m);v['upload_readback']=None
        with sqlite3.connect(self.root/'data/material_worker/queue.sqlite3') as c:c.execute('UPDATE jobs SET state=?',(json.dumps(v),))
        self.assertFalse(self.check(m)['ready'])

    def test_failed_empty_review_is_not_terminal_zero(self):
        m=source(self.root,zero=True);p=Path(m['job']['output'])/'review_report.json';v=json.loads(p.read_text());v['status']='failed';put(p,v)
        self.assertFalse(self.check(m)['ready'])

    def test_empty_selection_from_other_source_never_releases_batch(self):
        m=source(self.root,zero=True);job=m['job']|{'processor':'speech_sentence_pause_v2'}
        put(Path(job['output'])/'product_v1/selection.json',{'source_sha256':'b'*64,'candidates':[]})
        with sqlite3.connect(self.root/'data/temporal_pilot/tasks.sqlite3') as c:c.execute('UPDATE tasks SET job=?,detail=?',(json.dumps(job),json.dumps({'step':'verify_semantic','status':'no_qualifying_clips'})))
        self.assertFalse(self.check(m)['ready'])

    def test_normal_sweep_deleted_zip_validates_persistent_provenance(self):
        import hashlib
        m=source(self.root);upload(self.root,m);folder,_,p,_=zip_delivery(self.root,m)
        Path(p['path']).unlink();key=hashlib.sha256(p['path'].encode()).hexdigest()
        put(self.root/'data/media_lifecycle/moves'/(key+'.json'),{'source':p['path'],'destination':str(self.root/'自动化切片/已发送/gone.zip'),'sha256':p['sha256'],'status':'deleted','owner':str(folder)})
        put(self.root/'data/media_lifecycle/packages'/(key+'.json'),{'owner':str(folder),'archive':p['path'],'delivered':True,'items':[{'kind':'ZIP','path':p['path'],'sha256':p['sha256']},{'kind':'原片','sha256':m['sha256']},{'kind':'切片','sha256':m['clip_sha']}]})
        self.assertTrue(self.check(m)['ready'])


if __name__=='__main__':unittest.main()
