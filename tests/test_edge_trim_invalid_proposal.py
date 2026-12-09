import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from tests import test_edge_trim as fixtures
from liveclip.edge_trim import attempt

class InvalidProposalTests(unittest.TestCase):
 def test_invalid_frozen_proposal_preserves_original_rejection_and_does_not_render(self):
  fixture=fixtures.Tests()
  with tempfile.TemporaryDirectory() as tmp:
   work=Path(tmp);origin=work/'candidate_00';origin.mkdir();raw=fixture.raw()
   for p,v in [(origin/'result.json',raw),(origin/'plan.json',fixture.original()),(work/'sentence_timeline.json',fixture.timeline()),(work/'selected.json',[fixture.original()])]:p.write_text(json.dumps(v))
   with patch('liveclip.edge_trim.seed_text',return_value={'skip':False,'start_word':4,'end_word':16,'reason':'proposal'}),patch('liveclip.edge_trim.make_plan',side_effect=ValueError('Trim unchanged or still explicit promotion')),patch('liveclip.sentence_pause_pipeline.process_candidate') as render:
    result,folder,waiting=attempt(raw,origin,work,'source',lambda:None)
    self.assertEqual(result,raw);self.assertEqual(folder,origin);self.assertFalse(waiting);render.assert_not_called()
   proof=json.loads((origin/'edge_trim/attempt_01/proposal_rejected.json').read_text());self.assertEqual(proof['reason'],'Trim unchanged or still explicit promotion')
   self.assertEqual(json.loads((origin/'result.json').read_text()),raw)

 def test_repeated_second_proposal_retains_first_rejected_revision_without_rerender(self):
  fixture=fixtures.Tests()
  with tempfile.TemporaryDirectory() as tmp:
   work=Path(tmp);origin=work/'candidate_00';origin.mkdir();raw=fixture.raw()
   for p,v in [(origin/'result.json',raw),(origin/'plan.json',fixture.original()),(work/'sentence_timeline.json',fixture.timeline()),(work/'selected.json',[fixture.original()])]:p.write_text(json.dumps(v))
   def render(source,sha,w,tl,folder,n,check,lo,hi,strict):return {**raw,'source_start':w['start'],'source_end':w['end'],'reference':w['reference'],'actual':w['reference']}
   with patch('liveclip.edge_trim.seed_text',side_effect=lambda folder,*args:fixture.store_choice(folder,{'skip':False,'start_word':4,'end_word':16,'reason':'repeat'})),patch('liveclip.sentence_pause_pipeline.process_candidate',side_effect=render) as render_call,patch('liveclip.sentence_production.verify_raw_result'):
    self.assertTrue(attempt(raw,origin,work,'source',lambda:None)[2])
    result,folder,waiting=attempt(raw,origin,work,'source',lambda:None)
    self.assertEqual(result['status'],'text_rejected');self.assertEqual(folder,origin/'edge_trim/attempt_01');self.assertFalse(waiting);self.assertEqual(render_call.call_count,1)
   proof=json.loads((origin/'edge_trim/attempt_02/proposal_rejected.json').read_text());self.assertEqual(proof['reason'],'Repeated edge trim selection')
 def test_terminal_proposal_with_missing_completion_receipt_never_submits_again(self):
  fixture=fixtures.Tests()
  with tempfile.TemporaryDirectory() as tmp:
   work=Path(tmp);origin=work/'candidate_00';origin.mkdir();raw=fixture.raw();d=origin/'edge_trim/attempt_01';d.mkdir(parents=True)
   for p,v in [(origin/'result.json',raw),(origin/'plan.json',fixture.original()),(work/'sentence_timeline.json',fixture.timeline()),(work/'selected.json',[fixture.original()]),(d/'choice.json',{'skip':False,'start_word':4,'end_word':16,'reason':'old'})]:p.write_text(json.dumps(v))
   with patch('liveclip.edge_trim.seed_text',side_effect=AssertionError('must never submit')):
    with self.assertRaises((ValueError,FileNotFoundError)):attempt(raw,origin,work,'source',lambda:None)

if __name__=='__main__':unittest.main()
