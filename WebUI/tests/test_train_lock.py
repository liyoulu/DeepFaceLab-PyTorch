"""训练互斥锁：不能用 os.kill(pid, 0) 探活（Windows 上会 TerminateProcess）。

跑法：python MergeStudio/tests/../../WebUI/tests/test_train_lock.py
"""
import ast
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TRAINER = ROOT / 'mainscripts' / 'Trainer.py'


def helper():
    src = TRAINER.read_text(encoding='utf-8')
    tree = ast.parse(src)
    node = next(n for n in tree.body
                if isinstance(n, ast.FunctionDef) and n.name == '_pid_alive')
    ns = {'os': os}
    exec(ast.get_source_segment(src, node), ns)
    return ns['_pid_alive']


class TrainLockTests(unittest.TestCase):
    def test_helper_is_module_level_and_unique(self):
        tree = ast.parse(TRAINER.read_text(encoding='utf-8'))
        module_level = [n.name for n in tree.body if isinstance(n, ast.FunctionDef)]
        self.assertIn('_pid_alive', module_level)
        self.assertEqual(module_level.count('_pid_alive'), 1)

    def test_lock_does_not_signal_the_process(self):
        src = TRAINER.read_text(encoding='utf-8')
        lock_start = src.index('# \u2500\u2500 \u8fdb\u7a0b\u4e92\u65a5\u9501')
        lock_end = src.index('# \u2500\u2500 \u9501\u7ed3\u675f', lock_start)
        block = src[lock_start:lock_end]
        self.assertNotIn('os.kill(_pid', block, '锁检查里禁止出现 os.kill（会杀进程）')
        self.assertIn('_pid_alive(_pid)', block)

    def test_liveness_results(self):
        alive = helper()
        self.assertTrue(alive(os.getpid()))
        self.assertFalse(alive(999999))
        self.assertFalse(alive(0))
        self.assertFalse(alive(-1))

    def test_stale_lock_is_reported(self):
        src = TRAINER.read_text(encoding='utf-8')
        self.assertIn('io.log_info', src)
        self.assertIn('PID=', src)


if __name__ == '__main__':
    unittest.main(verbosity=2)
