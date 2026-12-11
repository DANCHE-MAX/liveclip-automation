import json
import unittest
import tempfile
import hashlib
from pathlib import Path
from unittest.mock import patch
from liveclip.post_upload import Blocked, OfficialAdapter
from liveclip.material_retention import ExactRetentionAdapter, load_origins


class ExactRetentionTests(unittest.TestCase):
    def adapter(self, status='DELIVERY_OK', video='old', deleted=False, pages=1):
        api = ExactRetentionAdapter('unused', {'old': {'material_id': '42', 'origin_receipt': 'page8', 'origin_sha256': 'a'*64}})
        def request(path, params, **kwargs):
            self.assertIsNone(kwargs.get('body'))
            if path.endswith('/video/get/'):
                return {'request_id':'no-owned-library','data':{'list':[], 'page_info':{'page':1,'total_number':0,'total_page':0}}}
            self.assertEqual(path, '/open_api/v1.0/qianchuan/uni_promotion/ad/material/get/')
            self.assertEqual(params['filtering']['search_keyword'], '42')
            return {'request_id':'fresh-exact','data':{'page_info':{'page':1,'total_number':1,'total_page':pages}, 'ad_material_infos':[{'material_select_type':'CUSTOM','material_status':status,'is_delete':deleted,'material_info':{'video_material':{'video_id':video,'material_id':42}}}]}}
        api._request = request
        return api

    def test_same_literal_member_is_retained_without_owned_library_copy(self):
        # Requiring library ownership despite fresh exact plan membership is the bug.
        try:
            value=self.adapter().reconcile_detail('1795124141125659','1797385644951627',{'ids':['new']},['old'])
        except Blocked:
            value={'ids':['new']}
        self.assertEqual(set(value['ids']), {'old','new'})
        self.assertEqual(value['exact_retained_evidence'][0]['request_id'], 'fresh-exact')

    def test_deleted_member_is_not_treated_as_retained(self):
        with self.assertRaises(Blocked):self.adapter(status='DELETED').reconcile_detail('1795124141125659','1797385644951627',{'ids':['new']},['old'])

    def test_different_video_id_does_not_bypass_content_alias_proof(self):
        with self.assertRaises(Blocked):self.adapter(video='other').reconcile_detail('1795124141125659','1797385644951627',{'ids':['new']},['old'])

    def test_incomplete_exact_pagination_is_not_positive_proof(self):
        with self.assertRaises(Blocked):self.adapter(pages=2).reconcile_detail('1795124141125659','1797385644951627',{'ids':['new']},['old'])

    def test_no_origin_preserves_original_strict_alias_check(self):
        api=self.adapter();api.origins={}
        with self.assertRaises(Blocked):api.reconcile_detail('1795124141125659','1797385644951627',{'ids':['new']},['old'])

    def test_wrong_account_never_uses_frozen_origin(self):
        with self.assertRaises(Blocked):self.adapter().reconcile_detail('other','1797385644951627',{'ids':['new']},['old'])

    def test_changed_official_origin_is_not_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'page.json';p.write_text(json.dumps({'code':0,'request_id':'official','params':{'advertiser_id':'1795124141125659','ad_id':'1797385644951627'},'rows':[{'material_select_type':'CUSTOM','material_status':'DELIVERY_OK','video':{'video_id':'old','material_id':42}}]}))
            index=Path(tmp)/'index.json';index.write_text(json.dumps({'account':'1795124141125659','plan':'1797385644951627','pages':[{'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}]}));pin=hashlib.sha256(index.read_bytes()).hexdigest()
            self.assertEqual(load_origins(index,pin).get('old',{}).get('material_id'),'42')
            p.write_text('{}')
            with self.assertRaises(Blocked):load_origins(index,pin)

if __name__=='__main__':unittest.main()
