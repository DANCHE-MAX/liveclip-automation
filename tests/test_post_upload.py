import json
import tempfile
import unittest
from pathlib import Path
from liveclip.post_upload import PostUpload, Blocked, proof_valid

ACCOUNTS=['1799551556946955','1795124141125659']

class Adapter:
    def __init__(self):
        self.tags=['切片','旧标签']; self.ids=['old']; self.writes=0
        self.running=True; self.unknown=False; self.drop_old=False
    def video(self, clip, account):return {'id':account+'video','tags':self.tags,'signature':clip['md5'],'request_id':'tags-read'}
    def running_plans(self, account):return [{'id':'plan','status':'DELIVERY_OK','opt_status':'ENABLE','marketing_goal':'LIVE_PROM_GOODS'}] if self.running else []
    def detail(self, account, plan):return {'ad_id':plan,'status':'DELIVERY_OK','opt_status':'ENABLE','marketing_goal':'LIVE_PROM_GOODS','ids':list(self.ids),'request_id':'detail-read'}
    def cover(self,clip,account):return 'cover'
    def append(self, account, plan, video, cover):
        self.writes+=1
        if self.unknown:raise TimeoutError()
        if self.drop_old:self.ids=[]
        self.ids.append(video)
        return {'code':0,'request_id':'write'}

class PostUploadTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.file=self.root/'clip.mp4';self.file.write_bytes(b'fixture')
        import hashlib
        self.sha=hashlib.sha256(b'fixture').hexdigest()
        self.clip={'path':str(self.file),'sha256':self.sha,'md5':hashlib.md5(b'fixture').hexdigest(),
                   'videos':{a:a+'video' for a in ACCOUNTS}}
        self.state=self.root/'state.json';self.a=Adapter()
    def run_queue(self,exclude=()):
        return PostUpload(self.state,ACCOUNTS,exclude,sleep=lambda _:None).process([self.clip],self.a)
    def test_excluded_hash_never_reads_or_writes_even_when_file_gone(self):
        self.file.unlink()
        self.a.video=lambda *args: self.fail('manual 15 must not be queried')
        self.assertEqual(self.run_queue([self.sha])['excluded'],[self.sha]);self.assertEqual(self.a.writes,0)
    def test_missing_tag_stops_before_plan_write(self):
        self.a.tags=[]
        with self.assertRaisesRegex(Blocked,'tag'):self.run_queue()
        self.assertEqual(self.a.writes,0)

    def test_null_tag_has_actionable_official_ui_handoff_not_generic_failure(self):
        from liveclip.post_upload import tag_handoff_result
        self.a.tags=None
        with self.assertRaises(Blocked) as caught:self.run_queue()
        result=tag_handoff_result(caught.exception)
        self.assertEqual(result['status'],'needs_official_ui_tagging')
        self.assertEqual(result['account'],ACCOUNTS[0]);self.assertEqual(result['sha256'],self.sha)
        self.assertTrue(result['before_tags_unknown']);self.assertFalse(result['reconcile_only'])
        self.assertEqual(json.loads(self.state.read_text())['status'],'needs_official_ui_tagging')
        self.assertEqual(self.a.writes,0)

    def test_submitted_unknown_tag_is_readback_only_not_another_ui_write(self):
        from liveclip.post_upload import tag_handoff_result
        self.a.tags=None
        with self.assertRaises(Blocked):self.run_queue()
        evidence=self.root/'before.png';evidence.write_bytes(b'official UI fixture')
        PostUpload(self.state).tag_intent(ACCOUNTS[0],self.sha,[],evidence)
        with self.assertRaises(Blocked) as caught:self.run_queue()
        result=tag_handoff_result(caught.exception)
        self.assertEqual(result['status'],'tag_reconciliation_required');self.assertTrue(result['reconcile_only'])
        self.assertEqual(json.loads(self.state.read_text())['clips'][self.sha]['accounts'][ACCOUNTS[0]]['tag']['status'],'sending')
        self.assertEqual(self.a.writes,0)

    def test_transport_error_cannot_be_classified_as_ui_handoff(self):
        from liveclip.post_upload import tag_handoff_result
        self.assertIsNone(tag_handoff_result(Blocked('official API code 40100')))
        self.assertEqual(self.a.writes,0)

    def test_malformed_tag_payload_still_blocks_instead_of_starting_ui_write(self):
        from liveclip.post_upload import tag_handoff_result
        self.a.tags='not-an-array'
        with self.assertRaises(Blocked) as caught:self.run_queue()
        self.assertIsNone(tag_handoff_result(caught.exception));self.assertEqual(self.a.writes,0)

    def test_confirmed_tag_clears_old_ui_handoff(self):
        self.a.tags=None
        with self.assertRaises(Blocked):self.run_queue()
        self.a.tags=['切片']
        self.assertNotIn('tag_handoff',self.run_queue())
    def test_no_running_plan_never_means_complete(self):
        self.a.running=False
        with self.assertRaisesRegex(Blocked,'running'):self.run_queue()
        self.assertEqual(self.a.writes,0)
    def test_success_keeps_old_ids_and_rerun_never_appends_twice(self):
        state=self.run_queue();proof=state['clips'][self.sha]
        self.assertTrue(proof_valid(proof,ACCOUNTS,self.sha,self.clip['videos']))
        self.assertIn('old',self.a.ids);self.assertEqual(self.a.writes,2)
        self.run_queue();self.assertEqual(self.a.writes,2)
    def test_completed_account_is_not_requeried_when_resuming_other_account(self):
        original=self.a.video
        self.a.video=lambda clip,account: {**original(clip,account),'tags':[] if account==ACCOUNTS[1] else ['切片']}
        with self.assertRaisesRegex(Blocked,'tag missing'):self.run_queue()
        self.assertEqual(self.a.writes,1)
        def resume_video(clip,account):
            if account==ACCOUNTS[0]:self.fail('confirmed account milestone must be reused')
            return original(clip,account)
        self.a.video=resume_video
        self.assertEqual(self.run_queue()['status'],'complete')
        self.assertEqual(self.a.writes,2)
    def test_unknown_write_never_repeats_and_can_only_reconcile_present(self):
        self.a.unknown=True
        with self.assertRaises(Blocked):self.run_queue()
        self.a.unknown=False
        with self.assertRaisesRegex(Blocked,'uncertain'):self.run_queue()
        self.assertEqual(self.a.writes,1)
        self.a.ids.append(ACCOUNTS[0]+'video')
        self.run_queue();self.assertEqual(self.a.writes,2)
    def test_loss_of_existing_material_blocks(self):
        self.a.drop_old=True
        with self.assertRaisesRegex(Blocked,'retained'):self.run_queue()
    def test_changed_file_never_writes(self):
        self.file.write_bytes(b'changed')
        with self.assertRaisesRegex(Blocked,'hash'):self.run_queue()
        self.assertEqual(self.a.writes,0)
    def test_proof_requires_every_plan_and_exact_account_video(self):
        proof=self.run_queue()['clips'][self.sha]
        self.assertFalse(proof_valid(proof,ACCOUNTS,self.sha,{}))
        proof['accounts'][ACCOUNTS[0]]['plans']['plan']['status']='uncertain'
        self.assertFalse(proof_valid(proof,ACCOUNTS,self.sha,self.clip['videos']))

if __name__=='__main__':unittest.main()

class ContractTests(unittest.TestCase):
    def test_api_rate_limit_records_endpoint_and_request_id_without_credentials(self):
        import io
        from unittest.mock import patch
        from liveclip.post_upload import OfficialAdapter
        from liveclip.api_pacing import RequestPacer
        api=OfficialAdapter('secret-not-for-audit')
        body=json.dumps({'code':40100,'message':'rate limited','request_id':'limited-request'}).encode()
        with tempfile.TemporaryDirectory() as tmp:
            api.pacer=RequestPacer(Path(tmp)/'test-only-pacing')
            with patch('urllib.request.urlopen',return_value=io.BytesIO(body)):
                with self.assertRaises(Blocked) as caught:
                    api._request('/open_api/v1.0/qianchuan/uni_promotion/list/',{'advertiser_id':ACCOUNTS[1]})
        error=getattr(caught.exception,'api_error',{})
        self.assertEqual(error.get('request_id'),'limited-request')
        self.assertEqual(error.get('path'),'/open_api/v1.0/qianchuan/uni_promotion/list/')
        self.assertNotIn('secret-not-for-audit',json.dumps(error))
    def test_cooldown_stops_before_any_official_request(self):
        from liveclip.post_upload import check_cooldown
        from datetime import datetime,timezone
        point=datetime(2026,11,24,8,0,tzinfo=timezone.utc)
        with self.assertRaisesRegex(Blocked,'cooldown'):
            check_cooldown({'post_upload_resume_after':'2026-11-24T08:15:00+00:00'},point)
        check_cooldown({'post_upload_resume_after':'2026-11-24T07:59:00+00:00'},point)
        with self.assertRaises(Blocked):check_cooldown({'post_upload_resume_after':'unknown'},point)
    def test_detail_diagnostic_inventory_reads_all_pages_when_explicitly_requested(self):
        from liveclip.post_upload import OfficialAdapter
        class Fake(OfficialAdapter):
            def __init__(self):self.calls=[]
            def _request(self,path,params,**kw):
                self.calls.append((path,params))
                if path.endswith('/detail/'):
                    return {'request_id':'detail','data':{'ad_id':'plan','status':'DELIVERY_OK','opt_status':'ENABLE',
                        'marketing_goal':'LIVE_PROM_GOODS','programmatic_creative_media_list':{'video_material':[{'video_id':'alias'}]}}}
                page=params['page']
                return {'request_id':f'page{page}','data':{'page_info':{'page':page,'total_number':2,'total_page':2},
                    'ad_material_infos':[{'material_select_type':'CUSTOM','material_status':'DELIVERY_OK',
                        'material_info':{'material_type':'VIDEO','video_material':{'video_id':f'v{page}','material_id':page}}}]}}
        api=Fake();result=api.detail(ACCOUNTS[0],'plan',full_inventory=True)
        self.assertEqual(set(result['ids']),{'alias','v1','v2'})
        self.assertEqual(result['membership_snapshot']['total_number'],2)
        self.assertEqual(len(api.calls),3)

    def test_material_filter_can_include_auto_and_deleted_without_counting_them_as_custom_members(self):
        from liveclip.post_upload import OfficialAdapter
        api=OfficialAdapter('unused')
        def response(path,params,**kw):
            if path.endswith('/detail/'):
                return {'request_id':'detail','data':{'ad_id':'p','programmatic_creative_media_list':{'video_material':[]}}}
            return {'request_id':'list','data':{'page_info':{'page':1,'total_number':3,'total_page':1},
                'ad_material_infos':[{'material_select_type':kind,'material_status':status,
                    'material_info':{'video_material':{'video_id':vid,'material_id':i}}}
                    for i,kind,status,vid in [(1,'CUSTOM','DELIVERY_OK','kept'),(2,'AUTO','DELIVERY_OK','auto'),(3,'CUSTOM','DELETED','deleted')]]}}
        api._request=response
        self.assertEqual(api.detail(ACCOUNTS[0],'p',full_inventory=True)['ids'],['kept'])

    def test_regular_plan_read_does_not_sweep_deleted_historical_materials(self):
        from liveclip.post_upload import OfficialAdapter
        api=OfficialAdapter('unused');calls=[]
        def response(path,params,**kw):
            calls.append(path)
            if not path.endswith('/detail/'):self.fail('No historical inventory sweep for ordinary additive append')
            return {'request_id':'current-members','data':{'ad_id':'p','programmatic_creative_media_list':{'video_material':[{'video_id':'existing'}]}}}
        api._request=response
        self.assertEqual(api.detail(ACCOUNTS[0],'p')['ids'],['existing'])
        self.assertEqual(len(calls),1)

    def test_missing_member_uses_exact_material_filter_and_rejects_deleted_member(self):
        from liveclip.post_upload import OfficialAdapter
        api=OfficialAdapter('unused');calls=[];deleted=[False]
        def response(path,params,**kw):
            calls.append((path,params))
            if path.endswith('/video/get/'):
                return {'request_id':'identity','data':{'page_info':{'total_page':1},'list':[{'id':v,'material_id':42,'signature':'same-content'} for v in params['filtering']['video_ids']]}}
            self.assertEqual(params['filtering']['search_keyword'],'42')
            return {'request_id':'exact-member','data':{'page_info':{'total_number':1,'total_page':1},'ad_material_infos':[
                {'material_select_type':'CUSTOM','material_status':'DELETED' if deleted[0] else 'DELIVERY_OK',
                 'material_info':{'video_material':{'video_id':'canonical','material_id':42}}}]}}
        api._request=response
        result=api.reconcile_detail(ACCOUNTS[0],'p',{'ids':['canonical']},['old-alias'])
        self.assertIn('old-alias',result['ids'])
        self.assertEqual(len(calls),3)
        deleted[0]=True
        with self.assertRaises(Blocked):api.reconcile_detail(ACCOUNTS[0],'p',{'ids':['canonical']},['old-alias'])

    def test_missing_alias_requires_same_material_and_content_hash(self):
        from liveclip.post_upload import OfficialAdapter
        api=OfficialAdapter('unused')
        calls=[]
        def request(path,params,**kw):
            calls.append(params)
            return {'request_id':'identity','data':{'page_info':{'total_page':1},'list':[
                {'id':v,'material_id':42,'signature':'same'} for v in params['filtering']['video_ids']]}}
        api._request=request
        detail={'ids':['canonical'],'membership_snapshot':{'members':[{'video_id':'canonical','material_id':42}],
            'request_ids':['members-page']}}
        result=api.reconcile_detail(ACCOUNTS[0],'plan',detail,['old-alias'])
        self.assertIn('old-alias',result['ids'])
        self.assertEqual(result['retained_alias_evidence'][0]['signature'],'same')
        api._request=lambda *a,**k:{'request_id':'bad','data':{'page_info':{'total_page':1},'list':[
            {'id':'old-alias','material_id':42,'signature':'different'},
            {'id':'canonical','material_id':42,'signature':'same'}]}}
        with self.assertRaises(Blocked):api.reconcile_detail(ACCOUNTS[0],'plan',detail,['old-alias'])

    def test_running_plan_inventory_queries_both_scenes_and_excludes_stopped(self):
        from liveclip.post_upload import OfficialAdapter
        class Fake(OfficialAdapter):
            def __init__(self):self.calls=[]
            def _request(self,path,params,**kw):
                self.calls.append((path,params))
                rows=[{'ad_info':{'id':params['adlab_scene'],'adlab_scene':params['adlab_scene'],
                      'marketing_goal':'LIVE_PROM_GOODS','status':'DELIVERY_OK' if params['adlab_scene']=='OVERALL_PROJECT' else 'LIVE_ROOM_OFF','opt_status':'ENABLE'}}]
                return {'data':{'ad_list':rows,'page_info':{'page':1,'total_page':1,'total_num':1}}}
        api=Fake();plans=api.running_plans(ACCOUNTS[0])
        self.assertEqual([p['id'] for p in plans],['OVERALL_PROJECT'])
        self.assertEqual([p['adlab_scene'] for _,p in api.calls],['OVERALL_PROJECT','UNI_PROJECT'])
    def test_missing_pagination_never_means_no_running_plans(self):
        from liveclip.post_upload import OfficialAdapter
        api=OfficialAdapter('not-a-real-token');api._request=lambda *a,**k:{'data':{'ad_list':[]}}
        with self.assertRaisesRegex(Blocked,'pagination'):api.running_plans(ACCOUNTS[0])
    def test_plan_append_body_only_contains_additive_video_fields(self):
        from liveclip.post_upload import OfficialAdapter
        api=OfficialAdapter('unused');calls=[]
        api._request=lambda *a,**k:calls.append((a,k)) or {'code':0}
        api.append(ACCOUNTS[0],'123','video','cover')
        self.assertEqual(calls[0][0][0],'/open_api/v1.0/qianchuan/uni_promotion/ad/material/add/')
        self.assertEqual(calls[0][1]['body'],{'advertiser_id':int(ACCOUNTS[0]),'ad_id':123,
            'programmatic_creative_media_list':{'video_material':[{'video_id':'video','image_mode':'VIDEO_VERTICAL','video_cover_id':'cover'}]}})
    def test_stops_if_plan_paused_between_inventory_and_write(self):
        with tempfile.TemporaryDirectory() as d:
            import hashlib
            p=Path(d)/'clip';p.write_bytes(b'x');api=Adapter();api.detail=lambda *a:{'ad_id':'plan','status':'USER_DISABLE','opt_status':'DISABLE','marketing_goal':'LIVE_PROM_GOODS','ids':[]}
            c={'path':str(p),'sha256':hashlib.sha256(b'x').hexdigest(),'md5':'m','videos':{a:a+'video' for a in ACCOUNTS}}
            with self.assertRaisesRegex(Blocked,'no longer running'):PostUpload(Path(d)/'state').process([c],api)
            self.assertEqual(api.writes,0)
    def test_api_error_message_is_saved_and_never_retries(self):
        with tempfile.TemporaryDirectory() as d:
            import hashlib
            p=Path(d)/'clip';p.write_bytes(b'x');api=Adapter();api.append=lambda *a:{'code':40000,'message':'specific reason','request_id':'req'}
            c={'path':str(p),'sha256':hashlib.sha256(b'x').hexdigest(),'md5':'m','videos':{a:a+'video' for a in ACCOUNTS}}
            state=Path(d)/'state';runner=PostUpload(state,sleep=lambda _:None)
            with self.assertRaises(Blocked):runner.process([c],api)
            result=json.loads(state.read_text())['clips'][c['sha256']]['accounts'][ACCOUNTS[0]]['plans']['plan']
            self.assertEqual(result['response']['message'],'specific reason')
            with self.assertRaisesRegex(Blocked,'uncertain'):runner.process([c],api)

class TagIntentTests(unittest.TestCase):
    def test_uncertain_tag_intent_cannot_be_submitted_again(self):
        with tempfile.TemporaryDirectory() as d:
            import hashlib
            p=Path(d)/'clip';p.write_bytes(b'x');api=Adapter();api.tags=[]
            sha=hashlib.sha256(b'x').hexdigest();state=Path(d)/'state'
            c={'path':str(p),'sha256':sha,'md5':'m','videos':{a:a+'video' for a in ACCOUNTS}}
            runner=PostUpload(state,sleep=lambda _:None)
            with self.assertRaises(Blocked):runner.process([c],api)
            runner.tag_intent(ACCOUNTS[0],sha)
            with self.assertRaisesRegex(Blocked,'uncertain'):runner.process([c],api)
            with self.assertRaises(Blocked):runner.tag_intent(ACCOUNTS[0],sha)
            self.assertEqual(api.writes,0)
            api.tags=['切片'];result=runner.process([c],api)
            self.assertTrue(proof_valid(result['clips'][sha],ACCOUNTS,sha,c['videos']))

class NullTagTests(unittest.TestCase):
    def test_null_needs_actual_ui_evidence_before_tag_intent(self):
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/'clip';p.write_bytes(b'x');sha=hashlib.sha256(b'x').hexdigest()
            c={'path':str(p),'sha256':sha,'md5':'m','videos':{a:a+'video' for a in ACCOUNTS}}
            api=Adapter();api.tags=None;runner=PostUpload(root/'state',sleep=lambda _:None)
            with self.assertRaisesRegex(Blocked,'tag'):runner.process([c],api)
            with self.assertRaises(Blocked):runner.tag_intent(ACCOUNTS[0],sha)
            proof=root/'ui.png';proof.write_bytes(b'UI evidence fixture')
            runner.tag_intent(ACCOUNTS[0],sha,before_tags=['existing'],evidence_path=proof)
            api.tags=['existing','切片']
            self.assertEqual(runner.process([c],api)['status'],'complete')

class LegacyExclusionTests(unittest.TestCase):
    def test_deleted_manual_report_without_embedded_hash_uses_exact_queue_mapping(self):
        import sqlite3
        from liveclip.post_upload import load_report_clips,excluded_report_indices
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);report=root/'review.json';report.write_text(json.dumps({'status':'complete','accepted':[{}]}))
            queue=root/'queue';path=root/'clips/clip_01.mp4'
            with sqlite3.connect(queue) as db:
                db.execute('create table tasks(account text,path text,sha256 text,status text,video_id text)')
                db.executemany('insert into tasks values(?,?,?,?,?)',[(a,str(path.resolve()),'manual','confirmed',a+'video') for a in ACCOUNTS])
            self.assertEqual(excluded_report_indices(report,queue,{'manual'}),{1})
            self.assertEqual(load_report_clips(report,queue,{'manual'}),[])
            with self.assertRaises(Blocked):load_report_clips(report,queue,set())
