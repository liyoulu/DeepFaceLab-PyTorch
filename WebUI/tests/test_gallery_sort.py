"""脸册（相册）排序：进度接口必须轻、结果从组接口读、顶栏内边距与侧栏对齐。

背景（2026-10-21）：48k 张的「模糊度」排序跑完 100%，前端却停在"排序中… 80%"，看不到结果。
原因是 `/api/sort-status` 把整份 1.2MB 的 faces/metrics 放在轮询响应里带回去，
浏览器把这条长响应掐断后 `api()` 抛异常，前端整段静默结束。
现在进度接口只回 progress，结果一律由前端重开组（`/api/group/<组>`）去读。

跑法：python WebUI/tests/test_gallery_sort.py
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

GROUP = 'faceid_group_test'
COUNT = 24


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def make_fixture(directory: Path) -> None:
    """一组内容各不相同的小图（模糊度必须真的不同，否则顺序没意义）。"""
    import numpy as np
    import cv2

    group = directory / GROUP
    group.mkdir(parents=True, exist_ok=True)
    for i in range(COUNT):
        size = 48 + i * 3
        img = np.zeros((size, size, 3), np.uint8)
        # 交错的黑白格 + 一点噪声：清晰度随 i 单调变化，排序结果可断言
        img[::max(2, 8 - i % 6), ::max(2, 8 - i % 6)] = 255
        cv2.imwrite(str(group / f'{i:03d}.png'), img)


class GallerySortTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='gallery_sort_')
        cls.root = Path(cls.tmp.name)
        make_fixture(cls.root)
        cls.port = free_port()
        cls.base = f'http://127.0.0.1:{cls.port}'
        cls.proc = subprocess.Popen(
            [sys.executable, '-m', 'tools.faceid_browser', '--root', str(cls.root),
             '--port', str(cls.port), '--no-register'],
            cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.time() + 40
        while time.time() < deadline:
            try:
                cls.get('/api/groups')
                return
            except OSError:
                time.sleep(0.3)
        raise RuntimeError('脸册服务没起来')

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        try:
            cls.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            cls.proc.kill()
        cls.tmp.cleanup()

    @classmethod
    def get(cls, path):
        with urllib.request.urlopen(cls.base + path, timeout=15) as response:
            return json.loads(response.read().decode('utf-8'))

    @classmethod
    def post(cls, path, payload):
        request = urllib.request.Request(
            cls.base + path, data=json.dumps(payload).encode('utf-8'),
            headers={'Content-Type': 'application/json'}, method='POST')
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode('utf-8'))

    def test_progress_response_is_small_and_result_lives_in_the_group(self):
        started = self.post('/api/sort', {'group': GROUP, 'by': 'blur'})
        self.assertTrue(started.get('running'))
        self.assertEqual(started.get('total'), COUNT)

        sizes, last = [], {}
        for _ in range(200):
            time.sleep(0.2)
            with urllib.request.urlopen(self.base + '/api/sort-status', timeout=15) as response:
                raw = response.read()
            sizes.append(len(raw))
            last = json.loads(raw.decode('utf-8'))
            if not last.get('running'):
                break

        self.assertLess(max(sizes), 4096, '进度接口不该带 faces/metrics')
        self.assertNotIn('faces', last)
        self.assertNotIn('metrics', last)
        self.assertIsNone(last.get('error'))
        self.assertTrue(last.get('ready'), '算完要标记 ready')
        self.assertEqual(last.get('count'), COUNT)

        group = self.get(f'/api/group/{GROUP}')
        self.assertEqual(len(group['faces']), COUNT)
        order = (group.get('sort') or {})
        self.assertEqual(order.get('by'), 'blur')
        self.assertEqual(len(order['faces']), COUNT)
        self.assertEqual(sorted(order['faces']), sorted(group['faces']), '排序不能丢图或多图')
        metrics = order['metrics']
        self.assertEqual(metrics, sorted(metrics), '模糊度从小到大（最糊在前）')
        self.assertFalse(group.get('sort_stale'))


    def test_json_endpoints_are_not_cached(self):
        """接口必须 no-store：否则浏览器复用 /api/group 的旧 JSON，换排序看起来"切不过去"。"""
        for path in (f'/api/group/{GROUP}', '/api/sort-status', '/api/groups'):
            with urllib.request.urlopen(self.base + path, timeout=15) as response:
                header = (response.headers.get('Cache-Control') or '').lower()
            self.assertIn('no-store', header, f'{path} 少了 no-store')

    def test_missing_group_fails_loudly_instead_of_hanging(self):
        """组名不存在时 worker 必须在 try 里失败并收尾。

        之前 _sort_worker 把 resolve_group/os.listdir 放在 try 外面，组名写错就线程直接死掉，
        _sort_state 永远停在 running=True —— 前端一直转「正在读取训练 loss…」，连错误都看不到。
        """
        self.post('/api/sort', {'group': 'no_such_group_xyz', 'by': 'blur'})
        deadline = time.time() + 30
        last = {}
        while time.time() < deadline:
            last = self.get('/api/sort-status')
            if not last.get('running'):
                break
            time.sleep(0.1)
        self.assertFalse(last.get('running'), '不能停在 running=True')
        self.assertTrue(last.get('error'), '要给出错误原因')

    def test_hist_sort_produces_monotonic_order(self):
        """直方图相似度排序：48k 那台机器上要 5 分钟，这里用 24 张图验算路是否通。"""
        self.post('/api/sort', {'group': GROUP, 'by': 'hist'})
        deadline = time.time() + 60
        last = {}
        while time.time() < deadline:
            time.sleep(0.1)
            last = self.get('/api/sort-status')
            if not last.get('running'):
                break
        self.assertIsNone(last.get('error'))
        self.assertTrue(last.get('ready'))
        order = (self.get(f'/api/group/{GROUP}').get('sort') or {})
        self.assertEqual(order.get('by'), 'hist')
        self.assertEqual(len(order.get('faces') or []), COUNT)
        metrics = order['metrics']
        self.assertEqual(metrics, sorted(metrics), '相关系数从小到大（最离群在前）')

    def test_superseded_worker_does_not_write(self):
        """被新排序顶掉的旧 worker 不许落盘 —— 否则两个任务会互相覆盖（"直方排序没生效"的旧成因）。"""
        from tools import faceid_browser as gallery
        target = self.root / GROUP / '.gallery-sort.json'
        before = target.read_bytes() if target.exists() else None
        gallery._sort_gen[0] += 10                 # 让下面这次调用拿着过期代数
        gallery._sort_worker(str(self.root), GROUP, 'blur', '', 0)
        after = target.read_bytes() if target.exists() else None
        self.assertEqual(after, before, '过期任务不能写排序文件')

    def test_sorting_a_directory_without_images_reports_an_error(self):
        """根目录只放了子夹（没有图）时排序要报错，不能悄悄写一份空顺序。"""
        self.post('/api/sort', {'group': '.', 'by': 'hist'})
        deadline = time.time() + 20
        last = {}
        while time.time() < deadline:
            time.sleep(0.1)
            last = self.get('/api/sort-status')
            if not last.get('running'):
                break
        self.assertFalse(last.get('running'))
        self.assertIn('没有图片', last.get('error') or '')

    def test_cancel_endpoint_is_a_noop_when_nothing_runs(self):
        """取消接口在空闲时回 cancelled=False（前端点取消不会报错）。"""
        with urllib.request.urlopen(urllib.request.Request(
                self.base + '/api/sort-cancel', data=b'{}', method='POST',
                headers={'Content-Type': 'application/json'}), timeout=15) as response:
            payload = json.loads(response.read().decode('utf-8'))
        self.assertEqual(payload.get('cancelled'), False)

    def test_shell_dirs_reports_current_root_only_outside_workspace(self):
        """侧边栏子项要和右边网格一致：先给 current；根不在 workspace 里时不列 src/dst。"""
        payload = self.get('/api/shell-dirs')
        self.assertTrue(payload.get('current'), '必须有 current')
        self.assertEqual(os.path.normcase(os.path.abspath(payload['current']['path'])),
                         os.path.normcase(os.path.abspath(str(self.root))))
        self.assertIn('label', payload['current'])
        self.assertEqual(payload['current']['count'], COUNT, 'count = 图片总数（含各组），不是组数')
        self.assertNotIn('src', payload, '根不在 workspace 里时 src/dst 和右边显示的不是一回事，不该列')
        self.assertNotIn('dst', payload)

    def test_toolbar_left_padding_matches_sidebar(self):
        """顶栏左内边距 = 侧栏右内边距（都是 var(--sp-2)）。"""
        from tools import faceid_browser as gallery
        html = gallery.HTML
        self.assertIn('padding:10px 16px 10px var(--sp-2)', html)


if __name__ == '__main__':
    unittest.main(verbosity=2)
