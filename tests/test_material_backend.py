import tempfile,unittest
from pathlib import Path
from liveclip.material_backend import Backend
class Api:
 def __init__(self,response):self.response=response
 def _request(self,*a,**kw):return self.response
class Tests(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.b=Backend(Path(self.tmp.name),None);self.j={'md5':'sig','sha256':'sha'}
 def tearDown(self):self.tmp.cleanup()
 def test_enabled_offline_live_plan_can_receive_materials(self):
  from unittest.mock import patch
  from liveclip.material_worker import PLAN
  state={'ad_id':PLAN,'status':'LIVE_ROOM_OFF','opt_status':'ENABLE','marketing_goal':'LIVE_PROM_GOODS','ids':[],'request_id':'r'}
  with patch('liveclip.material_backend.PostUpload._detail',return_value=state):
   self.b.api=object();self.assertEqual(self.b.detail({}),state)
 def test_disabled_offline_live_plan_still_blocks(self):
  from unittest.mock import patch
  from liveclip.material_worker import PLAN
  state={'ad_id':PLAN,'status':'LIVE_ROOM_OFF','opt_status':'DISABLE','marketing_goal':'LIVE_PROM_GOODS','ids':[],'request_id':'r'}
  with patch('liveclip.material_backend.PostUpload._detail',return_value=state):
   self.b.api=object()
   with self.assertRaises(RuntimeError):self.b.detail({})
 def test_explicit_empty_library(self):
  self.b.api=Api({'request_id':'r','data':{'list':[],'page_info':{'page':1,'total_page':0,'total_number':0}}});self.assertIsNone(self.b.lookup(self.j))
 def test_missing_count_not_zero(self):
  self.b.api=Api({'request_id':'r','data':{'list':[],'page_info':{'page':1,'total_page':0}}})
  with self.assertRaises(RuntimeError):self.b.lookup(self.j)
 def test_missing_page_not_complete(self):
  self.b.api=Api({'request_id':'r','data':{'list':[]}})
  with self.assertRaises(RuntimeError):self.b.lookup(self.j)
 def test_explicit_empty_membership(self):
  self.b.api=Api({'request_id':'r','data':{'ad_material_infos':[],'page_info':{'page':1,'total_page':0}}});self.assertFalse(self.b.membership({'material_id':'123'}))
 def test_multiple_membership_pages_block(self):
  self.b.api=Api({'request_id':'r','data':{'ad_material_infos':[],'page_info':{'page':1,'total_page':2,'total_number':100}}})
  with self.assertRaises(RuntimeError):self.b.membership({'material_id':'123'})
if __name__=='__main__':unittest.main()
