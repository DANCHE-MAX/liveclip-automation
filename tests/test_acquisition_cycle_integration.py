import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from liveclip.download_registry import DownloadRegistry, DownloadBlocked
from liveclip.acquisition_cycle import initialize, status, refresh, record_handoff, groups
from tests.cycle_fixtures import source, put, ACCOUNT


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name).resolve()
        self.reg=DownloadRegistry(self.root/'data/downloaded_windows.sqlite3')
        put(self.root/'config/acquisition_cycle.json',{'version':1,'enabled':True,'max_sources':5,'upload_account':ACCOUNT})

    def add(self,n,zero=True):
        # The production handoff validates media/SOP separately; exercise its cycle binding here.
        self.reg.reserve('stream',f'2026-12-05T19:{n:02d}:00+08:00')
        m=source(self.root,n,zero=zero)
        self.reg.finish('stream',m['peak'],m['path']);record_handoff(self.root,m['path'],m['sha256'],m['manifest'])
        return m

    def observed(self,m):
        p=self.root/'data/temporal_pilot/discovery.sqlite3'
        with sqlite3.connect(p) as c:
            c.execute('CREATE TABLE IF NOT EXISTS observed(sha,path,status,detail,historical)')
            c.execute('INSERT INTO observed VALUES(?,?,?,?,?)',(m['sha256'],m['path'],'submitted','',0))

    def observer(self):
        from liveclip.clip_progress import Progress
        put(self.root/'config/clip_progress.json',{'enabled':True,'chat_id':'chat','app_id':'bot'})
        observer=Progress(self.root,client=object());observer.send=lambda *args,**kw:'om_offline'
        return observer

    def test_observer_keeps_five_together_and_preserves_legacy(self):
        first=self.add(0);self.observed(first);obs=self.observer()
        obs.state['batches']=[{'id':'CP-existing','sources':[],'started':True,'finished':True,'messages':['om_old'],'start_text':'frozen'}]
        obs.save();obs.tick()
        self.assertEqual(len(obs.state['batches']),1,'early handoff must not create a split CP batch')
        for n in range(1,5): self.observed(self.add(n))
        obs.tick();obs.tick()
        self.assertEqual(len(obs.state['batches']),2)
        self.assertEqual(len(obs.state['batches'][1]['sources']),5)
        self.assertEqual(obs.state['batches'][0]['messages'],['om_old'])

    def test_five_terminal_zero_sources_release_next_batch(self):
        for n in range(5):self.add(n)
        with self.assertRaises(DownloadBlocked):self.reg.reserve('stream','2026-12-05T20:00:00+08:00')
        result=refresh(self.root)
        self.assertTrue(result['can_acquire']);self.assertEqual(result['batches'][0]['status'],'complete')
        self.assertEqual(self.reg.reserve('stream','2026-12-05T20:00:00+08:00')['status'],'reserved')

    def test_one_positive_missing_upload_blocks_all_five(self):
        for n in range(5):self.add(n,zero=n!=4)
        r=refresh(self.root);self.assertFalse(r['can_acquire']);self.assertFalse(r['batches'][0]['feedback']['ready'])

    def test_bootstrap_preserves_pending_and_unobserved_handoff(self):
        (self.root/'config/acquisition_cycle.json').unlink()
        self.reg.reserve('pending','2026-12-04T00:00:00+08:00')
        m=source(self.root);self.reg.register_existing('stream',m['peak'],m['path'])
        p=self.root/'data/temporal_pilot/discovery.sqlite3'
        with sqlite3.connect(p) as c:c.execute('CREATE TABLE observed(sha,historical)')
        put(self.root/'config/acquisition_cycle.json',{'version':1,'enabled':True,'max_sources':5,'upload_account':ACCOUNT})
        r=initialize(self.root);self.assertFalse(r['can_acquire'])
        self.assertEqual(len(r['batches'][0]['members']),2)

    def test_history_baseline_does_not_reopen_or_regroup(self):
        (self.root/'config/acquisition_cycle.json').unlink();m=source(self.root)
        self.reg.register_existing('stream',m['peak'],m['path'])
        with sqlite3.connect(self.root/'data/temporal_pilot/discovery.sqlite3') as c:
            c.execute('CREATE TABLE observed(sha,historical)');c.execute('INSERT INTO observed VALUES(?,1)',(m['sha256'],))
        put(self.root/'config/acquisition_cycle.json',{'version':1,'enabled':True,'max_sources':5,'upload_account':ACCOUNT})
        self.assertTrue(initialize(self.root)['can_acquire']);self.assertEqual(groups(self.root),[])

    def test_changed_manifest_cannot_form_group(self):
        for n in range(5):last=self.add(n)
        put(last['manifest'],{'source':last['path'],'source_sha256':'b'*64})
        with self.assertRaises(ValueError):groups(self.root)

    def test_failed_binding_happens_before_original_is_moved(self):
        self.reg.reserve('s','2026-12-05T00:00:00+08:00')
        self.reg.originals_dir=self.root/'archive'
        original=self.root/'original.mp4';original.write_bytes(b'preserve me')
        (self.root/'config/acquisition_cycle.json').unlink()
        with self.assertRaises(DownloadBlocked):self.reg.finish('s','2026-12-05T00:00:00+08:00',original)
        self.assertTrue(original.exists());self.assertFalse((self.root/'archive/original.mp4').exists())

    def test_batch_delivery_refreshes_feedback_even_when_no_delivery_mode(self):
        from liveclip.batch_delivery import tick
        for n in range(5):self.add(n)
        tick(self.root)
        self.assertTrue(status(self.root)['can_acquire'])

    def test_successful_discovery_handoff_binds_and_reuses_cycle_member(self):
        from liveclip.temporal_pilot.discovery import Discovery
        from liveclip.clipping_sop import StepJournal, REQUIRED_CHECKS
        f=self.root/'genuine.mp4';f.write_bytes(b'genuine');sha=hashlib.sha256(f.read_bytes()).hexdigest()
        self.reg.register_existing('s','2026-12-05T00:00:00+08:00',f)
        proof=put(self.root/'proof.json',{'source_sha256':sha});journal=StepJournal(self.root/'steps.json')
        for step in range(1,7):journal.record(step,{k:True for k in REQUIRED_CHECKS[step]},[proof])
        d=Discovery(self.root);mp=d.handoff(f,journal.path)
        self.assertEqual(status(self.root)['batches'][0]['members'][0]['manifest'],mp)
        with sqlite3.connect(self.reg.path) as db:db.execute('UPDATE acquisition_members SET manifest=NULL')
        self.assertEqual(d.handoff(f,journal.path),mp)
        self.assertEqual(status(self.root)['batches'][0]['members'][0]['manifest'],mp)

    def test_completed_but_not_handed_off_is_part_of_legacy_drain(self):
        (self.root/'config/acquisition_cycle.json').unlink();f=self.root/'download.mp4';f.write_bytes(b'downloaded')
        self.reg.register_existing('s','2026-12-05T00:00:00+08:00',f)
        put(self.root/'config/acquisition_cycle.json',{'version':1,'enabled':True,'max_sources':5,'upload_account':ACCOUNT})
        self.assertFalse(initialize(self.root)['can_acquire'])

    def test_lost_registry_cannot_reset_outstanding_cycle(self):
        for n in range(5):self.add(n)
        self.reg.path.unlink();self.reg=DownloadRegistry(self.reg.path)
        with self.assertRaises(Exception):self.reg.reserve('next','2026-12-05T23:00:00+08:00')

    def test_lost_registry_and_disabled_config_still_cannot_reset_cycle(self):
        self.add(0);self.reg.path.unlink();self.reg=DownloadRegistry(self.reg.path)
        put(self.root/'config/acquisition_cycle.json',{'enabled':False})
        with self.assertRaises(Exception):self.reg.reserve('next','2026-12-05T23:00:00+08:00')

    def test_unassigned_legacy_handoffs_can_form_delivery_group(self):
        (self.root/'config/acquisition_cycle.json').unlink();m=source(self.root,zero=False)
        self.reg.register_existing('stream',m['peak'],m['path'])
        put(self.root/'config/acquisition_cycle.json',{'version':1,'enabled':True,'max_sources':5,'upload_account':ACCOUNT})
        initialize(self.root);self.observed(m);obs=self.observer();obs.tick()
        self.assertEqual(len(obs.state['batches']),1)

    def test_ignored_fast_completion_does_not_conflict_with_cycle_membership(self):
        m=self.add(0);self.observed(m);obs=self.observer();obs.state['ignored']=[m['sha256']];obs.save()
        for n in range(1,5):self.observed(self.add(n))
        obs.tick();self.assertEqual(len(obs.state['batches']),1)

    def test_released_cycle_missing_manifest_does_not_break_future_groups(self):
        for n in range(5):m=self.add(n)
        obs=self.observer()
        p=self.root/'data/temporal_pilot/discovery.sqlite3'
        with sqlite3.connect(p) as c:c.execute('CREATE TABLE observed(sha,path,status,detail,historical)')
        obs.tick();refresh(self.root);Path(m['manifest']).unlink();obs.tick()

    def test_bad_feedback_does_not_block_independent_delivery_tick(self):
        from liveclip.batch_delivery import tick
        with patch('liveclip.acquisition_cycle.refresh',side_effect=ValueError('corrupt source')):
            self.assertEqual(tick(self.root)['status'],'disabled')

    def test_concurrent_feedback_serializes_status_publication(self):
        import threading,time
        from concurrent.futures import ThreadPoolExecutor
        from liveclip.doubao_audio import atomic_json
        for n in range(5):self.add(n)
        guard=threading.Lock();active=0;maximum=0
        def publish(p,v):
            nonlocal active,maximum
            with guard:active+=1;maximum=max(maximum,active)
            time.sleep(.02)
            try:atomic_json(p,v)
            finally:
                with guard:active-=1
        with patch('liveclip.acquisition_cycle.atomic_json',side_effect=publish):
            with ThreadPoolExecutor(max_workers=6) as pool:list(pool.map(lambda _:refresh(self.root),range(6)))
        self.assertEqual(maximum,1)
        self.assertTrue(json.loads((self.root/'data/video_acquisition/cycle_status.json').read_text())['can_acquire'])


if __name__=='__main__':unittest.main()
