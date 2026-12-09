import unittest
from liveclip.doubao_clips import require_semantic_selection, safe_bounds


class BoundaryLocatorRegression(unittest.TestCase):
    def candidate(self, first, last):
        return dict(first_words=first, last_words=last,
                    semantic_complete=True, semantic_evidence='cached source quotes')

    def test_repeated_tail_inside_opening_uses_covering_occurrence(self):
        text = '一号链接它就有四个颜色，它就有四个颜色'
        require_semantic_selection(self.candidate(text, '它就有四个颜色'), text)

    def test_reversed_quotes_stay_rejected(self):
        with self.assertRaises(ValueError):
            require_semantic_selection(self.candidate('第二句话', '第一句话'), '第一句话第二句话')

    def test_partial_tail_inside_opening_stays_rejected(self):
        with self.assertRaises(ValueError):
            require_semantic_selection(self.candidate('完整开头还有后文', '完整开头'), '完整开头还有后文')

    def test_overlength_distinguished_from_invalid_timestamp(self):
        with self.assertRaisesRegex(ValueError, 'Candidate exceeds 30-second limit'):
            safe_bounds(29.66, 60.35, [], 362)

    def test_out_of_source_still_invalid_timing(self):
        with self.assertRaisesRegex(ValueError, 'Invalid model timing'):
            safe_bounds(350, 390, [], 362)

    def test_valid_bounds_unchanged(self):
        self.assertEqual(safe_bounds(10, 20, [(9.8, 10), (20, 20.8)], 362), (9.96, 20.5))

    def test_duration_reason_is_explained(self):
        from liveclip.clip_progress import reason_text
        self.assertEqual(reason_text({'reason': 'Candidate exceeds 30-second limit'}),
                         '候选片段超过30秒，需重新选择完整短段')
