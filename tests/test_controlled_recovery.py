import unittest,tempfile,json
from pathlib import Path
class RecoveryTests(unittest.TestCase):
 def test_budget_survives_restart_and_delays_reentry(self):
  from liveclip.execution_recovery import RetryGate,RecoveryWait,RecoveryExhausted
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'retry.json';g=RetryGate(p,{'request_id':'same'},clock=lambda:100)
   with self.assertRaises(RecoveryWait):g.fail('timeout')
   with self.assertRaises(RecoveryWait):RetryGate(p,{'request_id':'same'},clock=lambda:159).ready()
   for now in (160,280):
    g=RetryGate(p,{'request_id':'same'},clock=lambda now=now:now);g.ready()
    with self.assertRaises(RecoveryWait):g.fail('timeout')
   g=RetryGate(p,{'request_id':'same'},clock=lambda:520);g.ready()
   with self.assertRaises(RecoveryExhausted):g.fail('timeout')
 def test_unknown_paid_outcomes_never_get_429_authorization(self):
  from liveclip.execution_recovery import ark_authorization
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'receipt.json';p.write_text(json.dumps({'status':'result_uncertain','request_key':'x'}))
   self.assertIsNone(ark_authorization(Path(d)/'retry',p,clock=lambda:100))
   self.assertFalse((Path(d)/'retry').exists())
 def test_explicit_429_gets_only_one_receipt_bound_retry(self):
  from liveclip.execution_recovery import ark_authorization,RecoveryWait,RecoveryExhausted
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'receipt.json';p.write_text(json.dumps({'status':'http_error','http_status':429,'request_key':'x','model':'m'}));out=Path(d)/'retry'
   with self.assertRaises(RecoveryWait):ark_authorization(out,p,clock=lambda:100)
   auth=ark_authorization(out,p,clock=lambda:160);v=json.loads(auth.read_text());self.assertEqual(v['request_key'],'x');self.assertEqual(v['max_retries'],1)
   v['status']='consumed';auth.write_text(json.dumps(v))
   with self.assertRaises(RecoveryExhausted):ark_authorization(out,p,clock=lambda:1000)
 def test_changed_retry_identity_stops(self):
  from liveclip.execution_recovery import RetryGate,RecoveryWait
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'r.json'
   with self.assertRaises(RecoveryWait):RetryGate(p,{'sha':'a'},clock=lambda:1).fail('timeout')
   with self.assertRaises(ValueError):RetryGate(p,{'sha':'b'},clock=lambda:99).ready()
 def test_speech_recovery_only_uses_saved_request_for_network_failures(self):
  from liveclip.execution_recovery import speech_retry_safe
  self.assertTrue(speech_retry_safe({'request_id':'x','status':'needs_reconciliation','error_type':'TimeoutError','last_phase':'submit'}))
  self.assertFalse(speech_retry_safe({'request_id':'x','status':'needs_reconciliation','error_type':'ValueError','last_phase':'query'}))
  self.assertFalse(speech_retry_safe({'request_id':'x','status':'needs_reconciliation','error_type':'HTTPError','http_status':401}))
 def test_real_speech_wrapper_timeout_then_query_never_submits_twice(self):
  from unittest.mock import patch
  from liveclip.speech_transcription import recognize
  from liveclip.execution_recovery import RecoveryWait
  from tests.test_doubao_speech_standard import audio,Response
  from tests.test_doubao_speech import fixture
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);audio(p/'a.wav');out=p/'speech'
   with patch('liveclip.doubao_speech_standard.credentials',return_value={'X-Api-Key':'test'}),patch('liveclip.speech_transcription.upload_audio',return_value='https://example.com/a.wav') as upload,patch('liveclip.doubao_speech_standard.verify_audio_url'),patch('urllib.request.urlopen',side_effect=[TimeoutError(),Response(fixture())]) as net:
    with self.assertRaises(RecoveryWait):recognize(p/'a.wav',out,lambda:None,recovery=True)
    saved=json.loads((out/'receipt.json').read_text());request=saved['request_id'];ledger=json.loads((out/'query_recovery.json').read_text());ledger['not_before']=0;(out/'query_recovery.json').write_text(json.dumps(ledger))
    result=recognize(p/'a.wav',out,lambda:None,recovery=True)
    self.assertEqual(result['provider'],'doubao_speech_2_standard');self.assertEqual(json.loads((out/'receipt.json').read_text())['request_id'],request)
    self.assertTrue(net.call_args_list[0].args[0].full_url.endswith('/submit'));self.assertTrue(net.call_args_list[1].args[0].full_url.endswith('/query'));self.assertEqual(upload.call_count,1)
 def test_product_call_429_retry_and_completed_cache_do_not_duplicate_charge(self):
  import io,urllib.error
  from unittest.mock import patch
  from contextlib import nullcontext
  from liveclip.doubao_product import call
  from liveclip.execution_recovery import RecoveryWait
  from liveclip.model import Client
  with tempfile.TemporaryDirectory() as d,patch.dict('os.environ',{'ARK_API_KEY':'test'}),patch('liveclip.doubao_audio.request_slot',return_value=nullcontext()):
   p=Path(d);error=urllib.error.HTTPError('https://example.com',429,'limited',{},io.BytesIO(b'{}'))
   response=io.BytesIO(json.dumps({'id':'test','status':'completed','model':Client('doubao').model,'output':[{'content':[{'type':'output_text','text':'{"ok":true}'}]}]}).encode())
   with patch('urllib.request.urlopen',side_effect=[error,response]) as net:
    with self.assertRaises(RecoveryWait):call(p,'audit','prompt',None,{},'system',lambda:None,recovery=True)
    plan=p/'audit_recovery/plan.json';v=json.loads(plan.read_text());v['not_before']=0;plan.write_text(json.dumps(v))
    self.assertEqual(call(p,'audit','prompt',None,{},'system',lambda:None,recovery=True),{'ok':True})
    self.assertEqual(call(p,'audit','prompt',None,{},'system',lambda:None,recovery=True),{'ok':True});self.assertEqual(net.call_count,2)
 def test_media_failure_retry_never_deletes_completed_files(self):
  import subprocess
  from liveclip.execution_recovery import media_operation,RecoveryWait
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);done=p/'completed.mp4';done.write_bytes(b'preserve')
   def fail():raise subprocess.CalledProcessError(1,['ffmpeg'])
   with self.assertRaises(RecoveryWait):media_operation(p/'r.json',{'source':'a'},fail,lambda:None)
   self.assertEqual(done.read_bytes(),b'preserve')
 def test_429_respects_provider_retry_after(self):
  from liveclip.execution_recovery import ark_authorization,RecoveryWait
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'receipt.json';p.write_text(json.dumps({'status':'http_error','http_status':429,'request_key':'x','model':'m','retry_after':'300'}))
   for now in (100,160,399):
    with self.assertRaises(RecoveryWait):ark_authorization(Path(d)/'retry',p,clock=lambda now=now:now)
