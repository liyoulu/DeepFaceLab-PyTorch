"""相册封面：排过序的相册，封面必须 = 排序后的第一张。

否则从封面飞进网格的过渡会"从 A 图飞到 B 图"，而且相册列表里看到的和点进去看到的第一张不一致。
跑法：python WebUI/tests/test_gallery_cover.py
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import faceid_browser as gallery


class CoverTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='gallery_cover_')
        self.group = Path(self.tmp.name) / 'faceid_group_a'
        self.group.mkdir(parents=True)
        for name in ('a.jpg', 'b.jpg', 'c.jpg'):
            (self.group / name).write_bytes(b'x')

    def tearDown(self):
        self.tmp.cleanup()

    def _sort(self, faces, by='blur'):
        (self.group / '.gallery-sort.json').write_text(
            json.dumps({'version': 1, 'by': by, 'faces': faces, 'metrics': [0] * len(faces)},
                       ensure_ascii=False), encoding='utf-8')

    def test_without_sort_it_is_the_first_file(self):
        self.assertEqual(gallery.cover_name(self.group), 'a.jpg')

    def test_with_sort_it_follows_the_saved_order(self):
        self._sort(['c.jpg', 'b.jpg', 'a.jpg'])
        self.assertEqual(gallery.cover_name(self.group), 'c.jpg')

    def test_sort_entries_that_no_longer_exist_are_skipped(self):
        (self.group / 'c.jpg').unlink()
        self._sort(['c.jpg', 'b.jpg', 'a.jpg'])
        self.assertEqual(gallery.cover_name(self.group), 'b.jpg')

    def test_empty_directory_returns_empty(self):
        empty = Path(self.tmp.name) / 'faceid_group_empty'
        empty.mkdir()
        self.assertEqual(gallery.cover_name(empty), '')


if __name__ == '__main__':
    unittest.main(verbosity=2)
