import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from liveclip.evidence_text_review import run


class SourcePositionTests(unittest.TestCase):
    text = '外层小颗粒摇粒绒，内层远红外发热面料。'

    def span(self, unit, start=None, end=None):
        return {'unit_id': unit, 'start': start, 'end': end}

    def raw(self):
        return {
            'facts': [
                {'category': 'fabric_texture', 'spans': [self.span('F000')]},
                {'category': 'thermal_heating', 'spans': [self.span('F001')]},
            ],
            'issues': [],
            'comparison': {'relation': 'equivalent', 'reference_span': None,
                           'actual_span': None, 'reason': '原文相同'},
        }

    def schema_keys(self, value):
        result = set()
        if isinstance(value, dict):
            result.update(value.get('properties', {}))
            for child in value.values():
                result.update(self.schema_keys(child))
        elif isinstance(value, list):
            for child in value:
                result.update(self.schema_keys(child))
        return result

    def seed(self, folder, label, prompt, schema, check):
        self.assertTrue(self.schema_keys(schema).isdisjoint(
            {'quote', 'reference_quote', 'actual_quote', 'decision', 'information_score'}))
        bound = json.loads(prompt.split('\nSOURCE_POSITIONS_JSON\n', 1)[1])
        self.assertTrue(all('text_start' not in u and 'text_end' not in u for u in bound['fact_units']))
        self.assertEqual(schema['properties']['comparison']['properties']['reference_span']
                         ['anyOf'][0]['properties']['unit_id']['enum'], ['REFERENCE'])
        raw = self.raw()
        system = 'position-only test'
        (folder / (label + '_input.json')).write_text(json.dumps({
            'model': 'test', 'prompt': prompt, 'system': system,
            'audio_sha256': None, 'images': []}))
        (folder / (label + '.json')).write_text(json.dumps(raw))
        cache = folder / 'model_cache'
        cache.mkdir(exist_ok=True)
        (cache / (label + '.json')).write_text(json.dumps({
            'status': 'complete', 'decision': raw, 'model': 'test',
            'audio_sha256': None, 'image_sha256': [],
            'prompt_sha256': hashlib.sha256(prompt.encode()).hexdigest(),
            'system_prompt_sha256': hashlib.sha256(system.encode()).hexdigest()}))
        return raw

    def test_new_review_accepts_positions_without_model_quotes_and_verifies_replay(self):
        from liveclip.sentence_production import verify_call
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            result = run(folder, self.text, self.text, 'audit', lambda: None, self.seed)
            self.assertEqual(result['decision'], 'pass')
            self.assertEqual(verify_call(folder, 'audit_enums'), result)
            def no_more_calls(*args):
                self.fail('Completed position-only node must be read back, not submitted again')
            self.assertEqual(run(folder, self.text, self.text, 'audit', lambda: None,
                                 no_more_calls), result)
            with self.assertRaises(ValueError):
                run(folder, self.text, '感谢大家下单，谢谢大家。', 'audit', lambda: None,
                    no_more_calls)
            receipt = json.loads((folder / 'audit_enums_source_quotes.json').read_text())
            self.assertEqual([x['quote'] for x in receipt['extracts']],
                             ['外层小颗粒摇粒绒', '内层远红外发热面料'])
            receipt['extracts'][0]['quote'] = '改写后的引文'
            (folder / 'audit_enums_source_quotes.json').write_text(json.dumps(receipt))
            with self.assertRaises(ValueError):
                verify_call(folder, 'audit_enums')

    def test_positions_extract_distinct_ranges_in_one_unit(self):
        from liveclip.source_quote_positions import extract
        text = '小颗粒摇粒绒内层远红外发热面料'
        raw = self.raw()
        raw['facts'][0]['spans'] = [self.span('F000', 0, 6)]
        raw['facts'][1]['spans'] = [self.span('F000', 8, len(text))]
        canonical, receipt = extract(text, text, raw)
        self.assertEqual([x['quote'] for x in canonical['facts']],
                         ['小颗粒摇粒绒', '远红外发热面料'])

    def test_noncontiguous_units_are_separate_extracts(self):
        from liveclip.source_quote_positions import extract
        text = '身上都臭味，喷香水都没有用，穿这个就可以了，还没有烦恼。'
        raw = self.raw()
        raw['facts'] = []
        raw['issues'] = [{'kind': 'chatter', 'spans': [self.span('F000'), self.span('F002')],
                          'reason': '待核对内容', 'missing_part': ''}]
        canonical, receipt = extract(text, text, raw)
        self.assertEqual([x['quote'] for x in canonical['issues']],
                         ['身上都臭味', '穿这个就可以了'])
        self.assertTrue(all(x['quote'] in text for x in receipt['extracts']))

    def test_bad_ids_offsets_extra_quotes_and_empty_ranges_fail_closed(self):
        from liveclip.source_quote_positions import extract
        changes = [self.span('F999'), self.span('F000', -1, 2),
                   self.span('F000', 0, 999), self.span('F000', 2, 2),
                   self.span('F000', True, 2), self.span('F000', None, 2),
                   self.span(['F000'])]
        for span in changes:
            raw = self.raw()
            raw['facts'][0]['spans'] = [span]
            with self.subTest(span=span), self.assertRaises(ValueError):
                extract(self.text, self.text, raw)
        raw = self.raw()
        raw['facts'][0]['quote'] = '模型写的引文'
        with self.assertRaises(ValueError):
            extract(self.text, self.text, raw)

    def test_asr_comparison_quotes_come_from_bound_text_ranges(self):
        from liveclip.source_quote_positions import extract
        actual = self.text.replace('远红外', '红外')
        raw = self.raw()
        raw['comparison'].update(reference_span=self.span('REFERENCE'),
                                 actual_span=self.span('ACTUAL'))
        canonical, receipt = extract(self.text, actual, raw)
        self.assertEqual(canonical['comparison']['reference_quote'], self.text)
        self.assertEqual(canonical['comparison']['actual_quote'], actual)
        raw['comparison']['reference_span']['unit_id'] = 'ACTUAL'
        with self.assertRaises(ValueError):
            extract(self.text, actual, raw)

    def legacy_receipt(self, folder, raw):
        from liveclip.sentence_pause import fact_units
        node = 'audit_evidence_v1_02'
        prompt = 'frozen legacy request\nEVIDENCE_BINDING_JSON\n' + json.dumps({
            'reference': self.text, 'actual': self.text,
            'fact_units': fact_units(self.text), 'role': 'audit'}, ensure_ascii=False)
        system = 'saved legacy system'
        (folder / (node + '_input.json')).write_text(json.dumps({
            'model': 'test', 'prompt': prompt, 'system': system,
            'audio_sha256': None, 'images': []}))
        (folder / (node + '.json')).write_text(json.dumps(raw))
        cache = folder / 'model_cache'
        cache.mkdir()
        (cache / 'saved.json').write_text(json.dumps({
            'status': 'complete', 'decision': raw, 'model': 'test',
            'audio_sha256': None, 'image_sha256': [],
            'prompt_sha256': hashlib.sha256(prompt.encode()).hexdigest(),
            'system_prompt_sha256': hashlib.sha256(system.encode()).hexdigest()}))
        return node

    def legacy_raw(self):
        return {'facts': [
            {'category': 'fabric_texture', 'evidence_ids': ['F000'], 'quote': '模型拼出的错误引文'},
            {'category': 'thermal_heating', 'evidence_ids': ['F001'], 'quote': '发热面料'}],
            'issues': [], 'comparison': {'relation': 'equivalent', 'reference_quote': '',
                                        'actual_quote': '', 'reason': '相同原话'}}

    def test_explicit_legacy_adaptation_uses_saved_ids_without_any_seed_call(self):
        from liveclip.source_quote_positions import authorize_adaptation
        from liveclip.sentence_production import verify_call
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            node = self.legacy_receipt(folder, self.legacy_raw())
            before = (folder / (node + '.json')).read_bytes()
            authorize_adaptation(folder, self.text, self.text, 'audit', node,
                                 'user approved program extraction', verify_call)
            def forbidden_seed(*args):
                self.fail('Saved-response adaptation must not call a model')
            result = run(folder, self.text, self.text, 'audit', lambda: None, forbidden_seed)
            self.assertEqual(result['decision'], 'pass')
            self.assertEqual(verify_call(folder, 'audit_enums'), result)
            self.assertEqual((folder / (node + '.json')).read_bytes(), before)
            receipt = json.loads((folder / 'audit_enums_source_quotes.json').read_text())
            self.assertEqual(receipt['extracts'][0]['quote'], '外层小颗粒摇粒绒')
            marker = folder / 'audit_source_positions_adaptation.json'
            data = json.loads(marker.read_text())
            data['authorization'] = 'changed authorization'
            marker.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                verify_call(folder, 'audit_enums')

    def test_legacy_adaptation_rejects_unknown_receipt_or_finished_verdict(self):
        from liveclip.source_quote_positions import authorize_adaptation
        from liveclip.sentence_production import verify_call
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            node = self.legacy_receipt(folder, self.legacy_raw())
            (folder / 'audit_enums.json').write_text('{}')
            with self.assertRaises(ValueError):
                authorize_adaptation(folder, self.text, self.text, 'audit', node, 'approved', verify_call)
            (folder / 'audit_enums.json').unlink()
            cache = folder / 'model_cache/saved.json'
            data = json.loads(cache.read_text())
            data['status'] = 'sending'
            cache.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                authorize_adaptation(folder, self.text, self.text, 'audit', node, 'approved', verify_call)

    def test_new_window_checks_use_positions_and_verify_extraction(self):
        from unittest.mock import patch
        from liveclip.empty_selection_review import review, validate_batch
        options = [{'id': 'W1', 'reference': self.text, 'start': 0, 'end': 15}]
        def window_seed(folder, label, prompt, schema, check):
            self.assertTrue(self.schema_keys(schema).isdisjoint({'quote', 'decision'}))
            raw = self.raw()
            return {'checks': [{'window_id': 'W1', 'product': '上衣',
                                'facts': raw['facts'], 'issues': []}]}
        with tempfile.TemporaryDirectory() as tmp, patch(
                'liveclip.evidence_text_review.enabled_windows', return_value=True):
            result = review(options, Path(tmp), lambda: None, window_seed, 8)
            self.assertEqual(len(result['choices']), 1)
            row = result['checks'][0]
            self.assertEqual(row['quote'], '外层小颗粒摇粒绒')
            changed = copy.deepcopy(row)
            changed['program_source_quotes']['extracts'][0]['quote'] = '伪造原话'
            with self.assertRaises(ValueError):
                validate_batch(options, {'checks': [changed]})

    def test_submitted_legacy_nodes_do_not_switch_request_contracts(self):
        from liveclip.source_quote_positions import use_positions
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / 'audit_evidence_v1_01_input.json').write_text('{}')
            (folder / 'window_checks_01_input.json').write_text('{}')
            self.assertFalse(use_positions(folder, 'audit'))
            self.assertFalse(use_positions(folder, 'window'))
            self.assertTrue(use_positions(folder, 'critic'))

    def test_identical_normalized_legacy_asr_uses_full_bound_source_positions(self):
        from liveclip.source_quote_adaptation import convert
        from liveclip.source_quote_positions import extract
        raw = self.legacy_raw()
        raw['comparison']['reference_quote'] = self.text.replace('，', '。')
        raw['comparison']['actual_quote'] = self.text.replace('。', '！')
        canonical, receipt = extract(self.text, self.text, convert(self.text, self.text, raw))
        self.assertEqual(canonical['comparison']['reference_quote'], self.text)
        self.assertEqual(canonical['comparison']['actual_quote'], self.text)

    def test_frozen_position_request_reuses_its_exact_old_layout(self):
        from liveclip.source_quote_positions import payload, SCHEMA
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            label = 'audit_source_positions_v2_01'
            old_prompt = 'old source layout\nSOURCE_POSITIONS_JSON\n' + json.dumps(
                payload(self.text, self.text, 'audit'), ensure_ascii=False)
            (folder / (label + '_input.json')).write_text(json.dumps({
                'model': 'test', 'prompt': old_prompt, 'system': 'test', 'schema': SCHEMA,
                'audio_sha256': None, 'images': []}))
            def seed(out, node, prompt, schema, check):
                self.assertEqual(prompt, old_prompt)
                self.assertEqual(node, label)
                return self.raw()
            self.assertEqual(run(folder, self.text, self.text, 'audit', lambda: None,
                                 seed)['decision'], 'pass')

    def test_unknown_model_outcome_stops_without_a_second_submission(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as tmp:
            seed = Mock(side_effect=RuntimeError('unknown request outcome'))
            with self.assertRaises(RuntimeError):
                run(Path(tmp), self.text, self.text, 'audit', lambda: None, seed)
            self.assertEqual(seed.call_count, 1)

    def test_changed_pinned_input_and_frozen_local_receipt_never_trigger_model_retry(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as tmp:
            seed = Mock(side_effect=ValueError('Pinned model input changed'))
            with self.assertRaises(ValueError):
                run(Path(tmp), self.text, self.text, 'audit', lambda: None, seed)
            self.assertEqual(seed.call_count, 1)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / 'audit_enums_source_quotes.json').write_text('{"changed":true}')
            seed = Mock(wraps=self.seed)
            with self.assertRaises(ValueError):
                run(folder, self.text, self.text, 'audit', lambda: None, seed)
            self.assertEqual(seed.call_count, 1)

