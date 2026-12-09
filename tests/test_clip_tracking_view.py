import hashlib
from pathlib import Path
import tempfile
import unittest
from liveclip.clip_tracking import TrackingStore


class ViewTests(unittest.TestCase):
    def test_escapes_html_and_separates_failed_attempt_from_success(self):
        from liveclip.clip_tracking_view import export
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);store=TrackingStore(root/'data/clip_tracking/ledger.sqlite3');sha=hashlib.sha256(b'x').hexdigest()
            store.add_clip(sha,None);store.evidence('review',sha,'report',{'source':'<script>alert(1)</script>','clip':{'product':'测试'}})
            with store.db() as db:
                db.execute('INSERT INTO destinations(account,sha256,video_id,upload_status) VALUES(?,?,?,?)',('1',sha,'v','confirmed'))
                for status,spend,err in [('success','0',None),('failed',None,'probe_40102')]:
                    db.execute('INSERT INTO observations(account,sha256,day,status,spend,gmv,orders,collected_at,error) VALUES(?,?,?,?,?,?,?,?,?)',('1',sha,'2026-11-22',status,spend,'0','0','2026-11-23',err))
            result=export(store,root/'outputs/clip_tracking')
            html=Path(result['html']).read_text()
            self.assertNotIn('<script>alert(1)</script>',html)
            self.assertIn('&lt;script&gt;',html)
            self.assertIn('probe_40102',html)
            self.assertIn('2026-11-22',html)
            self.assertIn('最近成功',html)
            self.assertTrue(Path(result['json']).is_file())
