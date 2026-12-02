"""贴边/大脸构图：外扩顺序 + 用点云反算框。

跑法：python MergeStudio/tests/test_edge_face.py
"""
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PIPELINE = ROOT / 'MergeStudio' / 'core' / 'detector' / 'pipeline.py'


class PaddingOrderTests(unittest.TestCase):
    def test_pad_happens_before_downscale(self):
        """先外扩再缩放：贴边脸在足够分辨率上补上下文。"""
        text = PIPELINE.read_text(encoding='utf-8')
        body = text[text.index('def detect_and_align('):]
        pad_at = body.index('pad_for_detection(image, pad_fraction)')
        resize_at = body.index('working_image = cv2.resize(padded_image')
        self.assertLess(pad_at, resize_at, '外扩必须发生在 fixed_window 缩放之前')

    def test_offset_is_scaled_with_the_image(self):
        text = PIPELINE.read_text(encoding='utf-8')
        self.assertIn('rect[:4],np.float32)*scale_factor - [pad_dx,pad_dy,pad_dx,pad_dy]', text,
                      '外扩偏移要跟缩放一起换算')

    def test_pad_amount_uses_the_original_size(self):
        from MergeStudio.core.detector.pipeline import pad_for_detection
        image = np.zeros((720, 1080, 3), np.uint8)
        padded, dx, dy = pad_for_detection(image, 0.06)
        self.assertEqual(dx, int(round(720 * 0.06)))
        self.assertEqual(padded.shape[0], 720 + 2 * dy)


class LandmarkBoxTests(unittest.TestCase):
    def test_box_follows_the_points(self):
        from MergeStudio.core.detector.pipeline import box_from_landmarks
        pts = np.float32([[100, 200], [300, 200], [200, 400], [150, 350], [250, 350]])
        l, t, r, b = box_from_landmarks(pts, 0.12)
        self.assertLess(l, 100, '左侧要留余量')
        self.assertLess(t, 200, '上方要留额头')
        self.assertGreater(r, 300)
        self.assertGreater(b, 400, '下方要留下巴')
        # 余量按各自跨度算（宽 200 → 24，高 200 → 24）
        self.assertAlmostEqual(l, 100 - 24, places=3)

    def test_box_rejects_degenerate_input(self):
        from MergeStudio.core.detector.pipeline import box_from_landmarks
        self.assertIsNone(box_from_landmarks([]))
        self.assertIsNone(box_from_landmarks([[1, 2]]))

    def test_face_rect_uses_the_point_box(self):
        text = (PIPELINE.parent / 'alignment.py').read_text(encoding='utf-8')
        self.assertIn('box = box_from_landmarks(pts, expand=.12)', text,
                      'face_rect 要优先用点云反算')
        self.assertIn("'face_rect': tuple(int(v) for v in box)", text)

    def test_transform_mat_still_uses_landmarks(self):
        """框只用于显示/上报，对齐矩阵仍按点云算（合成质量不受影响）。"""
        text = (PIPELINE.parent / 'alignment.py').read_text(encoding='utf-8')
        self.assertIn('mat = get_transform_mat(pts, 256, FACE_TYPES[face_type])', text)


if __name__ == '__main__':
    unittest.main(verbosity=2)
