import unittest,tempfile,json,hashlib
from pathlib import Path
from liveclip.temporal_pilot.runner import inspect_prior
class AcquisitionReferenceTests(unittest.TestCase):
 def fixture(self,d):
  r=Path(d).resolve();sha='a'*64;source=r/'source.mp4';source.write_bytes(b'source');manifest=r/'data/temporal_pilot/inbox'/sha/'manifest.json';manifest.parent.mkdir(parents=True);manifest.write_text(json.dumps({'source':str(source),'source_sha256':sha}))
  receipt=r/'data/video_acquisition/test/handoff_verified.json';receipt.parent.mkdir(parents=True);receipt.write_text(json.dumps({'manifest':str(manifest),'source_and_sha_match':True,'copied_journal_and_evidence_hashes_match':True}))
  samples=receipt.parent/'samples.json';samples.write_text('[]')
  p=r/'outputs/hourly_runs/test/run_state.json';p.parent.mkdir(parents=True)
  state={'scope':'video_acquisition_handoff_only','status':'checked_acquisition_handed_off','model_calls':0,'samples_path':str(samples),'samples_sha256':hashlib.sha256(b'[]').hexdigest(),'peaks':[{'status':'handed_off','manifest':str(manifest),'receipt':str(receipt)}]}
  p.write_text(json.dumps(state));return {'root':str(r),'source':str(source),'source_sha256':sha},p,state
 def test_verified_acquisition_only_reference_does_not_block_clipping(self):
  with tempfile.TemporaryDirectory() as d:
   job,p,state=self.fixture(d);inspect_prior(job)
 def test_paid_or_unverified_or_extra_clipping_state_still_blocks(self):
  for change in ({'model_calls':1},{'scope':'clipping'},{'clips':['something']},{'samples_sha256':'b'*64}):
   with tempfile.TemporaryDirectory() as d:
    job,p,state=self.fixture(d);p.write_text(json.dumps(state|change))
    with self.assertRaises(ValueError):inspect_prior(job)
 def test_real_historical_review_still_blocks_even_with_acquisition_handoff(self):
  with tempfile.TemporaryDirectory() as d:
   job,p,state=self.fixture(d);(Path(job['root'])/'outputs/review_report.json').write_text(json.dumps({'source_sha256':job['source_sha256']}))
   with self.assertRaises(ValueError):inspect_prior(job)
