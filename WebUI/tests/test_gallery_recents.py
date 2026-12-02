"""侧边栏「最近用过的目录」：标签推导、去重、限量、落盘。

跑法：python WebUI/tests/test_gallery_recents.py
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


class RecentsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='gallery_recents_')
        self.base = Path(self.tmp.name)
        # 用临时文件顶替 logs/ui-services/gallery-roots.json
        self.store = self.base / 'gallery-roots.json'
        self._orig = gallery._recents_path
        gallery._recents_path = lambda: str(self.store)

    def tearDown(self):
        gallery._recents_path = self._orig
        self.tmp.cleanup()

    def _triple(self, model='身份B_SAEHD'):
        """造一个 workspace/{model/<模型名>_data.dat + 备份目录, data_dst/aligned} 结构。

        模型本体是直接摊在 model 目录里的 `<名字>_<类型>_data.dat`；
        同目录下的 `_pre-restart-*` / `*_autobackups` / `XSeg` 是备份和子模型，不能被当成模型名。
        """
        ws = self.base / 'Shenbian'
        model_dir = ws / 'model'
        model_dir.mkdir(parents=True)
        (model_dir / f'{model}_data.dat').write_bytes(b'')
        (model_dir / '_pre-restart-20261018_0601').mkdir()
        (model_dir / f'{model}_autobackups').mkdir()
        aligned = ws / 'data_dst' / 'aligned'
        aligned.mkdir(parents=True)
        return ws, aligned

    def test_triple_label_shows_model_name(self):
        _, aligned = self._triple()
        self.assertEqual(gallery.root_label(aligned), '身份B_SAEHD · dst')

    def test_src_side_and_missing_model(self):
        ws = self.base / 'Other'
        (ws / 'model').mkdir(parents=True)          # model 目录存在但里面没有 *_data.dat
        src = ws / 'data_src' / 'aligned'
        src.mkdir(parents=True)
        self.assertEqual(gallery.root_label(src), 'Other · src')

    def test_backup_dirs_are_not_mistaken_for_the_model(self):
        ws, aligned = self._triple()
        self.assertEqual(gallery.root_label(aligned), '身份B_SAEHD · dst')

    def test_grouped_directory_is_marked(self):
        grouped = self.base / '身份C_video'
        (grouped / 'faceid_group_000').mkdir(parents=True)
        (grouped / 'faceid_group_000' / 'a.jpg').write_bytes(b'x')
        self.assertEqual(gallery.root_label(grouped), '身份C_video · 分组')

    def test_remember_puts_newest_first_and_dedupes(self):
        _, aligned = self._triple()
        other = self.base / '身份C_video'
        other.mkdir()
        gallery.remember_root(aligned)
        gallery.remember_root(other)
        gallery.remember_root(aligned)               # 再打开一次 → 回到最前，且不重复
        items = json.loads(self.store.read_text(encoding='utf-8'))
        self.assertEqual([Path(i['path']).name for i in items], ['aligned', '身份C_video'])
        self.assertEqual(items[0]['label'], '身份B_SAEHD · dst')

    def test_remember_keeps_only_eight(self):
        for i in range(11):
            d = self.base / f'dir{i:02d}'
            d.mkdir()
            gallery.remember_root(d)
        items = json.loads(self.store.read_text(encoding='utf-8'))
        self.assertEqual(len(items), 8)
        self.assertEqual(Path(items[0]['path']).name, 'dir10')

    def test_missing_directories_are_dropped_on_read(self):
        keep = self.base / 'keep'
        keep.mkdir()
        gone = self.base / 'gone'
        gone.mkdir()
        gallery.remember_root(gone)
        gallery.remember_root(keep)
        gone.rmdir()                                 # 目录没了
        labels = [Path(r['path']).name for r in gallery.recent_roots(8)]
        self.assertEqual(labels, ['keep'])

    def test_corrupt_store_is_not_fatal(self):
        self.store.write_text('{ not json', encoding='utf-8')
        self.assertEqual(gallery.recent_roots(8), [])
        d = self.base / 'x'
        d.mkdir()
        gallery.remember_root(d)                     # 坏文件也能自愈
        self.assertEqual(len(gallery.recent_roots(8)), 1)


    def test_root_parts_shortens_the_triple_for_the_sidebar(self):
        """三元组在侧栏里只写 src/dst，模型名进小标题（否则 232px 侧栏里会折行）。"""
        ws, aligned = self._triple()
        self.assertEqual(gallery.root_parts(aligned), ('dst', '身份B_SAEHD'))
        src = ws / 'data_src' / 'aligned'
        src.mkdir(parents=True)
        self.assertEqual(gallery.root_parts(src), ('src', '身份B_SAEHD'))

    def test_root_parts_leaves_plain_directories_whole(self):
        grouped = self.base / '身份C_video'
        (grouped / 'faceid_group_000').mkdir(parents=True)
        (grouped / 'faceid_group_000' / 'a.jpg').write_bytes(b'x')
        self.assertEqual(gallery.root_parts(grouped), ('身份C_video · 分组', ''))


    def test_stray_group_folder_does_not_shrink_the_count(self):
        """data_src/aligned 里残留一个 faceid_group_new 时，数字要是图片总数（曾是 2974 显示成 1）。"""
        _, aligned = self._triple()
        for i in range(5):
            (aligned / f'img{i}.jpg').write_bytes(b'x')
        (aligned / 'faceid_group_new').mkdir()
        self.assertEqual(gallery.album_stats(aligned)['images'], 5)
        self.assertEqual(gallery.root_label(aligned), '身份B_SAEHD · dst')

    def test_grouped_album_counts_every_image_and_marks_itself(self):
        grouped = self.base / '身份C_video'
        (grouped / 'faceid_group_000').mkdir(parents=True)
        (grouped / 'faceid_group_008').mkdir()
        for i in range(3):
            (grouped / 'faceid_group_000' / f'a{i}.jpg').write_bytes(b'x')
        (grouped / 'faceid_group_008' / 'b.jpg').write_bytes(b'x')
        (grouped / 'root.jpg').write_bytes(b'x')
        stats = gallery.album_stats(grouped)
        self.assertEqual((stats['images'], stats['groups'], stats['top']), (5, 2, 1))
        self.assertEqual(gallery.root_label(grouped), '身份C_video · 分组')


    def test_port_guard_refuses_a_second_instance(self):
        """固定端口被占时不许再起第二个实例（否则两个进程同时 listen，看到的根忽左忽右）。"""
        import socket
        from WebUI import service_host as host
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            sock.listen(1)
            port = sock.getsockname()[1]
            with self.assertRaises(SystemExit) as raised:
                host._require_free_port(port)
        self.assertIn('已被占用', str(raised.exception))


if __name__ == '__main__':
    unittest.main(verbosity=2)
