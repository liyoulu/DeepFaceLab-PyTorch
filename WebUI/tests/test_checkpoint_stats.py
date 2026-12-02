"""检查点回退：训练停着/读不到 stdout 时，用 `.dat` 里的 loss 窗口给出 SRC/DST MEAN。

跑法：python WebUI/tests/test_checkpoint_stats.py
"""
import pickle
import sys
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import checkpoint_stats


def write_dat(directory, name, rows, iter=1000, base=0, mtime=None):
    path = Path(directory) / name
    with path.open('wb') as stream:
        pickle.dump({'iter': iter, 'loss_base_iter': base,
                     'loss_history': [[float(a), float(b)] for a, b in rows],
                     'options': {}, 'sample_for_preview': None,
                     'choosed_gpu_indexes': None}, stream)
    if mtime is not None:
        import os
        os.utime(path, (mtime, mtime))
    return path


class CheckpointStatsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='ckpt_stats_')
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_means_come_from_the_recent_window(self):
        model = self.base / 'model_身份C'
        model.mkdir()
        rows = [(0.5, 0.6)] * 3000 + [(0.2, 0.3)] * 2000     # 后 2000 行才是"现在"
        write_dat(model, '身份C_SAEHD_data.dat', rows, iter=4028522)
        result = checkpoint_stats.summary(model, window=2000)
        self.assertEqual(result['status'], 'ready')
        self.assertAlmostEqual(result['src'], 0.2, places=4)
        self.assertAlmostEqual(result['dst'], 0.3, places=4)
        self.assertEqual(result['count'], 2000)
        self.assertEqual(result['source'], 'checkpoint')
        self.assertIn('CHECKPOINT MEAN', result['note'])

    def test_backup_files_are_ignored(self):
        model = self.base / 'model'
        model.mkdir()
        write_dat(model, 'A_SAEHD_data.dat.bak-20261021', [(0.9, 0.9)], iter=1)
        write_dat(model, 'A_SAEHD_data.dat', [(0.1, 0.2)], iter=42)
        self.assertEqual(checkpoint_stats.find_checkpoint(model).name, 'A_SAEHD_data.dat')
        self.assertEqual(checkpoint_stats.summary(model)['iter'], 42)

    def test_missing_or_corrupt_checkpoint_is_pending(self):
        empty = self.base / 'empty'
        empty.mkdir()
        self.assertEqual(checkpoint_stats.summary(empty)['status'], 'pending')
        broken = self.base / 'broken'
        broken.mkdir()
        (broken / 'X_SAEHD_data.dat').write_bytes(b'not a pickle')
        self.assertEqual(checkpoint_stats.summary(broken)['status'], 'pending')

    def test_resolve_prefers_the_running_model_dir(self):
        """默认目录里有旧 dat 时，不能被它骗走（实测捡到了两天前的 身份B）。"""
        stale = self.base / 'model'
        stale.mkdir()
        write_dat(stale, '身份B_SAEHD_data.dat', [(0.5, 0.5)], iter=10,
                  mtime=time.time() - 2 * 86400)
        running = self.base / 'model_身份C'
        running.mkdir()
        write_dat(running, '身份C_SAEHD_data.dat', [(0.2, 0.3)], iter=20)
        self.assertEqual(checkpoint_stats.resolve_model_dir(running, stale), running)

    def test_resolve_falls_back_to_the_newest_sibling(self):
        for name, iter_value in (('older', 1), ('newer', 2)):
            model = self.base / name
            model.mkdir()
            write_dat(model, name + '_SAEHD_data.dat', [(0.1, 0.2)], iter=iter_value,
                      mtime=time.time() - (1000 if name == 'older' else 0))
        empty = self.base / 'target_without_dat'
        empty.mkdir()
        resolved = checkpoint_stats.resolve_model_dir(empty)
        self.assertEqual(resolved.name, 'newer')


class TerminalFallbackTests(unittest.TestCase):
    """训练在读不到 stdout 日志时，`training_output()` 仍要用检查点补上均值。"""

    class _FakeProcess:
        pid = 4242

        def __init__(self, model_dir):
            self._model_dir = str(model_dir)

        def cmdline(self):
            return ['python.exe', 'main.py', 'train', '--model-dir', self._model_dir]

        def open_files(self):
            return []

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='ckpt_terminal_')
        self.base = Path(self.tmp.name)
        self.model = self.base / 'model_身份C'
        self.model.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_terminal_falls_back_to_the_checkpoint(self):
        from WebUI import training_output
        write_dat(self.model, '身份C_SAEHD_data.dat', [(0.2, 0.3)] * 50, iter=4028522)
        data = training_output.training_output(6789, process=self._FakeProcess(self.model))
        self.assertEqual(data['summary']['status'], 'ready')
        self.assertEqual(data['summary']['source'], 'checkpoint')
        self.assertAlmostEqual(data['summary']['src'], 0.2, places=4)
        self.assertIn('CHECKPOINT MEAN', data['summary']['note'])
        # 终端本身仍然是"读不到"
        self.assertEqual(data['streams'], [])
        self.assertEqual(data['status'], 'unavailable')

    def test_no_checkpoint_leaves_it_pending(self):
        from WebUI import training_output
        data = training_output.training_output(6789, process=self._FakeProcess(self.model))
        self.assertEqual(data['summary']['status'], 'pending')
        self.assertIn('等待模型保存后的区间均值', data['summary']['message'])


class EstimatorTests(unittest.TestCase):
    """Δ/H 不用等 3 次保存：检查点斜率 × 终端实测速度。"""

    def test_trend_is_a_per_iteration_slope(self):
        import tempfile, shutil
        root = tempfile.mkdtemp(prefix='trend_')
        try:
            model = Path(root) / 'model'
            model.mkdir()
            rows = [(0.4 - 0.0001 * i, 0.5 - 0.0002 * i) for i in range(500)]
            write_dat(model, 'A_SAEHD_data.dat', rows, iter=500)
            slope = checkpoint_stats.trend(model, window=500)
            self.assertAlmostEqual(slope['src_per_iter'], -0.0001, places=6)
            self.assertAlmostEqual(slope['dst_per_iter'], -0.0002, places=6)
            self.assertEqual(slope['rows'], 500)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_speed_comes_from_the_terminal_lines(self):
        from WebUI import training_output
        line = '[21:31:58][#4028830][1000ms][lr:5.00e-05][0.3][0.2]\n'
        self.assertAlmostEqual(training_output.iterations_per_hour(line * 20), 3600.0, places=3)
        slow = '[21:31:58][#4028830][2.00s][lr:5.00e-05][0.3][0.2]\n'
        self.assertAlmostEqual(training_output.iterations_per_hour(slow * 20), 1800.0, places=3)
        self.assertIsNone(training_output.iterations_per_hour('no timing here'))

    def test_estimate_multiplies_slope_by_speed(self):
        import tempfile, shutil
        from WebUI import training_output
        root = tempfile.mkdtemp(prefix='estimate_')
        try:
            model = Path(root) / 'model'
            model.mkdir()
            rows = [(0.4 - 0.0001 * i, 0.5 - 0.0002 * i) for i in range(500)]
            write_dat(model, 'A_SAEHD_data.dat', rows, iter=500)
            streams = [{'name': 'train',
                        'text': '[21:31:58][#1][1000ms][lr:5e-05][0.3][0.2]\n' * 20}]
            guess = training_output.estimated_rate(streams, model)
            self.assertTrue(guess['estimated'])
            self.assertAlmostEqual(guess['src_per_hour'], -0.0001 * 3600.0, places=4)
            self.assertAlmostEqual(guess['dst_per_hour'], -0.0002 * 3600.0, places=4)
            self.assertIn('估算', guess['note'])
            # 没有速度就老老实实不给
            self.assertIsNone(training_output.estimated_rate([], model))
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == '__main__':
    unittest.main(verbosity=2)
