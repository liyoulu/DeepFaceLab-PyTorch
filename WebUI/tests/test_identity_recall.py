"""断裂帧召回判定：identify() 分数 + 邻居一致性。

跑法：python WebUI/tests/test_identity_recall.py
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from MergeStudio.core import identity_recall as recall


def rec(frame, status='matched', score=None, person='P'):
    return {'frame': frame, 'status': status, 'score': score,
            'person_id': person if status == 'matched' else ''}


class ClassifyTests(unittest.TestCase):
    def test_bracketed_low_score_is_auto(self):
        rows = [rec(1204), rec(1205), rec(1206, 'identity_unmatched', 0.44), rec(1207), rec(1208)]
        result = recall.classify(rows, threshold=0.5, tolerance=0.08)
        self.assertEqual([e['frame'] for e in result['auto']], [1206], '上下都是同一人，应自动接回')
        self.assertAlmostEqual(result['auto'][0]['threshold'], 0.44)
        self.assertEqual(result['ranges'], [{'start': 1206, 'end': 1206, 'threshold': 0.44}])

    def test_score_below_tolerance_goes_to_review(self):
        rows = [rec(10), rec(11), rec(12, 'identity_unmatched', 0.20), rec(13), rec(14)]
        result = recall.classify(rows, threshold=0.5, tolerance=0.08)
        self.assertEqual(result['auto'], [])
        self.assertEqual([e['frame'] for e in result['review']], [12])

    def test_person_change_is_not_recalled(self):
        rows = [rec(20, person='P'), rec(21, person='P'),
                rec(22, 'identity_unmatched', 0.48),
                rec(23, person='Q'), rec(24, person='Q')]
        result = recall.classify(rows, threshold=0.5, tolerance=0.08)
        self.assertEqual(result['auto'], [], '前后不是同一人不能接回')
        self.assertTrue(result['review'] or result['unresolved'])

    def test_too_few_neighbours(self):
        rows = [rec(30), rec(31, 'identity_unmatched', 0.46), rec(32)]
        result = recall.classify(rows, threshold=0.5, tolerance=0.08, span=1, min_neighbors=3)
        self.assertEqual(result['auto'], [])
        self.assertEqual(result['unresolved'][0]['reason'], 'few-neighbours')

    def test_no_neighbours(self):
        result = recall.classify([rec(40, 'identity_unmatched', 0.45)], threshold=0.5)
        self.assertEqual(result['unresolved'][0]['reason'], 'no-neighbours')

    def test_missing_score_goes_to_review_not_auto(self):
        rows = [rec(50), rec(51), rec(52, 'identity_unmatched', None), rec(53), rec(54)]
        result = recall.classify(rows, threshold=0.5)
        self.assertEqual(result['auto'], [], '没分数不能自动接回')
        self.assertEqual(result['review'][0]['reason'], 'no-score')

    def test_ranges_merge_adjacent_frames(self):
        rows = [rec(100), rec(101),
                rec(102, 'identity_unmatched', 0.44), rec(103, 'identity_unmatched', 0.44),
                rec(104), rec(105)]
        result = recall.classify(rows, threshold=0.5)
        self.assertEqual(result['ranges'], [{'start': 102, 'end': 103, 'threshold': 0.44}],
                         '相邻且阈值相同的应合成一段')

    def test_ambiguous_status_is_treated_as_break(self):
        rows = [rec(200), rec(201), rec(202, 'identity_ambiguous', 0.47), rec(203), rec(204)]
        result = recall.classify(rows, threshold=0.5)
        self.assertEqual([e['frame'] for e in result['auto']], [202])


class ReferenceTests(unittest.TestCase):
    def test_count_by_segment_length(self):
        self.assertEqual(recall.reference_count(60), 1, '短片段一张就够')
        self.assertEqual(recall.reference_count(300), 3)
        self.assertEqual(recall.reference_count(601), 5)
        self.assertEqual(recall.reference_count('x'), 1, '坏输入不报错')

    def test_picks_dispersed_same_person(self):
        import numpy as np
        base = np.array([1.0, 0, 0, 0], np.float32)
        near = [base, (base + np.array([.1, .02, 0, 0], np.float32)) / 1.0,
                np.array([.8, .6, 0, 0], np.float32), np.array([.7, .7, .05, 0], np.float32)]
        other = np.array([0, 1.0, 0, 0], np.float32)     # 完全不同的人
        picked = recall.pick_references(near + [other], 3)
        self.assertLessEqual(len(picked), 3)
        for v in picked:
            self.assertGreater(float(np.asarray(v) @ (base / np.linalg.norm(base))), 0.45,
                               '不能把别人选进来')

    def test_drops_near_duplicates(self):
        import numpy as np
        same = np.array([1.0, 0, 0, 0], np.float32)
        picked = recall.pick_references([same, same, same], 3)
        self.assertEqual(len(picked), 1, '完全一样的只留一张')

    def test_empty_is_safe(self):
        self.assertEqual(recall.pick_references([], 5), [])
        self.assertEqual(recall.pick_references(None, 5), [])


if __name__ == '__main__':
    unittest.main(verbosity=2)

