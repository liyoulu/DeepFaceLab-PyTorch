"""节点复用不能只看 idx：删除/排序后 allFaces 错位，必须连名字一起比。

这是"删完图还留在 UI 上"的回归来源：
- 复用前每次 replaceChildren 全部重建，删完自然是新列表；
- 复用后 paintGridWindow 只在 dataset.idx 变化时更新，而删除后
  下标仍从 0 开始排 → idx 相等 → 不更新 → 屏幕上还是旧图。

跑法：python WebUI/tests/test_gallery_reuse_guard.py
"""
import ast
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SOURCE = ROOT / 'tools' / 'faceid_browser.py'


class ReuseGuardTests(unittest.TestCase):
    def setUp(self):
        self.src = SOURCE.read_text(encoding='utf-8')

    def test_source_compares_name_not_only_index(self):
        self.assertIn("el.dataset.idx !== String(idx) || el.dataset.name !== allFaces[idx]",
                      self.src, '复用判定必须同时比较名字')

    def test_update_payload_is_the_current_face(self):
        self.assertIn('win.updateFaceEl(el, allFaces[idx], idx)', self.src)

    def test_paint_is_called_after_delete(self):
        """删除后必须强制重绘（force=true 会绕过行列相同就提前 return 的短路）。"""
        self.assertIn('paintGridWindow(win, true);', self.src)

    def test_win_carries_update_face_el(self):
        self.assertIn('updateFaceEl: host.updateFaceEl', self.src,
                      'updateFaceEl 要通过 host 传进窗口对象（作用域在 openGroup 里）')


if __name__ == '__main__':
    unittest.main(verbosity=2)
