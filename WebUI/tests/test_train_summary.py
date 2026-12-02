"""保存摘要旁路：core/train_summary.py 写、看板 training_output.py 读。

覆盖两件事：
1. 训练保存时追加的一行 JSON 能被读回（坏行跳过、超量瘦身、原子替换）；
2. 看板在没有日志文件（stdout 没落盘）时，用这份摘要算出「保存均值」和「漂移 Δ/H」。

跑法：python WebUI/tests/test_train_summary.py
"""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import train_summary
from WebUI import training_output


class TrainSummaryFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='train_summary_')
        self.model_dir = Path(self.tmp.name) / 'model_身份C'
        self.model_dir.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_append_then_read_round_trips(self):
        train_summary.append(self.model_dir, {'iter': 100, 'time': '19:00:00', 'ts': 1792580000.0,
                                              'lr': 1e-05, 'src': 0.1, 'dst': 0.2})
        train_summary.append(self.model_dir, {'iter': 200, 'time': '19:30:00', 'ts': 1792581800.0,
                                              'src': 0.09, 'dst': 0.19})
        records = train_summary.read(self.model_dir)
        self.assertEqual([r['iter'] for r in records], [100, 200])
        self.assertEqual(records[0]['lr'], 1e-05)
        self.assertEqual(records[1]['src'], 0.09)

    def test_bad_lines_are_skipped(self):
        path = train_summary.path_for(self.model_dir)
        path.write_text('{"iter": 1, "time": "19:00:00", "src": 0.1, "dst": 0.2}\n'
                        'not json\n'
                        '{"iter": "x"}\n'
                        '{"iter": 2, "time": "19:01:00", "src": 0.11, "dst": 0.21}\n', encoding='utf-8')
        self.assertEqual([r['iter'] for r in train_summary.read(self.model_dir)], [1, 2])

    def test_file_is_capped_and_keeps_the_tail(self):
        for index in range(train_summary.KEEP_RECORDS + 60):
            train_summary.append(self.model_dir, {'iter': index, 'time': '19:00:00',
                                                  'ts': 1792580000.0 + index, 'src': 0.1, 'dst': 0.2,
                                                  'pad': 'x' * 400})
        size = train_summary.path_for(self.model_dir).stat().st_size
        self.assertLessEqual(size, train_summary.MAX_BYTES)
        records = train_summary.read(self.model_dir)
        self.assertEqual(records[-1]['iter'], train_summary.KEEP_RECORDS + 59)

    def test_missing_directory_is_not_fatal(self):
        ghost = Path(self.tmp.name) / 'nope'
        train_summary.append(ghost, {'iter': 1, 'time': '19:00:00', 'src': 0.1, 'dst': 0.2})
        self.assertEqual([r['iter'] for r in train_summary.read(ghost)], [1])


class FallbackReadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='train_summary_read_')
        self.model_dir = Path(self.tmp.name) / 'model_身份C'
        self.model_dir.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, records):
        for record in records:
            train_summary.append(self.model_dir, record)

    def test_summary_and_rate_from_records(self):
        now = time.time()
        # 3 条、跨度 40 分钟、src/dst 都在下降
        self._write([{'iter': 100, 'time': '19:00:00', 'ts': now - 2400, 'src': 0.30, 'dst': 0.60},
                     {'iter': 200, 'time': '19:20:00', 'ts': now - 1200, 'src': 0.25, 'dst': 0.55},
                     {'iter': 300, 'time': '19:40:00', 'ts': now, 'src': 0.20, 'dst': 0.50}])
        records = train_summary.read(self.model_dir)
        summary = training_output.summary_from_records(records)
        self.assertEqual(summary['status'], 'ready')
        self.assertEqual(summary['iter'], 300)
        self.assertEqual(summary['count'], 100)
        rate = training_output.rate_from_records(records, now)
        self.assertEqual(rate['status'], 'ready')
        self.assertEqual(rate['count'], 3)
        self.assertLess(rate['src_per_hour'], 0)
        self.assertLess(rate['dst_per_hour'], 0)

    def test_two_saves_are_still_pending_for_rate(self):
        now = time.time()
        self._write([{'iter': 1, 'time': '19:00:00', 'ts': now - 900, 'src': 0.3, 'dst': 0.6},
                     {'iter': 2, 'time': '19:15:00', 'ts': now, 'src': 0.2, 'dst': 0.5}])
        records = train_summary.read(self.model_dir)
        self.assertEqual(training_output.rate_from_records(records, now)['status'], 'pending')
        self.assertEqual(training_output.summary_from_records(records)['status'], 'ready')

    def test_short_span_is_pending(self):
        now = time.time()
        self._write([{'iter': 1, 'time': '19:00:00', 'ts': now - 900, 'src': 0.3, 'dst': 0.6},
                     {'iter': 2, 'time': '19:10:00', 'ts': now - 300, 'src': 0.25, 'dst': 0.55},
                     {'iter': 3, 'time': '19:15:00', 'ts': now, 'src': 0.2, 'dst': 0.5}])
        records = train_summary.read(self.model_dir)
        self.assertEqual(training_output.rate_from_records(records, now)['status'], 'pending')

    def test_model_dir_comes_from_the_cmdline(self):
        args = ['python.exe', 'main.py', 'train', '--model-dir', 'workspace\\model_身份C',
                '--training-data-src-dir', 'D:\\x']
        self.assertEqual(training_output.model_dir_from_args(args),
                         training_output.ROOT / 'workspace\\model_身份C')
        self.assertIsNone(training_output.model_dir_from_args(['main.py', 'train']))


if __name__ == '__main__':
    unittest.main(verbosity=2)
