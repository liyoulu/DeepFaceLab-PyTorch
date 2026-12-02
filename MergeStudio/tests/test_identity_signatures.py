"""三层签名：换 DFM / 改参考 / 换检测器 只能移动对应的那一层。"""
import copy
import os
import tempfile
import unittest
from pathlib import Path

from MergeStudio.core import identity_signatures as signatures


class SignatureLayerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.video = Path(self.tmp.name) / 'source.mp4'
        self.video.write_bytes(b'fixture-video')
        self.asset = dict(id='a', path=str(self.video), totalFrames=90, fps='10',
                          angleSegments=[], identityThresholdRanges=[])
        self.doc = dict(assets=[self.asset], clips=[], identityScope='selected',
                        identityThreshold=.5, detector='YOLOv8',
                        landmarker='insightface-2d106det',
                        config=dict(face_margin=.4, face_type='whole_face', detect_mode='always'),
                        people=[dict(id='A', name='A', model='model-A',
                                     references=[dict(embedding=[1., 0., 0.])]),
                                dict(id='B', name='B', model='',
                                     references=[dict(embedding=[0., 0., 1.])])])
        self.versions = {'fixture': 1}
        self.dfms = {'model-A': ['A.dfm', 10, 1]}

    def tearDown(self):
        self.tmp.cleanup()

    def layers(self, document=None, asset=None, versions=None, dfms=None):
        document = document or self.doc
        asset = asset or self.asset
        return dict(
            analysis=signatures.analysis(document, asset, versions=versions or self.versions),
            policy=signatures.policy(document, asset),
            composition=signatures.composition(document, asset, dfm_versions=dfms or self.dfms),
        )

    def test_replacing_a_dfm_only_moves_composition(self):
        before = self.layers()
        after = self.layers(dfms={'model-A': ['A.dfm', 20, 2]})
        self.assertEqual(after['analysis'], before['analysis'])
        self.assertEqual(after['policy'], before['policy'])
        self.assertNotEqual(after['composition'], before['composition'])

    def test_switching_model_binding_only_moves_policy_and_composition(self):
        before = self.layers()
        doc = copy.deepcopy(self.doc)
        doc['people'][0]['model'] = 'model-B'
        after = self.layers(doc)
        # 分析层不看人物：换模型绝不触发重新检测。
        self.assertEqual(after['analysis'], before['analysis'])
        self.assertNotEqual(after['policy'], before['policy'])

    def test_changing_a_reference_never_moves_analysis(self):
        before = self.layers()
        doc = copy.deepcopy(self.doc)
        doc['people'][0]['references'][0]['embedding'] = [0., 1., 0.]
        after = self.layers(doc)
        self.assertEqual(after['analysis'], before['analysis'])
        self.assertNotEqual(after['policy'], before['policy'])

    def test_threshold_ignores_and_confirms_belong_to_policy_only(self):
        before = self.layers()
        for mutate in (
            lambda doc: doc.update(identityThreshold=.62),
            lambda doc: doc['assets'][0].update(identityIgnored=[dict(frame=3, rect=[1, 2, 3, 4])]),
            lambda doc: doc['assets'][0].update(identityConfirms=[dict(frame=5, rect=[1, 2, 3, 4], personId='A', model='model-A')]),
        ):
            doc = copy.deepcopy(self.doc)
            mutate(doc)
            after = self.layers(doc, doc['assets'][0])
            self.assertEqual(after['analysis'], before['analysis'])
            self.assertNotEqual(after['policy'], before['policy'])
            self.assertEqual(after['composition'], before['composition'])

    def test_swapping_detector_or_weights_moves_analysis(self):
        before = self.layers()
        doc = copy.deepcopy(self.doc)
        doc['detector'] = 'S3FD'
        self.assertNotEqual(self.layers(doc)['analysis'], before['analysis'])
        self.assertNotEqual(self.layers(versions={'fixture': 2})['analysis'], before['analysis'])

    def test_geometry_and_angles_stay_in_analysis(self):
        before = self.layers()
        doc = copy.deepcopy(self.doc)
        doc['config']['face_margin'] = .7
        self.assertNotEqual(self.layers(doc, doc['assets'][0])['analysis'], before['analysis'])
        doc = copy.deepcopy(self.doc)
        doc['assets'][0]['angleSegments'] = [dict(start=0, end=9, angles=[90])]
        self.assertNotEqual(self.layers(doc, doc['assets'][0])['analysis'], before['analysis'])

    def test_renaming_a_person_and_editing_clips_changes_nothing(self):
        before = self.layers()
        doc = copy.deepcopy(self.doc)
        doc['people'][0]['name'] = 'Renamed'
        doc['clips'] = [dict(id='c', assetId='a', sourceIn=0, sourceOut=9, durationFrames=9, mode='swap')]
        after = self.layers(doc)
        self.assertEqual(after, before)

    def test_touched_source_video_moves_analysis(self):
        before = self.layers()
        stat = self.video.stat()
        # 显式改 mtime：文件系统时间精度不该决定这条用例的成败。
        os.utime(self.video, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10 ** 9))
        self.assertNotEqual(self.layers()['analysis'], before['analysis'])

    def test_stale_layers_names_exactly_what_changed(self):
        token = {
            'analysisSignature': signatures.analysis(self.doc, self.asset, versions=self.versions),
            'policySignature': signatures.policy(self.doc, self.asset),
            'compositionSignature': signatures.composition(self.doc, self.asset, dfm_versions=self.dfms),
        }
        self.assertEqual(signatures.stale_layers(token, self.doc, self.asset,
                                                 versions=self.versions, dfms=self.dfms), [])
        doc = copy.deepcopy(self.doc)
        doc['people'][0]['references'][0]['embedding'] = [0., 1., 0.]
        self.assertEqual(signatures.stale_layers(token, doc, self.asset,
                                                 versions=self.versions, dfms=self.dfms), ['policy'])
        self.assertEqual(signatures.stale_layers(token, doc, self.asset,
                                                 versions=self.versions,
                                                 dfms={'model-A': ['A.dfm', 99, 9]}),
                         ['policy', 'composition'])

    def test_legacy_token_without_layers_is_treated_as_analysis(self):
        self.assertEqual(signatures.stale_layers({}, self.doc, self.asset,
                                                 versions=self.versions, dfms=self.dfms),
                         ['analysis', 'policy', 'composition'])


if __name__ == '__main__':
    unittest.main()
