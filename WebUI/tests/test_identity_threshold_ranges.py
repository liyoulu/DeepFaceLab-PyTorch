"""导出 Stage 3 的「帧区间 → 身份阈值」局部覆盖。

闪脸只发生在少数几帧，全局降阈值会让别处认错人。所以用区间覆盖：
只在断裂帧上用低阈值，其余保持全局值。

跑法：python WebUI/tests/test_identity_threshold_ranges.py
"""
import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PIPELINE = ROOT / 'MergeStudio' / 'core' / 'export_pipeline.py'
SOURCE = PIPELINE.read_text(encoding='utf-8')


def load_helper():
    """只取纯函数 threshold_for_frame，避免 import 整个管线（会拖 torch/onnx）。"""
    tree = ast.parse(SOURCE)
    node = next(n for n in tree.body
                if isinstance(n, ast.FunctionDef) and n.name == 'threshold_for_frame')
    ns = {}
    exec(ast.get_source_segment(SOURCE, node), ns)
    return ns['threshold_for_frame']


class ThresholdForFrameTests(unittest.TestCase):
    def setUp(self):
        self.pick = load_helper()
        self.ranges = [
            {'start': 1204, 'end': 1206, 'threshold': 0.42},
            {'start': 3200, 'end': 3218, 'threshold': 0.40},
        ]

    def test_inside_range_uses_override(self):
        self.assertAlmostEqual(self.pick(1205, 0.5, self.ranges), 0.42)
        self.assertAlmostEqual(self.pick(3205, 0.5, self.ranges), 0.40)

    def test_outside_ranges_keeps_global(self):
        for frame in (0, 1203, 1207, 3199, 3219, 99999):
            self.assertAlmostEqual(self.pick(frame, 0.5, self.ranges), 0.5, msg=str(frame))

    def test_boundaries_are_inclusive(self):
        self.assertAlmostEqual(self.pick(1204, 0.5, self.ranges), 0.42)
        self.assertAlmostEqual(self.pick(1206, 0.5, self.ranges), 0.42)

    def test_first_matching_range_wins(self):
        ranges = [{'start': 0, 'end': 100, 'threshold': 0.30},
                  {'start': 0, 'end': 100, 'threshold': 0.45}]
        self.assertAlmostEqual(self.pick(50, 0.5, ranges), 0.30)

    def test_reversed_range_is_tolerated(self):
        ranges = [{'start': 3200, 'end': 3190, 'threshold': 0.41}]
        self.assertAlmostEqual(self.pick(3195, 0.5, ranges), 0.41)

    def test_broken_entries_are_ignored(self):
        ranges = [None, 'x', {'start': 'a', 'end': 5, 'threshold': 0.3},
                  {'start': 10, 'end': 20, 'threshold': 'b'},
                  {'start': 30, 'end': 40, 'threshold': 0.44}]
        self.assertAlmostEqual(self.pick(15, 0.5, ranges), 0.5, '坏条目跳过')
        self.assertAlmostEqual(self.pick(35, 0.5, ranges), 0.44, '后面的好条目仍生效')

    def test_values_are_clamped(self):
        self.assertAlmostEqual(self.pick(5, 0.5, [{'start': 0, 'end': 9, 'threshold': 0.0}]), 0.01)
        self.assertAlmostEqual(self.pick(5, 0.5, [{'start': 0, 'end': 9, 'threshold': 2.0}]), 0.99)

    def test_nan_and_garbage_frame_are_safe(self):
        nan = float('nan')
        self.assertAlmostEqual(self.pick(5, nan, None), 0.5, 'NaN 基准值退回 0.5')
        self.assertAlmostEqual(self.pick('oops', 0.5, self.ranges), 0.5, '坏帧号退回全局')

    def test_no_overrides_is_passthrough(self):
        self.assertAlmostEqual(self.pick(1205, 0.47, None), 0.47)


class WiringTests(unittest.TestCase):
    def test_stage3_accepts_ranges_and_uses_helper(self):
        tree = ast.parse(SOURCE)
        node = next(n for n in tree.body
                    if isinstance(n, ast.FunctionDef) and n.name == '_stage3_match_faces')
        params = [a.arg for a in node.args.args]
        self.assertIn('identity_threshold_ranges', params)
        self.assertIn('threshold_for_frame(frame_idx', SOURCE, '逐脸匹配要用区间阈值')
        self.assertIn("settings.get('threshold_overrides')", SOURCE)

    def test_export_entry_accepts_ranges(self):
        tree = ast.parse(SOURCE)
        node = next(n for n in tree.body
                    if isinstance(n, ast.FunctionDef) and n.name == 'run_export_pipeline')
        self.assertIn('identity_threshold_ranges', [a.arg for a in node.args.args])

    def test_identify_receives_the_range_threshold(self):
        self.assertIn('identify(compute_embedding(face_crop), people, _thr)', SOURCE,
                      'identify 必须用当前帧算出来的阈值，而不是全局值')
        self.assertIn("'threshold':_thr", SOURCE, 'evidence 里记下实际用的阈值')


if __name__ == '__main__':
    unittest.main(verbosity=2)
