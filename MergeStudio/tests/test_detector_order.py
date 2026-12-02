"""检测器场景说明 + 贴边脸外扩。

跑法：python MergeStudio/tests/test_detector_order.py
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PARAMS_JS = ROOT / 'MergeStudio' / 'ui' / 'js' / 'params.js'
PIPELINE = ROOT / 'MergeStudio' / 'core' / 'detector' / 'pipeline.py'


class DetectorOrderTests(unittest.TestCase):
    def test_default_detector_is_first_in_list(self):
        js = PARAMS_JS.read_text(encoding='utf-8')
        block = js[js.index('var detectors = ['):js.index('];', js.index('var detectors = ['))]
        first = block.split('\n')[1]
        self.assertIn("'RetinaFace_10g'", first, '默认检测器要排第一')
        self.assertIn('当前默认', first)

    def test_detector_guidance_avoids_unverified_edge_and_batch_promises(self):
        js = PARAMS_JS.read_text(encoding='utf-8')
        self.assertNotIn('贴边优先', js)
        self.assertNotIn('批量导出推荐', js)
        self.assertIn('整片优先，大脸需抽查', js)
        self.assertIn('近景备选，注意漏脸', js)

    def test_no_duplicate_detector_entries(self):
        js = PARAMS_JS.read_text(encoding='utf-8')
        block = js[js.index('var detectors = ['):js.index('];', js.index('var detectors = ['))]
        import re
        values = re.findall(r"v: '([^']+)'", block)
        self.assertEqual(len(values), len(set(values)), '下拉里不能有重复项: %s' % values)

    def test_every_entry_has_a_value(self):
        import re
        js = PARAMS_JS.read_text(encoding='utf-8')
        block = js[js.index('var detectors = ['):js.index('];', js.index('var detectors = ['))]
        entries = [line for line in block.split('\n') if 'v:' in line]
        self.assertGreaterEqual(len(entries), 12, '检测器不应被误删')
        for line in entries:
            self.assertRegex(line, r"v: '[A-Za-z0-9_]+',\s+label: '",
                             '每项都要有 v 与 label（下拉标签要能说明用途）')


class PaddingTests(unittest.TestCase):
    def test_pad_wraps_the_image_and_reports_offset(self):
        import numpy as np
        from MergeStudio.core.detector.pipeline import pad_for_detection
        image = np.zeros((100, 200, 3), dtype=np.uint8)
        padded, dx, dy = pad_for_detection(image, 0.06)
        self.assertEqual(dx, dy, '外扩应四周等量')
        self.assertEqual(dx, int(round(100 * 0.06)), '按短边 6% 取')
        self.assertEqual(padded.shape[0], 100 + 2 * dy)
        self.assertEqual(padded.shape[1], 200 + 2 * dx)

    def test_pad_can_be_disabled(self):
        import numpy as np
        from MergeStudio.core.detector.pipeline import pad_for_detection
        image = np.zeros((50, 50, 3), dtype=np.uint8)
        padded, dx, dy = pad_for_detection(image, 0)
        self.assertEqual((dx, dy), (0, 0))
        self.assertIs(padded, image)

    def test_detect_and_align_uses_the_padded_image(self):
        text = PIPELINE.read_text(encoding='utf-8')
        self.assertIn('pad_fraction: float = 0.06', text, '要能按参数关掉外扩')
        self.assertIn('padded_image, pad_dx, pad_dy = pad_for_detection(image, pad_fraction)', text,
                      '外扩要作用在原始输入图上')
        self.assertIn('detector.extract(working_image)', text, '检测要在外扩图上跑')
        self.assertIn('rect[:4],np.float32)*scale_factor - [pad_dx,pad_dy,pad_dx,pad_dy]', text,
                      '框坐标要减回原图')

    def test_dead_self_padding_helper_is_gone(self):
        text = PIPELINE.read_text(encoding='utf-8')
        self.assertNotIn('_is_self_padding_detector', text, '没人调用的死函数应删除')


if __name__ == '__main__':
    unittest.main(verbosity=2)
