"""检测几何门槛（plausibility）单元测试：只用构造的框/五点数据，不跑模型。

跑法：python -m pytest MergeStudio/tests/test_detection_plausibility.py -q
背景：TinyMog 把渔网袜等纹理检成脸框，框进 2d106 标点前要用几何合理性挡一道。
"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from MergeStudio.core.detector.plausibility import (  # noqa: E402
    GatedDetector, anatomy_ok, filter_boxes, filter_faces, plausible)


def face_kps(cx=500.0, cy=100.0, iod=34.0, angle=0.0):
    """构造一张正立人脸比例的五点：双眼距 iod，嘴宽≈iod，鼻尖居中。"""
    half = iod / 2.0
    pts = np.array([
        [cx - half, cy],           # 图左眼
        [cx + half, cy],           # 图右眼
        [cx, cy + iod * 0.55],     # 鼻尖
        [cx - iod * 0.5, cy + iod],  # 图左嘴角
        [cx + iod * 0.5, cy + iod],  # 图右嘴角
    ], np.float32)
    if angle:
        rot = np.array([[np.cos(angle), -np.sin(angle)],
                        [np.sin(angle), np.cos(angle)]], np.float32)
        pts = (pts - [cx, cy + iod * 0.5]) @ rot.T + [cx, cy + iod * 0.5]
    return pts


class PlausibilityTests(unittest.TestCase):
    BOX = (400.0, 50.0, 600.0, 220.0)   # 宽 200：iod=34 → iod_rel=0.17?? 用宽 100 的框

    def test_frontal_face_passes(self):
        box = (480.0, 60.0, 580.0, 180.0)          # 宽 100，iod=34 → 0.34
        self.assertTrue(plausible(box, face_kps(cx=530.0, cy=95.0)))

    def test_tilted_face_passes(self):
        box = (480.0, 60.0, 580.0, 180.0)
        self.assertTrue(plausible(box, face_kps(cx=530.0, cy=120.0, angle=np.radians(30.0))),
                        '倾角 30° 的真脸要放行（门槛在脸自身朝向下判断）')

    def test_texture_cluster_kps_fail(self):
        # 渔网纹理误检的典型形态：五点挤在框角一小撮，iod/框宽远小于 0.2
        box = (100.0, 500.0, 400.0, 700.0)          # 宽 300
        kps = face_kps(cx=130.0, cy=560.0, iod=10.0)  # iod_rel=0.033
        self.assertFalse(plausible(box, kps))

    def test_scattered_kps_fail_by_iod_max(self):
        box = (480.0, 60.0, 580.0, 180.0)           # 宽 100
        kps = face_kps(cx=530.0, cy=95.0, iod=90.0)  # iod_rel=0.9，五点散到框外
        self.assertFalse(plausible(box, kps))

    def test_upside_down_kps_fail_anatomy(self):
        box = (480.0, 60.0, 580.0, 180.0)
        kps = face_kps(cx=530.0, cy=120.0)[:, ::-1].copy() * np.float32(-1)  # 上下翻转
        self.assertFalse(anatomy_ok(kps), '倒置五官不能过 anatomy 门')

    def test_nonfinite_kps_fail(self):
        box = (480.0, 60.0, 580.0, 180.0)
        kps = face_kps(cx=530.0, cy=95.0)
        kps[2] = (np.nan, np.nan)
        self.assertFalse(plausible(box, kps))

    def test_kps_missing_passes(self):
        # 多角度路径只有框：门槛不放行也不拦截（框合法性之外不乱杀）
        self.assertTrue(plausible((10.0, 10.0, 60.0, 60.0), None))

    def test_degenerate_box_fails(self):
        self.assertFalse(plausible((50.0, 10.0, 10.0, 60.0), None), 'r<=l 的框要挡')
        self.assertFalse(plausible((np.nan, 10.0, 60.0, 60.0), None))

    def test_filter_faces_keeps_real_drops_junk(self):
        good = ((480.0, 60.0, 580.0, 180.0), face_kps(cx=530.0, cy=95.0))
        junk = ((100.0, 500.0, 400.0, 700.0), face_kps(cx=130.0, cy=560.0, iod=10.0))
        self.assertEqual(filter_faces([good, junk]), [good])

    def test_filter_boxes_passes_plain_boxes(self):
        boxes = [(10.0, 10.0, 60.0, 60.0), (50.0, 10.0, 10.0, 60.0)]
        self.assertEqual(filter_boxes(boxes), [boxes[0]])


class _FakeDetector:
    def __init__(self, kps_faces=None, extract_faces=None):
        self._kps_faces = kps_faces or []
        self._extract_faces = extract_faces
        self.det_thresh = 0.5                # 用于验证属性透传

    def extract_with_kps(self, img, *a, **k):
        return list(self._kps_faces)

    def extract(self, img, *a, **k):
        return [list(self._extract_faces or [])]


class GatedDetectorTests(unittest.TestCase):
    GOOD = ((480.0, 60.0, 580.0, 180.0), face_kps(cx=530.0, cy=95.0).tolist())
    JUNK = ((100.0, 500.0, 400.0, 700.0), face_kps(cx=130.0, cy=560.0, iod=10.0).tolist())

    def test_extract_with_kps_is_filtered(self):
        gated = GatedDetector(_FakeDetector(kps_faces=[self.GOOD, self.JUNK]))
        self.assertEqual(gated.extract_with_kps(None), [self.GOOD])

    def test_extract_keeps_wrapper_shape(self):
        degenerate = (50.0, 10.0, 10.0, 60.0)          # r<=l：框非法必挡
        gated = GatedDetector(_FakeDetector(extract_faces=[degenerate]))
        self.assertEqual(gated.extract(None), [[]], '全被挡时保持 [[...]] 外层形态')
        gated = GatedDetector(_FakeDetector(extract_faces=[self.GOOD[0], degenerate]))
        self.assertEqual(gated.extract(None), [[self.GOOD[0]]])

    def test_extract_passes_kpsless_boxes(self):
        # 无五点的候选（多角度路径）只查框合法性：纹理框交给标点后的 quality 门
        gated = GatedDetector(_FakeDetector(extract_faces=[self.JUNK[0]]))
        self.assertEqual(gated.extract(None), [[self.JUNK[0]]])

    def test_attributes_pass_through(self):
        gated = GatedDetector(_FakeDetector())
        self.assertEqual(gated.det_thresh, 0.5, 'DetectorEvidence/_session_on_cuda 靠透传工作')

    def test_detect_evidence_counts_only_gated_candidates(self):
        """候选全被门槛挡掉的帧记 not_detected（raw_detections=0），不再计入 alignment_failed。"""
        from MergeStudio.core import merge_diagnostics as diag
        def fake(detector, *args, **kwargs):
            detector.extract_with_kps(None)          # 走一遍真实计数路径
            return []
        with patch('MergeStudio.core.detector.pipeline.detect_and_align', side_effect=fake):
            _, record = diag.detect_evidence(_FakeDetector(kps_faces=[self.JUNK]), object(), None)
        self.assertEqual(record['raw_detections'], 0, '垃圾候选应在计数前被门槛挡掉')
        self.assertEqual(record['status'], 'not_detected')

    def test_capability_probe_follows_wrapped_detector(self):
        """hasattr 必须跟随被包装的检测器：它没有 extract_with_kps 时包装器也"没有"。

        回归：GatedDetector 曾无条件定义 extract_with_kps，pipeline.detect_and_align
        的 hasattr 能力探测被误判，YoloV8Face（只有 extract）整片崩成
        processing_failed（31979 帧，2026-11-29 端到端实测）。
        """
        from MergeStudio.core.detector.plausibility import GatedDetector

        class ExtractOnly:                       # YoloV8Face 形态：只有 extract
            def extract(self, img, *a, **k):
                return [[]]

        class WithKps(_FakeDetector):
            pass

        self.assertFalse(hasattr(GatedDetector(ExtractOnly()), 'extract_with_kps'))
        self.assertTrue(hasattr(GatedDetector(WithKps()), 'extract_with_kps'))
        gated = GatedDetector(WithKps(kps_faces=[self.GOOD]))
        self.assertEqual(len(gated.extract_with_kps(None)), 1)

    def test_detect_evidence_counts_kept_candidates(self):
        from MergeStudio.core import merge_diagnostics as diag
        def fake(detector, *args, **kwargs):
            detector.extract_with_kps(None)
            return []
        with patch('MergeStudio.core.detector.pipeline.detect_and_align', side_effect=fake):
            _, record = diag.detect_evidence(_FakeDetector(kps_faces=[self.GOOD]), object(), None)
        self.assertEqual(record['raw_detections'], 1)
        self.assertEqual(record['status'], 'alignment_failed')


if __name__ == '__main__':
    unittest.main()
