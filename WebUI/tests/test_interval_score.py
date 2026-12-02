"""诊断区间带上段级最低分（推荐阈值需要"差多少分"）。

背景核实结论（2026-10-25）：
- identity_policy.identify() 返回里本来就有 score（含 unmatched）；
- analysis_jobs 把 faces=results 一起存进记录，所以分数已经在库里；
- 只是 intervals() 聚合时没把它带出来。

跑法：python WebUI/tests/test_interval_score.py
"""
import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SOURCE = ROOT / 'MergeStudio' / 'core' / 'merge_diagnostics.py'


def load_frame_score():
    tree = ast.parse(SOURCE.read_text(encoding='utf-8'))
    node = next(n for n in tree.body
                if isinstance(n, ast.FunctionDef) and n.name == 'frame_score')
    ns = {}
    exec(ast.get_source_segment(SOURCE.read_text(encoding='utf-8'), node), ns)
    return ns['frame_score']


class FrameScoreTests(unittest.TestCase):
    def setUp(self):
        self.pick = load_frame_score()

    def test_takes_the_worst_face_in_the_frame(self):
        record = {'faces': [{'score': .62}, {'score': .41}]}
        self.assertAlmostEqual(self.pick(record), .41, msg='一帧多脸取最低')

    def test_missing_score_returns_none(self):
        self.assertIsNone(self.pick({'faces': [{'status': 'identity_unmatched'}]}))
        self.assertIsNone(self.pick({'faces': []}))
        self.assertIsNone(self.pick({}))

    def test_ignores_garbage_values(self):
        record = {'faces': [{'score': None}, {'score': 'x'}, {'score': float('nan')}, {'score': .5}]}
        self.assertAlmostEqual(self.pick(record), .5, msg='坏值跳过，别让 NaN 传播')

    def test_falls_back_to_record_level_score(self):
        self.assertAlmostEqual(self.pick({'score': .33}), .33)


class WiringTests(unittest.TestCase):
    def setUp(self):
        self.src = SOURCE.read_text(encoding='utf-8')

    def test_intervals_keeps_minimum_per_run(self):
        self.assertIn("out[-1]['score'] = min(values)", self.src,
                      '合并时取最低分，而不是最后一帧的分数')
        self.assertIn("'score': score", self.src, '新段要带上分数')

    def test_identify_already_returns_score(self):
        policy = (ROOT / 'MergeStudio' / 'core' / 'identity_policy.py').read_text(encoding='utf-8')
        self.assertIn("'score': score", policy,
                      'identify 本来就返回 score —— 这是不必改诊断记录格式的依据')

    def test_analysis_job_stores_faces_with_scores(self):
        jobs = (ROOT / 'MergeStudio' / 'core' / 'analysis_jobs.py').read_text(encoding='utf-8')
        self.assertIn('faces=results', jobs, '逐帧记录里带着每张脸的信息（含 score）')
        self.assertIn('info.update(identify(', jobs, 'identify 的结果写进 info')


if __name__ == '__main__':
    unittest.main(verbosity=2)
