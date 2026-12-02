"""删图不应该让模糊度/直方图排序重算。

跑法：python WebUI/tests/test_gallery_sort_keep.py
"""
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SOURCE = ROOT / 'tools' / 'faceid_browser.py'


def load_helpers():
    """只取两个纯函数，避免 import 整个服务脚本（它会起 HTTP）。"""
    import ast
    src = SOURCE.read_text(encoding='utf-8')
    tree = ast.parse(src)
    wanted = {'_sort_prune', '_sort_covers'}
    ns = {'os': os}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in wanted:
            exec(ast.get_source_segment(src, node), ns)
    return ns['_sort_prune'], ns['_sort_covers']


class SortKeepTests(unittest.TestCase):
    def setUp(self):
        self.prune, self.covers = load_helpers()
        self.state = {
            'by': 'blur', 'set': '',
            'faces': ['a.jpg', 'b.jpg', 'c.jpg', 'd.jpg'],
            'metrics': [4.0, 3.0, 2.0, 1.0],
            'ns': [40, 30, 20, 10],
            'raw': [0.4, 0.3, 0.2, 0.1],
            'ema': [0.04, 0.03, 0.02, 0.01],
        }

    def test_deleting_some_keeps_the_rest_of_the_order(self):
        pruned = self.prune(self.state, ['d.jpg', 'b.jpg'])
        self.assertEqual(pruned['faces'], ['b.jpg', 'd.jpg'], '保持原顺序，只剔除被删的')
        self.assertEqual(pruned['metrics'], [3.0, 1.0], 'metrics 要跟着同一批下标剔')
        self.assertEqual(pruned['raw'], [0.3, 0.1])
        self.assertEqual(pruned['ema'], [0.03, 0.01])
        self.assertEqual(pruned['ns'], [30, 10])

    def test_no_deletion_means_no_change(self):
        self.assertIsNone(self.prune(self.state, list(self.state['faces'])))

    def test_added_files_are_not_covered(self):
        self.assertFalse(self.covers(self.state, ['a.jpg', 'b.jpg', 'new.jpg']),
                         '新增文件必须重算')
        self.assertTrue(self.covers(self.state, ['a.jpg', 'b.jpg']), '只删文件可以复用')

    def test_parallel_arrays_stay_aligned(self):
        pruned = self.prune(self.state, ['a.jpg', 'c.jpg'])
        for key in ('faces', 'metrics', 'ns', 'raw', 'ema'):
            self.assertEqual(len(pruned[key]), 2, key)

    def test_mismatched_array_length_is_ignored(self):
        broken = dict(self.state, metrics=[1.0])
        pruned = self.prune(broken, ['a.jpg'])
        self.assertEqual(pruned['faces'], ['a.jpg'])
        self.assertNotIn('metrics', pruned, '长度不匹配时不要写坏数据')


if __name__ == '__main__':
    unittest.main(verbosity=2)
