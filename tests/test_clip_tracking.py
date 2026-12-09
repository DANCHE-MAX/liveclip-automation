import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest


class TrackingTests(unittest.TestCase):
    def test_index_is_idempotent_keeps_deleted_files_and_conflicting_sources(self):
        from liveclip.clip_tracking import TrackingStore
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'data/library_upload').mkdir(parents=True)
            sha=hashlib.sha256(b'video').hexdigest()
            with sqlite3.connect(root/'data/library_upload/queue.sqlite3') as db:
                db.execute('create table tasks(account,path,sha256,status,video_id)')
                for a in ('1','2'):db.execute('insert into tasks values(?,?,?,?,?)',(a,str(root/'gone.mp4'),sha,'confirmed','v'+a))
            for i in (1,2):
                folder=root/'outputs'/str(i);folder.mkdir(parents=True)
                (folder/'review_report.json').write_text(json.dumps({'status':'complete','source':str(root/f'source{i}.mp4'),
                    'accepted':[{'sha256':sha,'start':1,'end':12,'product':'unverified model description'}]}))
            bad=root/'outputs/bad';bad.mkdir();(bad/'review_report.json').write_text('')
            store=TrackingStore(root/'data/clip_tracking/ledger.sqlite3')
            store.sync(root, allowed_accounts=['1','2']);store.sync(root, allowed_accounts=['1','2'])
            view=store.snapshot()
            self.assertEqual(len(view['clips']),1)
            self.assertEqual(len(view['destinations']),2)
            self.assertEqual(len([e for e in view['evidence'] if e['kind']=='review']),2)
            self.assertEqual(view['clips'][0]['file_state'],'missing')
            self.assertIn('source_conflict',[i['code'] for i in view['issues']])
            self.assertIn('unreadable_report',[i['code'] for i in view['issues']])
            self.assertIsNone(view['destinations'][0]['first_confirmed'])

    def test_file_change_never_reassigns_historical_identity(self):
        from liveclip.clip_tracking import TrackingStore
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'data/library_upload').mkdir(parents=True)
            p=root/'clip.mp4';p.write_bytes(b'changed');sha=hashlib.sha256(b'old').hexdigest()
            with sqlite3.connect(root/'data/library_upload/queue.sqlite3') as db:
                db.execute('create table tasks(account,path,sha256,status,video_id)')
                db.execute('insert into tasks values(?,?,?,?,?)',('1',str(p),sha,'confirmed','v'))
            store=TrackingStore(root/'data/clip_tracking/ledger.sqlite3');store.sync(root,allowed_accounts=['1'])
            view=store.snapshot();self.assertEqual(view['clips'][0]['sha256'],sha)
            self.assertEqual(view['clips'][0]['file_state'],'changed')
            self.assertIsNone(view['clips'][0]['md5'])

    def test_previously_verified_file_can_become_changed(self):
        from liveclip.clip_tracking import TrackingStore
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'v.mp4';p.write_bytes(b'original');sha=hashlib.sha256(b'original').hexdigest()
            store=TrackingStore(Path(tmp)/'ledger.sqlite3');store.add_clip(sha,p)
            p.write_bytes(b'modified');store.add_clip(sha,p)
            self.assertEqual(store.snapshot()['clips'][0]['file_state'],'changed')

    def test_conflicting_material_audits_do_not_lock_or_silently_overwrite(self):
        from liveclip.clip_tracking import TrackingStore
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);folder=root/'data/library_upload';folder.mkdir(parents=True)
            sha=hashlib.sha256(b'v').hexdigest()
            with sqlite3.connect(folder/'queue.sqlite3') as db:
                db.execute('create table tasks(account,path,sha256,status,video_id)')
                db.execute('insert into tasks values(?,?,?,?,?)',('1',str(root/'gone.mp4'),sha,'confirmed','v'))
            (folder/'audit.jsonl').write_text(''.join(json.dumps({'account':'1','video_id':'v','material_id':m,'event':'verified','time':'2026-11-20'})+'\n' for m in ('m1','m2')))
            store=TrackingStore(root/'tracking.sqlite3');store.sync(root,['1'])
            self.assertIn('material_mapping_conflict',[i['code'] for i in store.snapshot()['issues']])
