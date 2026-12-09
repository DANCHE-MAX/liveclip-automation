import unittest
import tempfile
import json
import hashlib
from pathlib import Path
from unittest.mock import patch

from liveclip import local_boundaries as local
from liveclip.doubao_clips import require_semantic_selection


class LocalBoundaryTests(unittest.TestCase):
    def test_pcm_loader_bypasses_incompatible_decoder_without_changing_audio(self):
        import wave
        import struct
        from liveclip.cached_boundary_recovery import load_pcm_audio
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'audio.wav'
            with wave.open(str(p),'wb') as w:
                w.setparams((1,2,16000,0,'NONE','not compressed'));w.writeframes(struct.pack('<hhh',-32768,0,16384))
            self.assertEqual(load_pcm_audio(p).tolist(),[-1.,0.,.5])

    def words(self):
        return [dict(word=t, start=a, end=b) for t,a,b in [
            ('前一句',8,9),('面料',10,10.5),('柔软',10.5,11),
            ('版型',11.1,11.5),('宽松',11.5,12),('下一件',13,14)]]

    def test_verified_words_locate_boundary_despite_inaccurate_model_time(self):
        c=dict(start=9,end=11,first_words='面料柔软',last_words='版型宽松')
        r=local.align_candidate(c,self.words(),[(9.1,9.9),(12.1,12.8)],20)
        self.assertAlmostEqual(r['start'],9.86)
        self.assertAlmostEqual(r['end'],12.6)
        self.assertEqual(r['alignment']['first']['score'],1)
        self.assertEqual(r['alignment']['last']['text'],'版型宽松')

    def test_gap_before_last_word_cannot_truncate_quote(self):
        c=dict(start=10,end=11,first_words='面料柔软',last_words='版型宽松')
        with self.assertRaisesRegex(ValueError,'quiet boundary'):
            local.align_candidate(c,self.words(),[(9.1,9.9),(11.6,11.9)],20)

    def test_unrelated_nearby_words_cannot_replace_original_candidate(self):
        c=dict(start=10,end=12,first_words='优质羊毛保暖',last_words='宽松落肩设计')
        with self.assertRaisesRegex(ValueError,'quote'):
            local.align_candidate(c,self.words(),[(9.1,9.9),(12.1,12.8)],20)

    def test_repeated_quote_within_window_requires_unambiguous_match(self):
        words=self.words()+[dict(word='面料柔软',start=15,end=16)]
        c=dict(start=10,end=12,first_words='面料柔软',last_words='版型宽松')
        with self.assertRaisesRegex(ValueError,'ambiguous'):
            local.align_candidate(c,words,[(9.1,9.9),(12.1,12.8)],20)

    def test_local_alignment_may_not_expand_beyond_thirty_seconds(self):
        words=[dict(word='面料柔软',start=1,end=2),dict(word='版型宽松',start=31,end=32)]
        c=dict(start=5,end=30,first_words='面料柔软',last_words='版型宽松')
        with self.assertRaisesRegex(ValueError,'30'):
            local.align_candidate(c,words,[(.5,.9),(32.1,32.8)],40)

    def test_unique_transcript_anchors_can_correct_large_cloud_time_drift(self):
        words=[dict(word='前文',start=1,end=2),dict(word='面料柔软',start=10,end=11),
               dict(word='版型宽松',start=12,end=13),dict(word='后文',start=14,end=15)]
        c=dict(start=30,end=35,first_words='面料柔软',last_words='版型宽松')
        r=local.transcript_anchor(c,'前文面料柔软版型宽松后文',words)
        self.assertEqual((r['start'],r['end']),(10,13))
        self.assertEqual(r['support_ratio'],1)

    def test_only_measured_silent_overlap_is_allowed_between_adjacent_clips(self):
        self.assertFalse(local.speech_overlap(9.9,15,[(1,10)],[(9.8,10.2)]))
        self.assertTrue(local.speech_overlap(9.7,15,[(1,10)],[(9.8,10.2)]))
        self.assertTrue(local.speech_overlap(9.9,15,[(1,10)],[]))

    def test_customer_transaction_anecdote_cannot_pass_as_product_explanation(self):
        from liveclip.policy import validate_candidate
        text='外套触感柔软，版型宽松，然后这个小宝他是买了两件啊，应该是凑了个情侣装。'
        c=dict(first_id=0,last_id=0,kind='product_explanation',complete=True,product='外套',
            facts=[dict(type='material',quote='外套触感柔软'),dict(type='fit',quote='版型宽松')],
            information_score=4,completeness_score=4,filler_ratio=.1)
        with self.assertRaisesRegex(ValueError,'Customer purchase anecdote'):
            validate_candidate(c,[dict(id=0,start=0,end=15,text=text)],30)

    def test_fractional_export_tail_samples_an_existing_last_video_frame(self):
        import subprocess,imageio_ffmpeg
        from liveclip.final_media import verify_export
        ff=imageio_ffmpeg.get_ffmpeg_exe()
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);source=p/'source.mp4';clip=p/'clip.mp4';audio=p/'audio.wav'
            subprocess.run([ff,'-v','error','-f','lavfi','-i','color=c=blue:s=64x96:r=30:d=13',
                '-f','lavfi','-i','sine=frequency=440:sample_rate=16000:duration=13','-c:v','libx264',
                '-preset','ultrafast','-c:a','aac','-shortest',str(source)],check=True,capture_output=True)
            for extra,destination in [(['-vn','-ac','1','-ar','16000'],audio),(['-c:v','libx264','-preset','ultrafast','-c:a','aac'],clip)]:
                subprocess.run([ff,'-v','error','-ss','1','-i',str(source),'-t','11.028',*extra,str(destination)],check=True,capture_output=True)
            result=verify_export(source,clip,audio,1,12.028,'面料柔软，版型宽松。')
            self.assertEqual(result['status'],'verified')
            self.assertLessEqual(max(result['frame_offsets']),11)
            missing=p/'missing_video_tail.mp4'
            subprocess.run([ff,'-v','error','-i',str(clip),'-vf','trim=end=1','-c:v','libx264','-preset','ultrafast','-c:a','copy',str(missing)],check=True,capture_output=True)
            with self.assertRaisesRegex(ValueError,'video does not cover'):
                verify_export(source,missing,audio,1,12.028,'面料柔软，版型宽松。')

    def test_last_quote_can_be_suffix_of_first_quote(self):
        c=dict(semantic_complete=True,semantic_evidence='整句完整',first_words='面料柔软版型宽松',last_words='版型宽松')
        require_semantic_selection(c,'面料柔软版型宽松')

    def test_recovery_flag_forbids_reentering_cloud_asr_phase(self):
        import liveclip.doubao_clips as pipeline
        with self.assertRaisesRegex(RuntimeError,'Cloud ASR forbidden'):
            pipeline._semantic_phase({'boundary_recovery':{'cloud_asr_forbidden':True}},None,None,None,None,{})

    def test_mismatched_completed_cache_stops_without_changing_failed_report(self):
        from liveclip.cached_boundary_recovery import verify_completed_cache
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);data={'transcript':'面料柔软版型宽松'}
            (p/'source_transcript.json').write_text(json.dumps(data))
            (p/'source_review.json').write_text(json.dumps({'clips':[]}))
            (p/'source_audio.wav').write_bytes(b'audio')
            receipt=p/'asr.json';receipt.write_text(json.dumps({'status':'complete','model':'fixed',
                'audio_sha256':hashlib.sha256(b'audio').hexdigest(),'decision':{'transcript':'changed'}}))
            report={'model':'fixed','usage':[{'receipt_path':str(receipt)}]}
            with patch('urllib.request.urlopen',side_effect=AssertionError('Network forbidden')):
                with self.assertRaisesRegex(ValueError,'cache'):
                    verify_completed_cache(p,report)

    def test_explicit_recovery_reuses_receipts_and_preserves_failed_journal(self):
        from liveclip.cached_boundary_recovery import recover
        from liveclip.clipping_sop import StepJournal,REQUIRED_CHECKS,StepFailed
        from liveclip.download_registry import DownloadRegistry
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp).resolve();out=p/'review';out.mkdir();source=p/'source.mp4';source.write_bytes(b'source')
            sha=hashlib.sha256(b'source').hexdigest();reg=p/'windows.sqlite3'
            DownloadRegistry(reg).register_existing('stream','2026-11-30T04:14:00+00:00',source)
            audio=b'audio';(out/'source_audio.wav').write_bytes(audio)
            transcript={'transcript':'面料柔软版型宽松'}
            c=dict(start=9,end=11,first_words='面料柔软',last_words='版型宽松',semantic_complete=True,semantic_evidence='完整商品讲解')
            choice={'clips':[c]};uses=[]
            for name,data,a in [('source_transcript',transcript,hashlib.sha256(audio).hexdigest()),('source_review',choice,None)]:
                (out/(name+'.json')).write_text(json.dumps(data))
                receipt=out/(name+'_receipt.json');receipt.write_text(json.dumps({'status':'complete','model':'fixed','audio_sha256':a,'decision':data}))
                uses.append({'receipt_path':str(receipt)})
            report={'source':str(source),'source_sha256':sha,'model':'fixed','usage':uses,
                'status':'review_incomplete','error':'Candidate timing cannot be verified before cropping: old error','accepted':[],'rejected':[]}
            report_path=out/'review_report.json';report_path.write_text(json.dumps(report));prior_bytes=report_path.read_bytes()
            (out/'quiet_gaps.json').write_text(json.dumps([(9.1,9.9),(12.1,12.8)]))
            old=p/'old_steps.json';proof=p/'source_proof.json';proof.write_text(json.dumps({'source_sha256':sha}))
            for i in range(1,7):StepJournal(old).record(i,{k:True for k in REQUIRED_CHECKS[i]},[proof])
            with self.assertRaises(StepFailed):StepJournal(old).record(7,{'semantic_complete_verified':False},[proof])
            failed_bytes=old.read_bytes()
            alignment=p/'alignment.json';alignment.write_text(json.dumps({'status':'complete','source_sha256':sha,
                'audio_sha256':hashlib.sha256(audio).hexdigest(),'words':self.words()}))
            auth=p/'authorization.json';auth.write_text(json.dumps({'authorized_by':'user','no_cloud_asr':True,
                'output':str(out.resolve()),'prior_report_sha256':hashlib.sha256(prior_bytes).hexdigest()}))
            journal=p/'recovery/steps.json'
            with patch('scripts.media_pipeline.probe',return_value={'duration':20}),patch('urllib.request.urlopen',side_effect=AssertionError('Network forbidden')):
                result=recover(out,alignment,old,journal,auth,reg)
            self.assertEqual(result,{'status':'semantic_ready','candidates':1,'ark_requests':0})
            self.assertEqual(old.read_bytes(),failed_bytes)
            self.assertEqual(json.loads((journal.parent/'prior_review_report.json').read_text()),report)
            self.assertEqual(json.loads(journal.read_text())['steps'][-1]['step'],7)
            self.assertEqual(json.loads(report_path.read_text())['semantic_candidates'][0]['end'],12.6)
            with self.assertRaises(ValueError):recover(out,alignment,old,journal,auth,reg)


if __name__=='__main__':unittest.main()
