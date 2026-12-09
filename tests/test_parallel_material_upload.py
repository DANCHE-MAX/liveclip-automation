import hashlib,tempfile,threading,unittest
from pathlib import Path
from liveclip.material_worker import Queue,upload_batch

class Tests(unittest.TestCase):
 def test_parallel_bound_dedup_and_no_downstream(self):
  with tempfile.TemporaryDirectory() as tmp:
   q=Queue(Path(tmp)/'q');keys=[]
   for i in range(3):
    p=Path(tmp)/str(i);p.write_bytes(str(i).encode());keys.append(q.enqueue(p,hashlib.sha256(p.read_bytes()).hexdigest(),'proof'))
   barrier=threading.Barrier(2);calls=[];lock=threading.Lock()
   class B:
    def preflight(self,j):pass
    def lookup(self,j):return {'id':j['sha256'],'material_id':'1','signature':j['md5'],'request_id':'r'} if j['key'] in calls else None
    def upload(self,j):
     with lock:calls.append(j['key'])
     barrier.wait(timeout=3);return {'code':0}
   out=upload_batch(q,keys+keys,lambda:B(),2)
   self.assertEqual(len(out),2);self.assertEqual(len(calls),2)
   self.assertTrue(all(j['status']=='upload_ready' for j in out))
   self.assertEqual(upload_batch(q,keys[:2],lambda:B(),2),[])
 def test_uncertain_upload_never_repeats(self):
  with tempfile.TemporaryDirectory() as tmp:
   q=Queue(Path(tmp)/'q');p=Path(tmp)/'c';p.write_bytes(b'x');key=q.enqueue(p,hashlib.sha256(b'x').hexdigest(),'proof');q.update(key,upload_intent=1)
   class B:
    def preflight(self,j):pass
    def lookup(self,j):return None
    def upload(self,j):raise AssertionError('repeat')
   out=upload_batch(q,[key],lambda:B(),2)
   self.assertEqual(out[0]['status'],'blocked');self.assertIn('uncertain',out[0]['error'])
