import json
import tempfile
import unittest
from pathlib import Path


class SemanticAdmissionTests(unittest.TestCase):
    def test_short_complete_explanation_passes_without_ten_second_minimum(self):
        from liveclip.policy import validate_candidate
        text='这款使用羊毛混纺，落肩宽松版型。'
        c={'first_id':0,'last_id':0,'kind':'product_explanation','complete':True,'product':'毛衣',
           'facts':[{'quote':'羊毛混纺','type':'material'},{'quote':'落肩宽松版型','type':'fit'}],
           'information_score':4,'completeness_score':4,'filler_ratio':0,'reason':'完整'}
        self.assertEqual(validate_candidate(c,[{'id':0,'start':0,'end':8,'text':text}],360)['end'],8)

    def test_incomplete_or_missing_selection_evidence_cannot_be_cropped(self):
        from liveclip.doubao_clips import require_semantic_selection
        c={'start':100,'end':118,'first_words':'这款','last_words':'版型','reason':'说明'}
        with self.assertRaises(ValueError):require_semantic_selection(c)
        c.update(semantic_complete=False,semantic_evidence='完整一句')
        with self.assertRaises(ValueError):require_semantic_selection(c)
        c['semantic_complete']=True
        require_semantic_selection(c)


class StepJournalTests(unittest.TestCase):
    def test_step_failure_is_durable_and_blocks_next_step(self):
        from liveclip.clipping_sop import StepJournal, StepFailed
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);artifact=root/'actual.json';artifact.write_text('{"observed":true}')
            j=StepJournal(root/'steps.json')
            j.record(1,{'schedule_verified':True,'target_verified':True},[artifact])
            with self.assertRaises(StepFailed):j.record(2,{'control_allowed':False},[artifact])
            self.assertEqual(json.loads(j.path.read_text())['status'],'failed')
            with self.assertRaises(StepFailed):j.record(3,{'passed':True},[artifact])
            s=json.loads(j.path.read_text());self.assertEqual(s['failed_step'],2)

    def test_missing_evidence_or_out_of_order_step_fails_closed(self):
        from liveclip.clipping_sop import StepJournal, StepFailed
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);j=StepJournal(root/'steps.json')
            with self.assertRaises(StepFailed):j.record(2,{'ok':True},[root/'missing'])
            self.assertEqual(json.loads(j.path.read_text())['status'],'failed')

    def test_evidence_is_hashed_and_changed_evidence_cannot_resume(self):
        from liveclip.clipping_sop import StepJournal, StepFailed
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);a=root/'proof';a.write_text('before');j=StepJournal(root/'steps.json')
            j.record(1,{'schedule_verified':True,'target_verified':True},[a]);a.write_text('after')
            with self.assertRaises(StepFailed):j.record(2,{'ok':True},[a])


class DailyLimitTests(unittest.TestCase):
    def test_reservations_never_allow_more_than_fifty(self):
        from liveclip.daily_clip_limit import DailyClipLimit
        with tempfile.TemporaryDirectory() as d:
            q=DailyClipLimit(Path(d)/'count.sqlite3')
            a=q.reserve('a',49,'2026-12-02T23:58:00+08:00');self.assertEqual(a['count'],49)
            b=q.reserve('b',8,'2026-12-02T23:59:00+08:00');self.assertEqual(b['count'],1)
            self.assertEqual(q.reserve('c',8,'2026-12-02T23:59:10+08:00')['count'],0)
            self.assertEqual(q.reserve('b',8,'2026-12-02T23:59:20+08:00')['count'],1)

    def test_midnight_is_bjt_and_unknown_reservations_still_count(self):
        from liveclip.daily_clip_limit import DailyClipLimit
        with tempfile.TemporaryDirectory() as d:
            q=DailyClipLimit(Path(d)/'count.sqlite3')
            q.reserve('a',50,'2026-12-02T15:59:00Z')
            q.uncertain('a','2026-12-02')
            self.assertEqual(q.reserve('b',1,'2026-12-02T15:59:59Z')['count'],0)
            self.assertEqual(q.reserve('b',1,'2026-12-02T16:00:00Z')['count'],1)

    def test_complete_releases_only_unused_reservation(self):
        from liveclip.daily_clip_limit import DailyClipLimit
        with tempfile.TemporaryDirectory() as d:
            q=DailyClipLimit(Path(d)/'count.sqlite3');q.reserve('a',8,'2026-12-02T12:00:00+08:00')
            q.complete('a','2026-12-02',['a'*64,'b'*64])
            self.assertEqual(q.reserve('b',50,'2026-12-02T12:01:00+08:00')['count'],48)


class ScopedUploadTests(unittest.TestCase):
    def test_only_current_report_hashes_are_written(self):
        from liveclip.plain_upload import PlainQueue
        with tempfile.TemporaryDirectory() as d:
            q=PlainQueue(Path(d)/'queue.sqlite3');p=Path(d)/'clip';p.write_bytes(b'v')
            q.add('a',p,'old');q.add('a',p,'new');q.add('b',p,'new');q.add('foreign',p,'new');calls=[]
            result=q.run(lambda r:False,lambda r:calls.append(r['sha256']) or {'code':0,'video_id':'vid'},
                         lambda r:True,check_file=False,only_hashes={'new'},only_accounts={'a','b'},sleep=lambda n:None)
            self.assertEqual(result,'complete');self.assertEqual(calls,['new','new'])
            self.assertEqual(q.rows()[0]['status'],'pending')
            self.assertEqual(q.rows()[-1]['status'],'pending')


class FinalExportTests(unittest.TestCase):
    def test_export_matches_review_audio_and_expected_duration(self):
        import subprocess,imageio_ffmpeg
        from liveclip.final_media import verify_export
        ff=imageio_ffmpeg.get_ffmpeg_exe()
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'source.mp4';audio=root/'review.wav';clip=root/'clip.mp4';wrong=root/'wrong.mp4'
            subprocess.run([ff,'-v','error','-f','lavfi','-i','color=c=blue:s=96x128:r=25:d=5','-f','lavfi','-i','sine=frequency=440:sample_rate=16000:duration=5','-c:v','libx264','-preset','ultrafast','-c:a','aac','-shortest',str(source)],check=True,capture_output=True)
            subprocess.run([ff,'-v','error','-ss','1','-i',str(source),'-t','3','-vn','-ac','1','-ar','16000',str(audio)],check=True,capture_output=True)
            subprocess.run([ff,'-v','error','-ss','1','-i',str(source),'-t','3','-c:v','libx264','-preset','ultrafast','-c:a','aac',str(clip)],check=True,capture_output=True)
            result=verify_export(source,clip,audio,1,4,'这款羊毛混纺，落肩宽松版型。')
            self.assertEqual(result['status'],'verified');self.assertGreater(result['audio_correlation'],.9)
            with self.assertRaises(ValueError):verify_export(source,clip,audio,1,3,'完整原话')
            subprocess.run([ff,'-v','error','-f','lavfi','-i','color=c=red:s=96x128:r=25:d=3','-f','lavfi','-i','sine=frequency=880:sample_rate=16000:duration=3','-c:v','libx264','-preset','ultrafast','-c:a','aac','-shortest',str(wrong)],check=True,capture_output=True)
            with self.assertRaises(ValueError):verify_export(source,wrong,audio,1,4,'完整原话')
            truncated=root/'truncated_audio.mp4'
            subprocess.run([ff,'-v','error','-f','lavfi','-i','color=c=blue:s=96x128:r=25:d=3','-i',str(audio),'-c:v','libx264','-preset','ultrafast','-af','atrim=end=1','-c:a','aac',str(truncated)],check=True,capture_output=True)
            with self.assertRaises(ValueError):verify_export(source,truncated,audio,1,4,'完整原话')


class FolderArchiveTests(unittest.TestCase):
    def test_folder_contains_source_and_highlights_and_is_idempotent(self):
        import hashlib
        from liveclip.clip_folder import archive_review
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'店铺 2026-12-02 10_57-11_03.mp4';source.write_bytes(b'original')
            (root/'clips').mkdir();clip=root/'clips/clip_01.mp4';clip.write_bytes(b'highlight')
            sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
            r=root/'review_report.json';r.write_text(json.dumps({'status':'complete','source':str(source),
              'source_sha256':sha(source),'accepted':[{'sha256':sha(clip),'final_path':str(clip),
              'final_verification':{'status':'verified'}}]}))
            a=archive_review(r,root/'folders');b=archive_review(r,root/'folders')
            self.assertEqual(a['path'],b['path']);self.assertEqual(a['status'],'platform_pending')
            f=Path(a['path']);self.assertEqual(len(list(f.glob('*.mp4'))),2)
            (f/clip.name).write_bytes(b'changed')
            with self.assertRaises(ValueError):archive_review(r,root/'folders')

    def test_foreign_file_or_tampered_manifest_cannot_be_reused(self):
        import hashlib
        from liveclip.clip_folder import archive_review
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'店铺 2026-12-02 10_57-11_03.mp4';source.write_bytes(b'original')
            (root/'clips').mkdir();clip=root/'clips/clip_01.mp4';clip.write_bytes(b'highlight')
            sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
            r=root/'review_report.json';r.write_text(json.dumps({'status':'complete','source':str(source),'source_sha256':sha(source),
              'accepted':[{'sha256':sha(clip),'final_path':str(clip),'final_verification':{'status':'verified'}}]}))
            a=archive_review(r,root/'folders');f=Path(a['path']);(f/'foreign.mp4').write_bytes(b'foreign')
            with self.assertRaises(ValueError):archive_review(r,root/'folders')


if __name__=='__main__':unittest.main()
