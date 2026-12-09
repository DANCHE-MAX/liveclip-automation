"""Regression coverage for oversized word timestamps and paid-request migration."""
from contextlib import contextmanager
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import liveclip.doubao_clips as pipeline
from liveclip.download_registry import DownloadRegistry


class SentenceASRTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source.mp4'
        self.source.write_bytes(b'registered test source')
        self.registry = self.root / 'windows.sqlite3'
        DownloadRegistry(self.registry).register_existing('stream-test', '2026-11-24T00:00:00+00:00', self.source)
        self.output = self.root / 'review'
        self.output.mkdir()
        (self.output / 'source_audio.wav').write_bytes(b'test audio')

    def transcript(self, count=2):
        return {'transcript':'这件衣服的面料柔软，版型宽松。',
                'segments':[{'id':0,'start':0.1,'end':19.3,'text':'这件衣服的面料柔软，版型宽松。'}]}

    @contextmanager
    def transport(self, decisions=(), incomplete=False):
        bodies = []
        decisions = list(decisions)

        def send(request, timeout):
            bodies.append(json.loads(request.data))
            response = {'id': 'test-response-' + str(len(bodies)),
                        'model': 'doubao-seed-2-0-mini-260428',
                        'status': 'incomplete' if incomplete else 'completed',
                        'output': [] if incomplete else [{'content': [{'type': 'output_text',
                            'text': json.dumps(decisions.pop(0), ensure_ascii=False)}]}],
                        'usage': {'input_tokens': 10, 'output_tokens': 8000 if incomplete else 100}}
            if incomplete:
                response['incomplete_details'] = {'reason': 'length'}
            return io.BytesIO(json.dumps(response).encode())

        def speech(source,audio,out,check):
            check()
            if incomplete:raise ValueError('Speech incomplete')
            decision=decisions.pop(0);bodies.append({'provider':'doubao_speech_2_standard'})
            words=[{'text':'这件衣服的','start':0.1,'end':0.9},{'text':'面料柔软','start':1.06,'end':9.0},{'text':'版型宽松','start':10.0,'end':19.3}]
            result={**decision,'words':words,'timing_status':'provider_word_timestamps'}
            out=Path(out);(out/'speech').mkdir(parents=True,exist_ok=True)
            raw={'audio_info':{'duration':360000},'result':{'text':decision['transcript'],'utterances':[{'text':decision['transcript'],'start_time':100,'end_time':19300,'words':[{'text':w['text'],'start_time':round(w['start']*1000),'end_time':round(w['end']*1000)} for w in words]}]}}
            data=json.dumps(raw).encode();(out/'speech/response.json').write_bytes(data)
            (out/'speech/receipt.json').write_text(json.dumps({'status':'complete','identity':{'resource':'volc.seedasr.auc','audio_sha256':hashlib.sha256(Path(audio).read_bytes()).hexdigest(),'duration':360},'response_sha256':hashlib.sha256(data).hexdigest()}))
            return result

        def exact_speech(audio,out,check):
            # Independent Speech fixture, no Seed recognition request.
            upcoming=decisions
            decision=upcoming[0] if upcoming else {}
            text=decision.get('transcript','面料柔软，版型宽松。')
            from liveclip.asr_validation import normalize
            chars=normalize(text);end=len(chars)*100
            raw={'audio_info':{'duration':end+100},'result':{'text':text,'utterances':[{'text':text,'start_time':0,'end_time':end,'words':[{'text':ch,'start_time':i*100,'end_time':(i+1)*100} for i,ch in enumerate(chars)]}]}}
            out=Path(out);out.mkdir(parents=True,exist_ok=True);data=json.dumps(raw).encode();(out/'response.json').write_bytes(data)
            (out/'receipt.json').write_text(json.dumps({'status':'complete','identity':{'resource':'volc.seedasr.auc','audio_sha256':hashlib.sha256(Path(audio).read_bytes()).hexdigest(),'duration':(end+100)/1000},'response_sha256':hashlib.sha256(data).hexdigest()}))
            return {'text':text}

        with patch.object(pipeline, 'probe', return_value={'duration': 360}), \
                patch.object(pipeline.subprocess, 'run', return_value=type('Result', (), {'stderr': ''})()), \
                patch.dict('os.environ', {'ARK_API_KEY': 'test-only-key'}), \
                patch('urllib.request.urlopen', side_effect=send), \
                patch('liveclip.speech_transcription.transcribe',side_effect=speech), \
                patch('liveclip.speech_transcription.recognize',side_effect=exact_speech), \
                patch('liveclip.tos_audio.upload_audio',side_effect=AssertionError('Tests must not upload')):
            yield bodies

    def run_pipeline(self):
        return pipeline.run(self.source, self.output, registry=self.registry)

    def test_speech_source_then_text_only_seed_and_no_completed_replay(self):
        with self.transport([self.transcript(),{'clips':[]}]) as requests:
            self.assertEqual(self.run_pipeline()['status'],'no_qualifying_clips')
            self.assertEqual(requests[0]['provider'],'doubao_speech_2_standard')
            self.assertEqual([x['type'] for x in requests[1]['input'][0]['content']],['input_text'])
            self.assertEqual(self.run_pipeline()['status'],'no_qualifying_clips')
            self.assertEqual(len(requests),2)

    def test_policy_change_does_not_rebill_legacy_failed_run(self):
        legacy = {'status': 'failed', 'pipeline_revision': 3,
                  'source_sha256': hashlib.sha256(self.source.read_bytes()).hexdigest(),
                  'model': 'doubao-seed-2-0-mini-260428', 'accepted': [], 'rejected': []}
        report = self.output / 'review_report.json'
        report.write_text(json.dumps(legacy))
        before = report.read_bytes()
        with self.transport([self.transcript(), {'clips': []}]) as requests:
            with self.assertRaisesRegex(RuntimeError, 'reconciliation'):
                self.run_pipeline()
            self.assertEqual(requests, [])
        self.assertEqual(report.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()

class FinalMediaIdentityTests(unittest.TestCase):
    def test_rendered_hash_is_recorded_for_future_upload_gates(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'clips').mkdir();p=root/'clips/clip_01.mp4';p.write_bytes(b'final media')
            report={'source':'registered-source.mp4','accepted':[{'text':'reviewed speech','candidate_index':0,'start':0,'end':19.5}]}
            with patch('liveclip.doubao_clips.media_probe',return_value={'audio':True,'video':True,'duration':19.5}), \
                    patch('liveclip.final_media.verify_export',return_value={'status':'verified'}):
                pipeline.record_final_media(report,root)
            self.assertEqual(report['accepted'][0]['sha256'],hashlib.sha256(b'final media').hexdigest())
            self.assertEqual(report['accepted'][0]['final_path'],str(p.resolve()))
    def test_bad_final_media_is_not_marked_complete(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'clips').mkdir();(root/'clips/clip_01.mp4').write_bytes(b'media')
            with patch('liveclip.doubao_clips.media_probe',return_value={'audio':False,'video':True,'duration':19}):
                with self.assertRaises(ValueError):pipeline.record_final_media({'accepted':[{}]},root)
