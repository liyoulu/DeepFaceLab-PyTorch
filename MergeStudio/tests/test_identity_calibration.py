"""当前特征空间的三个保险丝：阈值自动校准、参考重提缓存、特征版本纳入签名。

实验依据（任务给定）：
- work/ceiling-lab/levers/阈值按已认回脸校准（校准规则：已直认出脸对用户原始参考
  相似度的 0.5% 分位，夹 [0.30,0.50]；防漂移下限 0.25 不变）；
- work/ceiling-lab/levers/五点对齐+r50重提特征/reembed.py（五点对齐 + w600k_r50）。
"""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from MergeStudio.core import merge_diagnostics as diag
from MergeStudio.core import reference_vectors
from MergeStudio.core.face_embedder import FEATURE_CROP_VERSION, feature_version
from MergeStudio.core.identity_policy import calibrate_threshold, identify_with_floor
from MergeStudio.core import identity_signatures as signatures


def unit(vector):
    vector = np.asarray(vector, np.float32)
    return vector / np.linalg.norm(vector)


class CalibrateThresholdTests(unittest.TestCase):
    def test_anchor_scores_above_the_band_clamp_to_the_upper_bound(self):
        # 锚点都是高置信直认出：分位远超 0.50 → 夹到上限，绝不收紧到把锚点自己排除
        self.assertEqual(calibrate_threshold([.9, .95, .99, 1.0, .97, .93]), .50)

    def test_anchor_scores_below_the_band_clamp_to_the_lower_bound(self):
        self.assertEqual(calibrate_threshold([.20, .25, .30, .28, .22]), .30)

    def test_mid_distribution_uses_the_low_quantile_without_touching_it(self):
        sims = np.random.default_rng(7).uniform(.35, .55, 4000)
        value = calibrate_threshold(sims)
        self.assertGreaterEqual(value, .30)
        self.assertLess(value, .40)
        self.assertAlmostEqual(value, float(np.quantile(sims, .005)), places=6)

    def test_without_usable_anchors_calibration_stays_off(self):
        self.assertIsNone(calibrate_threshold([]))
        self.assertIsNone(calibrate_threshold([float('nan')]))
        self.assertIsNone(calibrate_threshold([None, float('inf')]))

    def test_second_pass_judgment_keeps_the_drift_floor(self):
        # 参考扩充后的参考集能认出的脸，对用户原始参考不够像（<0.25）必须拦回
        people = {'A': {'model': 'm', 'references': [unit([1., 0., 0.]), unit([0., 1., 0.])]}}
        original = {'A': [unit([1., 0., 0.])]}
        hit = identify_with_floor(unit([0., 1., 0.]), people, .50, original)
        self.assertEqual(hit['status'], 'identity_unmatched')
        self.assertTrue(hit['floor_blocked'])
        # 同一张脸换成的锚点分数：分数保留供排查
        self.assertEqual(hit['score'], 1.0)
        kept = identify_with_floor(unit([.9, .1, 0.]), people, .50, original)
        self.assertEqual(kept['status'], 'matched')
        self.assertNotIn('floor_blocked', kept)

    def test_second_pass_without_floor_refs_behaves_like_plain_identify(self):
        people = {'A': {'model': 'm', 'references': [unit([1., 0., 0.])]}}
        self.assertEqual(identify_with_floor(unit([1., 0., 0.]), people, .50, {})['status'], 'matched')


class ReferenceCacheTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.video = self.root / 'source.mp4'
        self.video.write_bytes(b'fixture-video')
        self.asset = dict(id='a', path=str(self.video), totalFrames=10, fps='10')
        self.doc = dict(assets=[self.asset], people=[
            dict(id='P', name='P', model='m', references=[
                dict(embedding=[1., 0., 0.], frame=3, rect=[1, 2, 3, 4], assetId='a')])])
        self.vector = unit(np.arange(1, 513, dtype=np.float32))
        patcher = patch.object(reference_vectors, 'reembed_reference', return_value=self.vector)
        patcher.start()
        self.addCleanup(patcher.stop)
        root_patcher = patch.object(diag, 'ROOT', self.root / 'diagnostics')
        root_patcher.start()
        self.addCleanup(root_patcher.stop)

    def keys(self, document):
        return set(reference_vectors.document_reference_vectors(document))

    def test_reembed_is_cached_per_reference_within_one_feature_version(self):
        first = reference_vectors.document_reference_vectors(self.doc)
        self.assertEqual(set(first), {'P:0'})
        self.assertTrue(np.allclose(first['P:0'], self.vector))
        reference_vectors.reembed_reference.assert_called_once()
        with patch.object(reference_vectors, 'reembed_reference') as again:
            second = reference_vectors.document_reference_vectors(self.doc)
            again.assert_not_called()      # 第二次（compile_plan 频繁调用）直接命中缓存
        self.assertTrue(np.allclose(second['P:0'], self.vector))
        files = list((self.root / 'diagnostics' / 'reference-vectors').glob('*.json'))
        self.assertEqual(len(files), 1)
        stored = json.loads(files[0].read_text('utf-8'))['references']['P:0']
        self.assertTrue(np.allclose(np.asarray(stored, np.float32), self.vector))

    def test_a_new_feature_space_invalidates_the_cache(self):
        reference_vectors.document_reference_vectors(self.doc)
        reference_vectors.reembed_reference.assert_called_once()
        with patch('MergeStudio.core.face_embedder.feature_version',
                   return_value={'model': ['other.onnx', 1, 1], 'crop': 'next-crop-1'}):
            reference_vectors.document_reference_vectors(self.doc)
        self.assertEqual(reference_vectors.reembed_reference.call_count, 2)

    def test_failure_reports_a_clear_error_and_is_never_cached(self):
        reference_vectors.reembed_reference.side_effect = \
            ValueError('在参考帧上找不到参考脸（请核对 frame/rect）')
        with self.assertRaisesRegex(ValueError, '找不到参考脸'):
            reference_vectors.document_reference_vectors(self.doc)
        reference_vectors.reembed_reference.side_effect = None
        reference_vectors.document_reference_vectors(self.doc)   # 失败不落缓存：重试走重提
        self.assertEqual(reference_vectors.reembed_reference.call_count, 2)

    def test_a_reference_without_source_frame_fails_loudly_instead_of_mixing_spaces(self):
        self.doc['people'][0]['references'][0].pop('frame')
        with self.assertRaisesRegex(ValueError, '重新选择参考'):
            self.keys(self.doc)
        reference_vectors.reembed_reference.assert_not_called()

    def test_a_document_without_references_never_touches_media_or_models(self):
        self.doc['people'] = []
        self.assertEqual(self.keys(self.doc), set())
        reference_vectors.reembed_reference.assert_not_called()


class SecondPassTests(unittest.TestCase):
    """calibrated_second_pass 的接线：锚点→校准→仍未匹配脸的二次判定+防漂移下限。

    单参考项目的锚点分数全部≥文档阈值，校准值夹到 0.50（二次判定退化为 no-op）——
    e2e 冒烟里看到的就是这一档。要看到校准真的落进 (0.30,0.50)，锚点里必须有
    「靠第二张角度参考直认出、但对原始参考不够像」的脸，这里照此构造。
    """
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / 'analysis.sqlite'
        self.conn = sqlite3.connect(self.db)
        self.addCleanup(self.conn.close)
        self.conn.execute('CREATE TABLE identity_vectors(frame_idx,face_idx,embedding,quality)')
        self.conn.execute('CREATE TABLE identity_evidence(frame_idx,face_idx,payload,'
                          'PRIMARY KEY(frame_idx,face_idx))')
        self.conn.execute('CREATE TABLE face_data(frame_idx,face_idx,model,face_id)')
        r0, r1 = np.float32([1., 0., 0.]), np.float32([0., 1., 0.])
        # enrich 扩充出来的自动参考：与两张原始参考都不像（防漂移下限要拦的就是这种）
        auto = unit([.2, .2, .96])
        self.original_refs = {'A': [r0, r1]}
        self.people = {'A': {'model': 'm', 'references': [r0, r1, auto]}}
        rows = [
            # 锚点：对原始参考 r0 几乎满分（清晰度都 ≥60）
            (10, unit([.999, .04, 0.]), 120., dict(status='matched', assignment_source='reference', person_id='A')),
            (11, unit([.995, .09, 0.]), 90., dict(status='matched', assignment_source='reference', person_id='A')),
            # 锚点：靠原始角度参考 r1 直认出（对 r1≈1.0，对 r0 只有 ~0.05）
            (12, unit([.05, .998, 0.]), 100., dict(status='matched', assignment_source='reference', person_id='A')),
            # 锚点：对两张原始参考都只有 0.30——只有当局部阈值区间足够宽松时才可能出现，
            # 它就是把校准值压进 (0.30,0.50) 区间内部的那张脸
            (13, unit([.3, .3, .905]), 80., dict(status='matched', assignment_source='reference', person_id='A')),
            # 仍未匹配：分数靠自动参考（对 r1≈0.99），校准后应被二次判定抬起
            (14, unit([.04, .999, 0.]), 70., dict(status='identity_unmatched', assignment_source='reference')),
            # 仍未匹配：分数只靠自动参考，对两张原始参考都 <0.25，必须拦回
            (15, unit([.18, .18, .967]), 70., dict(status='identity_unmatched', assignment_source='reference')),
            # 派生来源不参与二次判定
            (16, unit([.42, .90, 0.]), 70., dict(status='identity_unmatched', assignment_source='track')),
        ]
        for frame, vector, quality, evidence in rows:
            self.conn.execute('INSERT INTO identity_vectors VALUES(?,?,?,?)',
                              (frame, 0, json.dumps([float(v) for v in vector]), quality))
            self.conn.execute('INSERT INTO identity_evidence VALUES(?,?,?)', (frame, 0, json.dumps(evidence)))
            self.conn.execute('INSERT INTO face_data VALUES(?,?,?,?)', (frame, 0, '', ''))
        self.conn.commit()

    def test_calibration_lifts_below_threshold_faces_and_enforces_the_floor(self):
        from MergeStudio.core.identity_plan import calibrated_second_pass
        summary = calibrated_second_pass(self.conn, self.original_refs, self.people)
        self.assertIsNotNone(summary)
        self.assertEqual(summary['calibrated_population'], 4)
        # 锚点对原始参考集的最大分数 ≈ [.999,.995,.998,.30]，0.5% 分位≈.31 → 落在区间内部
        self.assertGreater(summary['calibrated_threshold'], .30)
        self.assertLess(summary['calibrated_threshold'], .40)
        evidence = {f: json.loads(p) for f, p in
                    self.conn.execute('SELECT frame_idx,payload FROM identity_evidence')}
        lifted = evidence[14]
        self.assertEqual((lifted['status'], lifted['person_id'], lifted['model']), ('matched', 'A', 'm'))
        self.assertTrue(lifted['calibrated'])
        self.assertEqual(lifted['threshold'], summary['calibrated_threshold'])
        blocked = evidence[15]
        self.assertEqual(blocked['status'], 'identity_unmatched')
        self.assertTrue(blocked['floor_blocked'])
        untouched = evidence[16]
        self.assertEqual(untouched['status'], 'identity_unmatched')   # track 来源不动
        model = self.conn.execute('SELECT model,face_id FROM face_data WHERE frame_idx=14').fetchone()
        self.assertEqual(model, ('m', 'A'))

    def test_without_reference_anchors_calibration_stays_off(self):
        from MergeStudio.core.identity_plan import calibrated_second_pass
        for (frame,) in self.conn.execute("SELECT frame_idx FROM identity_evidence"):
            payload = json.loads(self.conn.execute('SELECT payload FROM identity_evidence WHERE frame_idx=?',
                                                   (frame,)).fetchone()[0])
            payload.update(status='identity_unmatched', person_id='')
            self.conn.execute('UPDATE identity_evidence SET payload=? WHERE frame_idx=?',
                              (json.dumps(payload), frame))
        self.conn.commit()
        self.assertIsNone(calibrated_second_pass(self.conn, self.original_refs, self.people))


class FeatureSpaceSignatureTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.video = self.root / 'source.mp4'
        self.video.write_bytes(b'fixture-video')
        self.asset = dict(id='a', path=str(self.video), totalFrames=10, fps='10',
                          angleSegments=[], identityThresholdRanges=[])
        self.doc = dict(assets=[self.asset], clips=[], identityScope='selected',
                        identityThreshold=.5, detector='YOLOv8', landmarker='insightface-2d106det',
                        config=dict(face_margin=.4, face_type='whole_face', detect_mode='always'),
                        people=[dict(id='A', name='A', model='m-A', references=[dict(embedding=[1., 0., 0.])])])
        self.weight = self.root / 'arcface.onnx'
        self.weight.write_bytes(b'weights')
        (self.root / 'detector.py').write_bytes(b'# fixture')   # file_version 会 stat 实现文件

    def versions(self):
        """照 ModelVersionTests：桩掉检测器/标记器实现，只留 ArcFace 文件真实参与。"""
        import inspect
        with patch('inspect.getfile', return_value=str(self.root / 'detector.py')), \
             patch('MergeStudio.core.detector.factory.DetectorFactory._load', return_value=object), \
             patch('MergeStudio.core.detector.factory.LandmarkFactory._load', return_value=object), \
             patch('MergeStudio.core.face_embedder._find_model', return_value=self.weight):
            return signatures.detector_versions(self.doc)

    def test_arcface_entry_locks_model_file_and_crop_method(self):
        versions = self.versions()
        self.assertEqual(set(versions['arcface']), {'model', 'crop'})
        self.assertEqual(versions['arcface']['crop'], FEATURE_CROP_VERSION)
        self.assertEqual(versions['arcface']['model'], signatures.file_version(self.weight))

    def test_changing_the_crop_method_moves_the_analysis_signature(self):
        with patch('MergeStudio.core.face_embedder.FEATURE_CROP_VERSION', 'arcface-5pt-112-1'):
            first = signatures.analysis(self.doc, self.asset, versions=self.versions())
        with patch('MergeStudio.core.face_embedder.FEATURE_CROP_VERSION', 'whole-face-128-0'):
            second = signatures.analysis(self.doc, self.asset, versions=self.versions())
        self.assertNotEqual(second, first)

    def test_replacing_model_weights_moves_analysis_but_not_policy(self):
        first = signatures.analysis(self.doc, self.asset, versions=self.versions())
        first_policy = signatures.policy(self.doc, self.asset)
        self.weight.write_bytes(b'new weights')
        second = signatures.analysis(self.doc, self.asset, versions=self.versions())
        self.assertNotEqual(second, first)
        self.assertEqual(signatures.policy(self.doc, self.asset), first_policy)

    def test_feature_version_tracks_the_model_file_itself(self):
        with patch('MergeStudio.core.face_embedder._find_model', return_value=str(self.weight)):
            before = feature_version()
        self.assertEqual(before['crop'], FEATURE_CROP_VERSION)
        self.assertEqual(before['model'], signatures.file_version(self.weight))
        self.weight.write_bytes(b'changed')
        with patch('MergeStudio.core.face_embedder._find_model', return_value=str(self.weight)):
            self.assertNotEqual(feature_version()['model'], before['model'])


if __name__ == '__main__':
    unittest.main()
