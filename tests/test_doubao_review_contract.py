"""Exercise production failure cases without submitting paid requests."""
import hashlib
import json
from unittest.mock import patch
import unittest

from tests import test_doubao_sentence_asr as fixtures
import liveclip.doubao_clips as pipeline


class ExactReviewContractTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SentenceASRTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        folder = self.fixture.output / 'candidate_00'
        folder.mkdir()
        (folder / 'audio.wav').write_bytes(b'exact candidate audio')
        for index in range(18):
            (folder / f'{index:03d}.jpg').write_bytes(b'candidate image')

    def run_with(self, exact, start=1, end=19, semantic_complete=True):
        choices = {'clips': [{'start': start, 'end': end, 'reason': 'product facts',
                              'first_words': '面料柔软', 'last_words': '版型宽松',
                              'semantic_complete':semantic_complete,'semantic_evidence':'面料柔软，版型宽松，完整展示'}]}
        detection = type('Result', (), {'stderr':
            'silence_start: 0.8\nsilence_end: 1.1\n'
            'silence_start: 18.8\nsilence_end: 19.5\n'})()
        with self.fixture.transport([self.fixture.transcript(), choices, exact]) as bodies:
            with patch.object(pipeline.subprocess, 'run', return_value=detection):
                report = self.fixture.run_pipeline()
                yield_result = (report, bodies)
        return yield_result

    def test_missing_exact_transcript_is_incomplete_not_content_rejection(self):
        report, bodies = self.run_with({'accept': True, 'boundary_complete': True,
                                      'boundary_reason': 'complete audio'})
        self.assertEqual(report['status'], 'review_incomplete')
        self.assertEqual(report['rejected'], [])
        path = self.fixture.output / 'review_report.json'
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        with self.fixture.transport([]) as repeated:
            self.assertEqual(self.fixture.run_pipeline()['status'], 'review_incomplete')
        self.assertEqual(repeated, [])
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before)
        self.assertEqual(len(bodies), 3)

    def test_exact_request_requires_transcript_even_when_model_rejects(self):
        report, bodies = self.run_with({'accept': False, 'boundary_complete': False,
            'boundary_reason': 'ends with 而且', 'reason': 'incomplete sentence',
            'transcript': '面料柔软，版型宽松，而且'})
        self.assertEqual(report['status'], 'no_qualifying_clips')
        self.assertEqual(len(report['rejected']), 1)
        output_format = bodies[2]['text']['format']
        self.assertEqual(output_format['type'], 'json_schema')
        self.assertIs(output_format['strict'], True)
        self.assertIn('transcript', output_format['schema']['required'])
        self.assertIn('boundary_reason', output_format['schema']['required'])
        self.assertEqual(output_format['schema']['properties']['candidate']['properties']['kind'].get('enum'),
                         ['product_explanation', 'other'])

    def test_incomplete_semantic_selection_cannot_enter_paid_review(self):
        # Duration is no longer a semantic proxy; a short excerpt without
        # complete semantic evidence must stop at the admission gate.
        report,bodies=self.run_with({},start=2,end=4.58,semantic_complete=False)
        self.assertEqual(report['status'], 'no_qualifying_clips')
        self.assertEqual(len(bodies), 2)
        self.assertEqual(report['rejected'][0]['reason'], 'Complete independent semantic demonstration required before cropping')

    def test_prompt_upgrade_cannot_rebill_an_unfinished_legacy_run(self):
        path = self.fixture.output / 'review_report.json'
        legacy = {'status': 'failed', 'pipeline_revision': 3,
            'source_sha256': hashlib.sha256(self.fixture.source.read_bytes()).hexdigest(),
            'source_asr_policy': dict(pipeline.SOURCE_ASR_POLICY),
            'model': 'doubao-seed-2-0-mini-260428', 'accepted': [], 'rejected': []}
        path.write_text(json.dumps(legacy))
        before = path.read_bytes()
        with self.fixture.transport([self.fixture.transcript(), {'clips': []}]) as bodies:
            with self.assertRaisesRegex(RuntimeError, 'revision.*reconciliation'):
                self.fixture.run_pipeline()
        self.assertEqual(bodies, [])
        self.assertEqual(path.read_bytes(), before)

    def test_missing_accepted_candidate_fields_is_incomplete(self):
        report,bodies=self.run_with({'accept':True,'boundary_complete':True,'boundary_reason':'完整',
            'transcript':'面料柔软，版型宽松。','candidate':{},'visual_review':{}})
        self.assertEqual(report['status'],'review_incomplete')
        self.assertEqual(report['rejected'],[])


if __name__ == '__main__':
    unittest.main()
