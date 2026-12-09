import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from liveclip.download_registry import DownloadRegistry, DownloadBlocked


class CycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        (self.root/'data').mkdir()
        (self.root/'config').mkdir()
        self.db = self.root/'data/downloaded_windows.sqlite3'
        DownloadRegistry(self.db)
        self.config = self.root/'config/acquisition_cycle.json'
        self.config.write_text(json.dumps({'version':1,'enabled':True,'max_sources':5,'upload_account':'1795124141125659'}))
        self.reg = DownloadRegistry(self.db)

    def peak(self, i):
        return f'2026-12-05T19:{i:02d}:00+08:00'

    def test_sixth_reservation_is_blocked_before_any_download(self):
        for i in range(5):
            self.assertEqual(self.reg.reserve_daily('stream',self.peak(i),'2026-12-08')['status'],'reserved')
        with self.assertRaisesRegex(DownloadBlocked,'cycle'):
            self.reg.reserve_daily('stream',self.peak(5),'2026-12-08')
        with sqlite3.connect(self.db) as c:
            self.assertEqual(c.execute('select count(*) from windows').fetchone()[0],5)
            self.assertEqual(c.execute('select count(*) from daily_reservations').fetchone()[0],5)

    def test_other_reservation_api_cannot_bypass_limit(self):
        for i in range(5): self.reg.reserve('s',self.peak(i))
        with self.assertRaises(DownloadBlocked): self.reg.reserve_daily('other',self.peak(0),'2026-12-08')

    def test_restart_and_concurrent_claims_share_five_slots(self):
        def claim(i):
            try: return DownloadRegistry(self.db).reserve_daily('s',self.peak(i),'2026-12-08')['status']
            except DownloadBlocked: return 'blocked'
        with ThreadPoolExecutor(max_workers=8) as pool: results=list(pool.map(claim,range(15)))
        self.assertEqual(results.count('reserved'),5)
        self.assertEqual(results.count('blocked'),10)

    def test_pending_and_utc_alias_do_not_consume_extra_slot(self):
        self.reg.reserve('s',self.peak(0))
        with self.assertRaises(DownloadBlocked): self.reg.reserve('s','2026-12-05T11:00:00+00:00')
        for i in range(1,5): self.reg.reserve('s',self.peak(i))
        with self.assertRaises(DownloadBlocked): self.reg.reserve('s',self.peak(5))

    def test_registry_rollback_also_rolls_back_batch_claim(self):
        with sqlite3.connect(self.db) as c:
            c.execute("CREATE TRIGGER fail_window BEFORE INSERT ON windows BEGIN SELECT RAISE(ABORT,'test failure'); END")
        with self.assertRaises(sqlite3.IntegrityError): self.reg.reserve('s',self.peak(0))
        with sqlite3.connect(self.db) as c: c.execute('DROP TRIGGER fail_window')
        for i in range(5): self.reg.reserve('s',self.peak(i))
        with self.assertRaises(DownloadBlocked): self.reg.reserve('s',self.peak(5))

    def test_missing_policy_after_initialization_fails_closed(self):
        self.reg.reserve('s',self.peak(0))
        self.config.unlink()
        with self.assertRaises(DownloadBlocked): self.reg.reserve('s',self.peak(1))

    def test_import_registration_cannot_bypass_slots(self):
        for i in range(5): self.reg.reserve('s',self.peak(i))
        f=self.root/'existing.mp4';f.write_bytes(b'new original')
        with self.assertRaises(DownloadBlocked): self.reg.register_existing('s',self.peak(5),f)

    def test_slot_binding_and_handoff_are_required_for_notification_group(self):
        from liveclip.acquisition_cycle import groups, record_handoff, seal
        self.reg.reserve('s',self.peak(0))
        f=self.root/'one.mp4';f.write_bytes(b'one original')
        saved=self.reg.finish('s',self.peak(0),f)
        import hashlib
        sha=hashlib.sha256(saved.read_bytes()).hexdigest()
        self.assertEqual(groups(self.root),[])
        mp=self.root/'data/temporal_pilot/inbox'/sha/'manifest.json';mp.parent.mkdir(parents=True)
        mp.write_text(json.dumps({'source':str(saved),'source_sha256':sha}))
        record_handoff(self.root,saved,sha,mp)
        self.assertEqual(groups(self.root),[])
        seal(self.root)
        group=groups(self.root)[0]
        self.assertEqual(group['sources'],[{'sha':sha,'path':str(saved)}])
        with self.assertRaises(DownloadBlocked): self.reg.reserve('s',self.peak(1))

    def test_invalid_limit_cannot_disable_gate(self):
        value=json.loads(self.config.read_text());value['max_sources']=True;self.config.write_text(json.dumps(value))
        with self.assertRaises(DownloadBlocked): self.reg.reserve('s',self.peak(0))


if __name__=='__main__': unittest.main()
