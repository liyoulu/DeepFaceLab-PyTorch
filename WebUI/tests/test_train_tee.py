"""训练日志 tee：不管怎么启动，看板都能读到终端。

看板读终端的机制是"训练进程打开着的日志文件"（psutil.open_files），
所以从控制台启动时必须额外落一份 `logs/train.log`。

跑法：python WebUI/tests/test_train_tee.py
"""
import io
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import train_tee


class TrainTeeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='train_tee_')
        self.root = Path(self.tmp.name)
        (self.root / 'logs').mkdir()
        self.saved = (sys.stdout, sys.stderr)
        # 让 install() 看到"stdout 不是文件"：StringIO 的 fileno() 会抛异常
        sys.stdout = io.StringIO()
        sys.stderr = io.StringIO()
        self.saved_max, self.saved_keep = train_tee.MAX_BYTES, train_tee.KEEP_BYTES

    def tearDown(self):
        train_tee.close()
        sys.stdout, sys.stderr = self.saved
        train_tee.MAX_BYTES, train_tee.KEEP_BYTES = self.saved_max, self.saved_keep
        self.tmp.cleanup()

    def test_install_writes_a_log_that_stays_open(self):
        path = train_tee.install(self.root)
        self.assertEqual(path, self.root / 'logs' / 'train.log')
        print('[#0001234] src 0.1 dst 0.2')
        sys.stdout.flush()
        self.assertIn('[#0001234]', path.read_text(encoding='utf-8'))
        # 句柄要一直开着：看板正是靠 open_files() 找到它的
        self.assertIsNotNone(train_tee._handle)
        self.assertFalse(train_tee._handle.closed)

    def test_install_is_idempotent(self):
        first = train_tee.install(self.root)
        second = train_tee.install(self.root)
        self.assertEqual(first, second)
        print('once')
        sys.stdout.flush()
        self.assertEqual(first.read_text(encoding='utf-8').count('once'), 1)

    def test_redirected_stdout_is_left_alone(self):
        """启动器已经把 stdout 重定向到 training-resume.log 时不要重复落一份。"""
        target = self.root / 'logs' / 'training-resume.log'
        with target.open('w', encoding='utf-8') as handle:
            sys.stdout = handle
            self.assertIsNone(train_tee.install(self.root))
        self.assertFalse((self.root / 'logs' / 'train.log').exists())

    def test_rotation_keeps_the_tail(self):
        train_tee.MAX_BYTES = 200
        train_tee.KEEP_BYTES = 80
        path = self.root / 'logs' / 'train.log'
        path.write_text('x' * 400, encoding='utf-8')
        train_tee.install(self.root)
        print('after-rotation')
        sys.stdout.flush()
        rotated = path.with_name('train.log.1')
        self.assertTrue(rotated.exists())
        self.assertLessEqual(rotated.stat().st_size, 80)
        self.assertIn('after-rotation', path.read_text(encoding='utf-8'))

    def test_write_errors_do_not_break_the_console(self):
        path = train_tee.install(self.root)
        train_tee._handle.close()          # 模拟日志写失败（句柄被关）
        print('仍然要能打印')
        self.assertIn('仍然要能打印', sys.stdout.getvalue())
        self.assertTrue(path.exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
