"""身份阈值推荐算法。

设计要点：推荐"能修好的最大阈值"（而不是越低越好），否则为了消灭 12 帧闪脸
会让别处认错人。

跑法：python WebUI/tests/test_identity_recommend.py
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from MergeStudio.core import identity_recommend as rec


def scores(*pairs):
    return [{'frame': f, 'score': s} for f, s in pairs]


class BreaksTests(unittest.TestCase):
    def test_frames_below_threshold_are_breaks(self):
        data = scores((1, 0.62), (2, 0.41), (3, 0.50), (4, 0.38))
        self.assertEqual(rec.breaks_at(data, 0.5), [2, 4], '严格小于才算断裂')

    def test_equal_score_is_not_a_break(self):
        self.assertEqual(rec.breaks_at(scores((7, 0.5)), 0.5), [])

    def test_garbage_is_ignored(self):
        data = [None, 'x', {'frame': 'a', 'score': 0.1}, {'frame': 3}, {'frame': 4, 'score': float('nan')},
                {'frame': 5, 'score': 0.2}]
        self.assertEqual(rec.breaks_at(data, 0.5), [5])

    def test_ranges_merge_adjacent_frames(self):
        self.assertEqual(rec.ranges_from_frames([1204, 1205, 1206, 3200, 3202]),
                         [{'start': 1204, 'end': 1206}, {'start': 3200, 'end': 3200},
                          {'start': 3202, 'end': 3202}], 'gap=1 时相差 2 帧要分段')

    def test_gap_widens_merging(self):
        self.assertEqual(rec.ranges_from_frames([3200, 3202], gap=2),
                         [{'start': 3200, 'end': 3202}])


class RecommendTests(unittest.TestCase):
    def test_picks_the_largest_threshold_that_clears_all_breaks(self):
        # 最低分 0.41 → 0.42 就能全部救回，不该推荐 0.35
        data = scores((10, 0.55), (11, 0.41), (12, 0.45), (13, 0.60))
        result = rec.recommend(data, base=0.5)
        self.assertEqual(result['status'], 'ok')
        self.assertAlmostEqual(result['recommended'], 0.40,
                               msg='分数 0.41 需要阈值 <= 0.41，按 0.02 步长就是 0.40')
        self.assertEqual(result['before'], [11, 12])
        self.assertEqual(result['after'], [])
        self.assertEqual(result['ranges'], [{'start': 11, 'end': 12}])

    def test_no_breaks_reports_nothing_to_do(self):
        result = rec.recommend(scores((1, 0.9), (2, 0.8)), base=0.5)
        self.assertEqual(result['status'], 'no-breaks')
        self.assertIsNone(result['recommended'])
        self.assertEqual(result['ranges'], [])

    def test_empty_scores_is_not_an_error(self):
        self.assertEqual(rec.recommend([], base=0.5)['status'], 'no-breaks')
        self.assertEqual(rec.recommend(None, base=0.5)['status'], 'no-breaks')

    def test_unfixable_within_bounds(self):
        data = scores((1, 0.05), (2, 0.10))       # 低到 0.30 也救不回来
        result = rec.recommend(data, base=0.5)
        self.assertEqual(result['status'], 'unfixable')
        self.assertIsNone(result['recommended'], '不要假装能修好')

    def test_floor_is_respected(self):
        data = scores((1, 0.35))
        result = rec.recommend(data, base=0.6, floor=0.4)
        self.assertEqual(result['status'], 'unfixable', '低于下限不算可修')

    def test_step_resolution(self):
        data = scores((1, 0.431))
        result = rec.recommend(data, base=0.5, step=0.02)
        self.assertAlmostEqual(result['recommended'], 0.42,
                               msg='分数 0.431 需要阈值 <= 0.431，按 0.02 步长是 0.42')

    def test_base_is_reported_back(self):
        result = rec.recommend(scores((1, 0.41)), base=0.55)
        self.assertAlmostEqual(result['base'], 0.55)


if __name__ == '__main__':
    unittest.main(verbosity=2)
