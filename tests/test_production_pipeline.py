import json,tempfile,unittest,time
from pathlib import Path
from unittest.mock import patch
from liveclip.candidate_policy import derive
from tests.test_lenient_content_policy import Tests as LenientTests

class StablePolicyTests(unittest.TestCase):
 def test_stable_lenient_policy_replays_product_and_soft_chatter(self):
  from liveclip.candidate_policy import STABLE,rules,filter_selected
  from liveclip.sentence_pause import enum_pass,fact_units
  s='抗静电面料，感谢下单。';e=LenientTests().evidence();v=derive(s,s,e,policy=STABLE)
  self.assertEqual(v['gate']['status'],'accepted');self.assertTrue(enum_pass(s,s,v['audit'],fact_units(s)))
  self.assertEqual(v['audit']['candidate_policy'],STABLE);self.assertIn(STABLE,rules(STABLE));self.assertEqual(filter_selected([{'reference':s}],policy=STABLE)[1],[])

class ProductionAdmissionTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name).resolve();(self.root/'config').mkdir()
  self.cfg={'version':'production_pipeline_v1','enabled':True,'activated_at':time.time()-1,'authorization':'user requested whole pipeline','account':'1795124141125659','plan':'1797385644951627','policy':'candidate_content_v7'}
  self.put('config/production_pipeline.json',self.cfg)
 def put(self,p,v):
  p=self.root/p;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(v));return p
 def test_no_enrollment_for_old_handoff(self):
  from liveclip.production_pipeline import enrolled
  self.assertFalse(enrolled(self.root,{'source_sha256':'a'*64}))
 def test_scope_change_cannot_enroll(self):
  from liveclip.production_pipeline import policy
  self.put('config/production_pipeline.json',self.cfg|{'account':'other'})
  with self.assertRaises(ValueError):policy(self.root)
 def test_paused_execution_keeps_exact_candidate_in_durable_queue(self):
  from liveclip.material_worker import enqueue_candidate_export,Queue,ACCOUNT,PLAN
  sha='a'*64;media=self.root/'clip.mp4';media.write_bytes(b'clip');import hashlib
  clipsha=hashlib.sha256(b'clip').hexdigest();job={'source_sha256':sha,'id':'job','output':str(self.root/'output'),'root':str(self.root)};clip={'sha256':clipsha,'path':str(media),'id':0}
  self.put('config/material_worker.json',{'enabled':False,'hold_reason':'platform_40100_readback','account':ACCOUNT,'plan':PLAN,'authorized_source_sha256':[sha],'active_keys':[]})
  self.put('output/product_v1/export_00.json',clip);self.put('output/product_v1/candidate_publication/00/delivery_manifest.json',{'clips':[clip]})
  with patch('liveclip.export_delivery.validate_publication',return_value=(job,clip)):
   result=enqueue_candidate_export(self.root,job,clip)
  self.assertTrue(result['admitted']);self.assertIsNotNone(Queue(self.root/'data/material_worker').get(ACCOUNT+':'+PLAN+':'+clipsha))
  self.assertFalse(json.loads((self.root/'config/material_worker.json').read_text())['enabled'])

class FutureHandoffTests(unittest.TestCase):
 def test_new_handoff_crash_recovers_but_historical_handoff_not_adopted(self):
  from tests.test_temporal_discovery import DiscoveryTests
  from liveclip.production_pipeline import enrolled
  from liveclip.temporal_pilot.contracts import parse_job
  f=DiscoveryTests();f.setUp();self.addCleanup(f.doCleanups);d=f.detector();a,sa,ha=f.video('old');old=Path(d.handoff(a,sa))
  (f.root/'config').mkdir();(f.root/'config/production_pipeline.json').write_text(json.dumps({'version':'production_pipeline_v1','enabled':True,'activated_at':1,'authorization':'user pipeline','account':'1795124141125659','plan':'1797385644951627','policy':'candidate_content_v7'}));d.handoff(a,sa)
  self.assertFalse(enrolled(f.root,parse_job(json.loads(old.read_text()),f.root)))
  b,sb,hb=f.video('new')
  with patch('liveclip.daily_bundle.media_probe',return_value={'duration':360,'audio':True,'video':True}):
   with patch('liveclip.production_pipeline.enroll_handoff',side_effect=RuntimeError('crash')):
    with self.assertRaises(RuntimeError):d.handoff(b,sb)
   path=Path(d.handoff(b,sb));job=parse_job(json.loads(path.read_text()),f.root);self.assertTrue(enrolled(f.root,job));before=(f.root/'data/production_pipeline/sources'/(hb+'.json')).read_bytes();d.handoff(b,sb)
  self.assertEqual(before,(f.root/'data/production_pipeline/sources'/(hb+'.json')).read_bytes())

class HoldRecoveryTests(unittest.TestCase):
 def test_empty_or_legacy_queue_does_not_poll_or_clear_hold(self):
  from liveclip.production_pipeline import recover_platform_hold
  from liveclip.material_worker import Queue,ACCOUNT,PLAN
  with tempfile.TemporaryDirectory() as tmp:
   r=Path(tmp);(r/'config').mkdir();p=r/'config/material_worker.json';v={'enabled':False,'hold_reason':'platform_40100_readback','account':ACCOUNT,'plan':PLAN,'production_only':True,'production_active_keys':[]};p.write_text(json.dumps(v))
   backend=type('Backend',(),{'readonly_preflight':lambda *_:self.fail('empty queue must not poll')})();recover_platform_hold(r,Queue(r/'data/material_worker'),backend);self.assertFalse(json.loads(p.read_text())['enabled'])
 def test_readonly_success_required_and_rate_limited(self):
  from liveclip.production_pipeline import recover_platform_hold
  from liveclip.material_worker import Queue,ACCOUNT,PLAN
  with tempfile.TemporaryDirectory() as tmp:
   r=Path(tmp);(r/'config').mkdir();p=r/'config/material_worker.json';q=Queue(r/'data/material_worker');f=r/'clip.mp4';f.write_bytes(b'x');import hashlib
   key=q.enqueue(f,hashlib.sha256(b'x').hexdigest(),'proof');v={'enabled':False,'hold_reason':'platform_40100_readback','account':ACCOUNT,'plan':PLAN,'production_only':True,'production_active_keys':[key]};p.write_text(json.dumps(v));calls=[]
   def fail(_):calls.append(1);raise RuntimeError('40100')
   b=type('Backend',(),{})();b.readonly_preflight=fail
   with patch('liveclip.production_pipeline.policy',return_value={'authorization':'user'}):
    recover_platform_hold(r,q,b,now=1000);recover_platform_hold(r,q,b,now=1001);self.assertEqual(len(calls),1);self.assertFalse(json.loads(p.read_text())['enabled'])
    b.readonly_preflight=lambda j:{'ad_id':PLAN,'request_id':'real-readback','ids':[],'status':'DELIVERY_OK','opt_status':'ENABLE','marketing_goal':'LIVE_PROM_GOODS'}
    recover_platform_hold(r,q,b,now=1601);self.assertTrue(json.loads(p.read_text())['enabled'])

class HistoricalErrorTests(unittest.TestCase):
 def test_successful_recovery_does_not_rearm_old_40100(self):
  from liveclip.production_pipeline import hold_after_api_error
  from liveclip.material_worker import ACCOUNT,PLAN
  with tempfile.TemporaryDirectory() as tmp:
   r=Path(tmp);(r/'config').mkdir();p=r/'config/material_worker.json';p.write_text(json.dumps({'enabled':True,'account':ACCOUNT,'plan':PLAN,'production_only':True}))
   for status in ['upload_ready','complete','tag_complete']:
    hold_after_api_error(r,{'status':status,'api_error':{'code':40100},'upload_response':{'code':40100},'error':None})
    self.assertTrue(json.loads(p.read_text())['enabled'])
