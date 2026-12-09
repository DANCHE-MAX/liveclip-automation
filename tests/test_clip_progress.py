import unittest,tempfile,json
from pathlib import Path
from liveclip.clip_progress import summarize,question_batch,reason_text
class ProgressTests(unittest.TestCase):
 def setUp(self):
  self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup);self.p=Path(self.t.name)
  self.job={'output':str(self.p),'source_sha256':'abc'}
 def put(self,name,value):
  p=self.p/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(value))
 def test_missing_not_zero(self):
  self.assertIsNone(summarize(self.job,'complete')['exported'])
 def test_legacy_dedup_initial_rejection(self):
  self.put('review_report.json',{'source_sha256':'abc','semantic_candidates':[{'candidate_index':1}], 'accepted':[], 'rejected':[{'candidate_index':0,'reason':'Invalid model timing'},{'candidate_index':1,'reason':'bad'}]})
  r=summarize(self.job,'no_qualifying_clips');self.assertEqual((r['initial'],r['rejected'],r['exported']),(2,2,0))
 def test_partial_not_complete(self):
  self.put('review_report.json',{'source_sha256':'abc','semantic_candidates':[{'candidate_index':0},{'candidate_index':1}],'accepted':[],'rejected':[{'candidate_index':0,'reason':'bad'}]})
  self.assertIsNone(summarize(self.job,'no_qualifying_clips')['exported'])
 def test_product_retries_count_once(self):
  self.job['processor']='doubao_product_v1'
  self.put('product_v1/selection.json',{'candidates':[{'id':1}]})
  self.put('product_v1/candidate_01/result.json',{'id':1,'status':'rejected','reason':'Bounded 2 corrections exhausted','last_attempt':{'audit':{'ending_complete':False,'reason':'吞尾音'}}})
  r=summarize(self.job,'no_qualifying_clips');self.assertEqual(r['rejected'],1);self.assertIn('吞尾音',str(r['reasons']))
 def test_wrong_source_rejected(self):
  self.put('review_report.json',{'source_sha256':'other','accepted':[],'rejected':[],'semantic_candidates':[]})
  with self.assertRaises(ValueError):summarize(self.job,'complete')
 def test_question_scope(self):
  cfg={'chat_id':'chat','bot_open_id':'bot'};b=[{'id':'CP-1','messages':[]}]
  e={'chat_id':'chat','sender_type':'user','message_type':'text','mentions':[{'id':'bot'}],'content':'初次切分几条'}
  self.assertEqual(question_batch(e,cfg,b),'CP-1')
  self.assertIsNone(question_batch(e|{'chat_id':'wrong'},cfg,b))
  self.assertIsNone(question_batch(e|{'sender_type':'bot'},cfg,b))
  self.assertIsNone(question_batch(e|{'mentions':[]},cfg,b))
  self.assertEqual(question_batch(e|{'content':'初切 CP-404'},cfg,b),'unknown')
 def test_real_export_field(self):
  self.put('review_report.json',{'source_sha256':'abc','semantic_candidates':[{'candidate_index':0}], 'accepted':[{'candidate_index':0,'sha256':'hash','final_path':'file.mp4'}],'rejected':[]})
  self.assertEqual(summarize(self.job,'complete')['exported'],1)

class SendTests(unittest.TestCase):
 def setUp(self):
  from liveclip.clip_progress import Progress
  self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup);self.root=Path(self.t.name);(self.root/'config').mkdir()
  (self.root/'config/clip_progress.json').write_text(json.dumps({'chat_id':'c','app_id':'a','enabled':True}))
  class Client:
   sent=0
   def call(self,args):
    if args[1]=='+messages-send':
     self.sent+=1;self.text=args[args.index('--text')+1];return {'message_id':'om_1'}
    return {'messages':[{'message_id':'om_1','chat_id':'c','sender':{'id':'a'},'deleted':False,'msg_type':'text','content':self.text}]}
  self.client=Client();self.service=Progress(self.root,self.client)
 def test_send_once_even_restarted(self):
  from liveclip.clip_progress import Progress
  self.service.send('k','hello');Progress(self.root,self.client).send('k','hello');self.assertEqual(self.client.sent,1)
 def test_unknown_send_not_retried(self):
  def fail(args):raise TimeoutError()
  self.client.call=fail
  with self.assertRaises(TimeoutError):self.service.send('k','hello')
  with self.assertRaises(RuntimeError):self.service.send('k','hello')
 def test_changed_message_not_resent(self):
  self.service.send('k','hello')
  with self.assertRaises(ValueError):self.service.send('k','changed')
 def test_batch_lifecycle_and_repeated_tick(self):
  import sqlite3
  base=self.root/'data/temporal_pilot';base.mkdir(parents=True)
  source=self.root/'source.mp4';source.write_bytes(b'source')
  with sqlite3.connect(base/'discovery.sqlite3') as c:
   c.execute('create table observed(sha,path,status,detail,historical)');c.execute('insert into observed values(?,?,?,?,?)',('abc',str(source),'ready','',0))
  with sqlite3.connect(base/'tasks.sqlite3') as c:c.execute('create table tasks(id,job,status,detail)')
  self.service.tick();self.service.tick();self.assertEqual(self.client.sent,1)
  out=self.root/'job';out.mkdir();(out/'review_report.json').write_text(json.dumps({'source_sha256':'abc','semantic_candidates':[],'accepted':[],'rejected':[]}))
  with sqlite3.connect(base/'tasks.sqlite3') as c:c.execute('insert into tasks values(?,?,?,?)',('job',json.dumps({'output':str(out),'source_sha256':'abc'}),'no_qualifying_clips','{}'))
  self.service.tick();self.service.tick();self.assertEqual(self.client.sent,2);self.assertTrue(self.service.state['batches'][0]['finished'])
 def test_stream_chunking_drains_buffered_ready_lines(self):
  from liveclip.clip_progress import split_lines
  lines,left=split_lines(b'',b'one\n[event] ready event_key=im.message.receive_v1\npar')
  self.assertEqual(len(lines),2);self.assertEqual(left,b'par')
  self.assertEqual(split_lines(left,b'tial\n')[0],['partial'])
