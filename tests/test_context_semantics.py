import unittest
from liveclip import context_semantics as c
class ContextTests(unittest.TestCase):
    def test_local_complete_is_not_context_complete(self):
        with self.assertRaises(ValueError):c.require_complete({'complete':False,'reason':'后续仍是同一句的谓语'})
    def test_missing_context_is_not_a_rejection_or_pass(self):
        with self.assertRaises(ValueError):c.require_complete({})
    def test_proposal_uses_words_and_preserves_original(self):
        words=[{'id':0,'start':5,'end':6,'word':'这件'},{'id':1,'start':7,'end':8,'word':'衣服'},{'id':2,'start':10,'end':11,'word':'适合登山。'}]
        r=c.proposal({'first_id':0,'last_id':2},words,{'start':6,'end':10},20)
        self.assertLess(r['start'],6);self.assertGreater(r['end'],10)
        with self.assertRaises(ValueError):c.proposal({'first_id':1,'last_id':1},words,{'start':6,'end':10},20)
    def test_overlong_unit_cannot_be_hard_cut(self):
        with self.assertRaises(ValueError):c.proposal({'first_id':0,'last_id':1},[{'id':0,'start':0,'end':1,'word':'开始'},{'id':1,'start':31,'end':32,'word':'结束'}],{'start':5,'end':20},40)
    def test_audio_context_uses_relative_times_not_source_seconds(self):
        import json
        b={'context_start':40,'start':60,'end':73}
        prompt=c.prompt_for(b,[{'id':5,'start':61,'end':62,'word':'运动'}])
        payload=json.loads(prompt.split('\n')[-1])
        self.assertEqual(payload['candidate_audio_start_seconds'],20)
        self.assertEqual(payload['candidate_audio_end_seconds'],33)
        self.assertEqual(payload['words'][0]['start'],21)
        self.assertEqual(payload['candidate_word_text'],'运动')
    def test_declared_words_cannot_be_truncated_by_timing_tolerance(self):
        with self.assertRaises(ValueError):c.check_unit_coverage({'first_id':0,'last_id':1},[{'id':0,'start':9.81,'end':11},{'id':1,'start':19,'end':20.14}],{'start':10,'end':20})
    def test_repair_never_shrinks_original_edges(self):
        words=[{'id':0,'start':10.2,'end':11,'word':'这件'},{'id':1,'start':20,'end':22,'word':'结束'}]
        r=c.proposal({'first_id':0,'last_id':1},words,{'start':10,'end':20},30)
        self.assertEqual(r['start'],10);self.assertGreater(r['end'],22)
    def test_no_op_repair_is_rejected(self):
        with self.assertRaises(ValueError):c.proposal({'first_id':0,'last_id':1},[{'id':0,'start':10.1,'end':11,'word':'开始'},{'id':1,'start':19,'end':19.85,'word':'结束'}],{'start':10,'end':20},30)
    def test_incomplete_provider_response_is_not_content_rejection(self):
        from unittest.mock import patch
        from liveclip.doubao_clips import ReviewIncomplete
        with patch.object(c,'review_cached',side_effect=ValueError('Invalid Ark JSON')):
            with self.assertRaises(ReviewIncomplete):c.context_request(None)
    def test_corrupt_context_input_requires_reconciliation(self):
        from unittest.mock import patch
        from liveclip.doubao_clips import ReviewIncomplete
        with patch.object(c,'_check',side_effect=ValueError('media changed')):
            with self.assertRaises(ReviewIncomplete):c.check(None)
    def test_temporal_review_checkpoints_before_next_candidate(self):
        import tempfile,json
        from pathlib import Path
        from unittest.mock import patch
        from liveclip import quality_run as q
        with tempfile.TemporaryDirectory() as d:
            out=Path(d);(out/'quiet_gaps.json').write_text('[]')
            selected={'source':'s.mp4','source_sha256':'a'*64,'duration':360,'model':'model','candidates':[{'candidate_index':i,'start':i*20,'end':i*20+10,'reason':'reason'} for i in range(2)]}
            def assessed(exact,candidate,duration):return {**candidate,'text':'完整商品信息'}
            with patch.object(q,'selection',return_value=selected),patch.object(q,'exact_review',return_value=({'boundary_complete':True},{})),patch.object(q,'assess',side_effect=assessed),patch.object(c,'check',return_value=({},[])),patch.object(c,'verify',return_value=({},[])):
                report=q.review(out,out,out,max_new_candidates=1)
            self.assertEqual(report['processed'],[0]);self.assertEqual(report['status'],'reviewing')
            self.assertFalse((out/'review_result.json').exists())
    def test_new_topic_can_follow_a_closed_meaning(self):
        d={'complete':True,'opening_complete':True,'ending_complete':True,'requires_previous':False,'next_completes_required_structure':False,'start_evidence':'完整开头','end_evidence':'列举和总结已结束','before_relation':'上一个独立话题','after_relation':'另一种颜色','reason':'当前意思完整'}
        c.require_complete(d)
        d['next_completes_required_structure']=True
        from liveclip.doubao_clips import ReviewIncomplete
        with self.assertRaisesRegex(ValueError,'incomplete'):c.require_complete(d)
        d['complete']=False
        with self.assertRaisesRegex(ValueError,'incomplete'):c.require_complete(d)

    def test_program_aggregates_detailed_checks_not_summary_flag(self):
        d={'complete':False,'opening_complete':True,'ending_complete':True,'requires_previous':False,'next_completes_required_structure':False,'start_evidence':'主语完整','end_evidence':'结论已保留','before_relation':'独立','after_relation':'新话题','reason':'所有必要结构完整'}
        c.require_complete(d)
        d['complete']=True;d['ending_complete']=False
        with self.assertRaisesRegex(ValueError,'incomplete'):c.require_complete(d)
    def test_punctuation_timing_does_not_imply_truncated_speech(self):
        c.check_unit_coverage({'first_id':0,'last_id':2},[{'id':0,'start':10,'end':11,'word':'完整'},{'id':1,'start':19,'end':19.8,'word':'收尾'},{'id':2,'start':19.8,'end':20.2,'word':'﹑'}],{'start':10,'end':20})
    def test_exact_crop_uses_actual_single_segment_not_model_invented_ids(self):
        from liveclip.quality_run import assess
        exact={'accept':True,'boundary_complete':True,'boundary_reason':'完整','transcript':'这件面料柔软亲肤。','candidate':{'first_id':0,'last_id':20,'kind':'product_explanation','complete':True,'product':'外套','facts':[{'type':'material','quote':'面料柔软亲肤'}],'information_score':4,'completeness_score':4,'filler_ratio':0,'reason':'具体面料'},'visual_review':{'matches_product':True,'complete':True,'product_visible_ratio':1,'empty_ratio':0,'reason':'可见'}}
        self.assertEqual(assess(exact,{'start':1,'end':11,'reason':'面料说明'},20)['last_id'],0)
