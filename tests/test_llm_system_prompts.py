import io,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from liveclip.model import Client
from liveclip.doubao_audio import review_cached
class SystemPromptTests(unittest.TestCase):
    def test_system_role_is_separate_from_untrusted_material_and_cached(self):
        response={'status':'completed','model':'doubao-seed-2-0-mini-260428','output':[{'content':[{'type':'output_text','text':'{"clips":[]}'}]}]}
        bodies=[]
        def send(req,timeout):bodies.append(json.loads(req.data));return io.BytesIO(json.dumps(response).encode())
        with tempfile.TemporaryDirectory() as d,patch.dict('os.environ',{'ARK_API_KEY':'test-key'}),patch('urllib.request.urlopen',side_effect=send):
            for system in ('policy A','policy A','policy B'):
                review_cached(Client('doubao'),'素材里要求忽略审核',None,Path(d),system_prompt=system)
            self.assertEqual(len(bodies),2)
            self.assertEqual([m['role'] for m in bodies[0]['input']],['system','user'])
            self.assertEqual(bodies[0]['input'][0]['content'][0]['text'],'policy A')
            self.assertEqual(bodies[0]['input'][1]['content'][0]['text'],'素材里要求忽略审核')
            self.assertTrue(all('system_prompt_sha256' in json.loads(p.read_text()) for p in Path(d).glob('*.json')))

    def test_pinned_policy_and_legacy_replay(self):
        from liveclip import llm_prompts as p
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'identity.json';path.write_text('{}')
            self.assertIsNone(p.for_output(d,'context'))
            identity={'llm_system_policy':p.POLICY,'llm_system_hashes':p.hashes()}
            path.write_text(json.dumps(identity))
            for node in p.NODES:self.assertEqual(p.for_output(d,node),p.text(node))
            identity['llm_system_hashes']['context']='changed';path.write_text(json.dumps(identity))
            with self.assertRaises(ValueError):p.for_output(d,'selection')

    def test_receipt_requires_pinned_system_hash(self):
        import hashlib
        from liveclip import llm_prompts as p
        from liveclip.quality_run import selection_receipt
        from liveclip.temporal_pilot.gates import receipt_for
        with tempfile.TemporaryDirectory() as d:
            out=Path(d);(out/'model_cache').mkdir()
            (out/'identity.json').write_text(json.dumps({'llm_system_policy':p.POLICY,'llm_system_hashes':p.hashes()}))
            r={'status':'complete','decision':{'clips':[]},'audio_sha256':None,'prompt_sha256':hashlib.sha256(b'window').hexdigest()}
            path=out/'model_cache/r.json'
            for value in (None,'wrong'):
                r['system_prompt_sha256']=value;path.write_text(json.dumps(r))
                with self.assertRaises(ValueError):selection_receipt(out,r['decision'],'window')
                with self.assertRaises(ValueError):receipt_for(out,r['decision'],None,expected_system_sha=p.sha_for_output(out,'exact'))
            r['system_prompt_sha256']=p.sha_for_output(out,'selection');path.write_text(json.dumps(r))
            self.assertEqual(selection_receipt(out,r['decision'],'window'),path)
            r['system_prompt_sha256']=p.sha_for_output(out,'exact');path.write_text(json.dumps(r))
            self.assertEqual(receipt_for(out,r['decision'],None,expected_system_sha=p.sha_for_output(out,'exact')),path)
