import hashlib,json,tempfile,unittest
from pathlib import Path


class ReviewRegressionTests(unittest.TestCase):
    def test_same_source_cannot_start_paid_run_in_another_output(self):
        from liveclip.source_runs import bind_source_run
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);db=root/'runs.sqlite3'
            bind_source_run(db,'a'*64,'mini',root/'a')
            with self.assertRaises(RuntimeError):bind_source_run(db,'a'*64,'mini',root/'b')
            bind_source_run(db,'a'*64,'mini',root/'a')

    def test_later_phase_needs_source_bound_verified_prior_step(self):
        from liveclip.clipping_sop import require_phase_gate
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'steps.json';p.write_text(json.dumps({'status':'running','steps':[]}))
            with self.assertRaises(RuntimeError):require_phase_gate(p,'review','a'*64)

    def test_quota_publication_rechecks_new_bjt_day(self):
        from liveclip.daily_clip_limit import DailyClipLimit
        with tempfile.TemporaryDirectory() as d:
            q=DailyClipLimit(Path(d)/'q.sqlite3')
            old=q.reserve('crossing',1,'2026-12-02T23:59:59+08:00')
            q.reserve('other',50,'2026-12-03T00:00:00+08:00')
            r=q.retarget('crossing',old['day'],'2026-12-03T00:00:01+08:00')
            self.assertEqual(r['count'],0)
            self.assertEqual(q.status('2026-12-03T00:00:02+08:00')['used'],50)

    def test_failed_step_preserves_actual_checks_and_artifact(self):
        from liveclip.clipping_sop import StepJournal,StepFailed,REQUIRED_CHECKS
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/'evidence.json';p.write_text('{"expected":"A","actual":"B"}')
            j=StepJournal(root/'steps.json');checks={k:True for k in REQUIRED_CHECKS[1]};checks['schedule_verified']=False
            with self.assertRaises(StepFailed):j.record(1,checks,[p])
            s=json.loads(j.path.read_text());self.assertFalse(s['failed_checks']['schedule_verified'])
            self.assertEqual(s['failed_artifacts'][0]['sha256'],hashlib.sha256(p.read_bytes()).hexdigest())

    def test_arbitrary_true_checks_cannot_pass_a_sop_step(self):
        from liveclip.clipping_sop import StepJournal,StepFailed
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/'proof';p.write_text('unrelated')
            with self.assertRaises(StepFailed):StepJournal(root/'steps.json').record(1,{'anything':True},[p])

    def test_existing_video_lookup_preserves_id_for_plan_append(self):
        from liveclip.plain_upload import PlainQueue
        with tempfile.TemporaryDirectory() as d:
            q=PlainQueue(Path(d)/'q.db');p=Path(d)/'v';p.write_bytes(b'v');q.add('a',p,'sha')
            self.assertEqual(q.run(lambda row:{'video_id':'exact-existing-id'},lambda row:self.fail('must not upload'),lambda row:None,check_file=False),'complete')
            self.assertEqual(q.rows()[0]['video_id'],'exact-existing-id')


if __name__=='__main__':unittest.main()
