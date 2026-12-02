"""Project bindings must preserve original people in preview, export and repair."""
import copy
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import cv2

from MergeStudio.core.identity_policy import profiles, identify
from MergeStudio.core.identity_continuity import short_gaps, tracked_gaps
from MergeStudio.core import project_document as projects
from MergeStudio.core.preview_identity import prepare
from MergeStudio.tests import test_sequence_processing as processing_fixtures


class PeoplePolicyTests(unittest.TestCase):
    def fixture(self):
        doc = processing_fixtures.ProcessingTests().fixture()
        doc.update(identityScope='selected', defaultModel='')
        doc['people'] = [
            dict(id='A', name='A', model='model-A', references=[dict(embedding=[1., 0.])]),
            dict(id='B', name='B', model='', references=[dict(embedding=[0., 1.])])]
        return doc

    def setUp(self):
        # 参考重提走真实素材+landmarker；这里构造的参考没有来源帧，用确定性恒等替换
        # （把文档里存的特征视为当前特征空间）。
        def fixture_space(document):
            return {str(person['id'])+':'+str(i): np.asarray(ref['embedding'], np.float32)
                    for person in document.get('people', [])
                    for i, ref in enumerate(person.get('references', [])) if ref.get('embedding')}
        patcher = patch('MergeStudio.core.reference_vectors.document_reference_vectors',
                        side_effect=fixture_space)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_original_person_competes_without_becoming_a_swap(self):
        people = profiles({'a': dict(person_id='A', embedding=[1, 0]),
                           'b': dict(person_id='B', embedding=[0, 1])}, {'a': 'model-A', 'b': ''})
        self.assertEqual(identify([1, 0], people)['model'], 'model-A')
        result = identify([0, 1], people)
        self.assertEqual((result['status'], result['model'], result['person_id']), ('original_person', '', 'B'))
        self.assertEqual(identify([1, 1], people)['status'], 'identity_ambiguous')

    def test_reference_embedding_does_not_reuse_another_assets_frame_face_cache(self):
        import base64
        from MergeStudio.api.routes_export import compute_embeddings, ComputeEmbeddingsRequest
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);image=np.zeros((16,16,3),np.uint8);cv2.imwrite(str(root/'face_0_0.jpg'),image)
            with patch('MergeStudio.api.routes_preview._get_cache_dir',return_value=root),patch('MergeStudio.api.routes_preview._current_video',str(root/'a.mp4')), \
                 patch('MergeStudio.core.face_embedder.compute_embedding',return_value=np.float32([0,1])) as embed:
                request=ComputeEmbeddingsRequest(video_path=str(root/'b.mp4'),face_database={'0_0':{}})
                result=compute_embeddings(request);self.assertEqual(result['failed'],1);embed.assert_not_called()
                _,jpg=cv2.imencode('.jpg',image);request.face_database={'0_0':{'thumb_url':'data:image/jpeg;base64,'+base64.b64encode(jpg).decode()}}
                result=compute_embeddings(request);self.assertEqual(result['embeddings']['0_0'],[0,1]);self.assertEqual(embed.call_count,1)
    def test_clip_target_preserves_non_targets_as_competitors_and_order(self):
        doc = self.fixture()
        doc['people'][1]['model'] = 'model-B'
        doc['clips'][1]['targetPersonIds'] = ['A']
        before = copy.deepcopy(doc)
        plan = projects.compile_plan(doc, False)
        self.assertEqual(doc, before)
        self.assertEqual([r['sourceIn'] for r in plan['rows']], [200, 0, 200])
        self.assertEqual([r['face_model_map']['B:0'] for r in plan['rows']], ['model-B', '', 'model-B'])
        self.assertIn('B:0', plan['rows'][1]['face_db'])
        self.assertEqual(plan['rows'][1]['identity_scope'], 'selected')

    def test_original_target_and_all_original_skip_swap_but_explicit_swap_fails(self):
        doc = self.fixture()
        doc['clips'][0]['targetPersonIds'] = ['B']
        self.assertEqual(projects.compile_plan(doc, False)['rows'][0]['mode'], 'original')
        doc['people'][0]['model'] = ''
        self.assertTrue(all(r['mode'] == 'original' for r in projects.compile_plan(doc, False)['rows']))
        doc['clips'][0]['mode'] = 'swap'
        with self.assertRaises(ValueError):
            projects.compile_plan(doc, False)

    def test_asset_declaration_uses_references_and_never_all_faces_default(self):
        doc = self.fixture()
        doc.update(identityScope='all', defaultModel='legacy-default')
        doc['assets'][0].update(singlePerson=True, singlePersonId='A')
        rows = projects.compile_plan(doc, False)['rows']
        self.assertTrue(all(r['identity_scope'] == 'selected' and r['default_model'] == '' for r in rows))
        doc['clips'][0]['targetPersonIds'] = ['B']
        self.assertEqual(projects.compile_plan(doc, False)['rows'][0]['mode'], 'original')

    def test_stale_target_remains_savable_but_cannot_export_to_other_people(self):
        doc = self.fixture()
        doc['clips'][0]['targetPersonIds'] = ['lost-person']
        self.assertEqual(projects.validate(doc)['clips'][0]['targetPersonIds'], ['lost-person'])
        with self.assertRaisesRegex(ValueError, '人物已不存在'):
            projects.compile_plan(doc, False)

    def test_preview_accepts_only_swap_target_and_keeps_original_face_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'source.mp4'
            source.write_bytes(b'fixture')
            req = SimpleNamespace(person_mode=None, identity_scope='selected', selected_faces=[], identity_threshold=.5,
                identity_references={'a': dict(person_id='A', embedding=[1, 0]), 'b': dict(person_id='B', embedding=[0, 1])},
                identity_models={'a': 'model-A', 'b': ''})
            faces = [dict(landmarks=np.zeros((68, 2))) for _ in range(2)]
            with patch('MergeStudio.core.export_pipeline._identity_crop', return_value=np.zeros((112, 112, 3))), \
                 patch('MergeStudio.core.face_embedder.compute_embedding', side_effect=[np.float32([1, 0]), np.float32([0, 1])]):
                result = prepare(source, 0, None, faces, req)
            self.assertEqual(req.selected_faces, [0])
            self.assertEqual(req.face_model_map, {0: 'model-A'})
            self.assertEqual(result[1]['identity']['status'], 'original_person')

    def test_original_person_cannot_be_bridged_as_target_dropout(self):
        rows = [dict(frame_idx=i, face_idx=0, model='model-A' if i != 1 else '', face_id='A' if i != 1 else 'B', landmarks='[]') for i in range(3)]
        self.assertEqual(list(short_gaps(rows)), [])
        with patch('MergeStudio.core.identity_continuity.motion_agrees', return_value=True), \
             patch('MergeStudio.core.identity_continuity.cv2.imread', return_value=np.zeros((32, 32, 3), np.uint8)):
            for row in rows:
                row['landmarks'] = str([[1, 1]] * 68)
            self.assertEqual(list(tracked_gaps(rows, {i: str(i) for i in range(3)}, 24)), [])

    def test_export_worker_records_original_identity_without_assigning_swap_model(self):
        from MergeStudio.core import export_pipeline as pipeline
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            self.assertTrue(cv2.imwrite(str(root/'00000001.png'),np.zeros((64,64,3),np.uint8)))
            database=root/'faces.db'
            conn=pipeline._init_db(database)
            rect=json.dumps([0,0,32,32])
            for face in range(2):
                conn.execute('INSERT INTO face_data(frame_idx,face_idx,face_rect,landmarks) VALUES(?,?,?,?)',
                             (1,face,rect,json.dumps([[1.,1.]]*68)))
            conn.commit();conn.close()
            with patch('MergeStudio.core.export_pipeline._identity_crop',return_value=np.zeros((112,112,3))), \
                 patch('MergeStudio.core.face_embedder.compute_embedding',side_effect=[np.float32([1,0]),np.float32([0,1])]):
                rows=pipeline._worker_stage3(([(1,0,rect),(1,1,rect)],str(root),str(database),
                    {'a':[1,0],'b':[0,1]},{'A':['a'],'B':['b']},{'a':'model-A','b':''},None,{'persons':{'a':'A','b':'B'}}))
            self.assertEqual(rows,[(1,0,'model-A','A'),(1,1,'','B')])
            with closing(sqlite3.connect(database)) as conn:
                evidence=json.loads(conn.execute('SELECT payload FROM identity_evidence WHERE face_idx=1').fetchone()[0])
            self.assertEqual(evidence['status'],'original_person')

    def test_local_exclusion_does_not_remove_another_clips_required_model(self):
        doc=self.fixture()
        doc['people'][1]['model']='model-B'
        doc['clips'][-1]['targetPersonIds']=['A']
        plan=projects.compile_plan(doc,False)
        self.assertEqual(plan['rows'][-1]['face_model_map']['B:0'],'')
        _,mapping=projects.preload_bindings(plan)
        self.assertEqual(mapping['B:0'],'model-B')

    def test_model_resolution_never_treats_original_binding_as_a_model_file(self):
        from MergeStudio.core.export_pipeline import _resolve_export_models
        with tempfile.TemporaryDirectory() as tmp:
            model=Path(tmp)/'model-A.dfm'
            with patch('MergeStudio.api.media_library.resolve_model',return_value=model) as resolve:
                paths,aliases=_resolve_export_models(['model-A',''],[str(model)])
            resolve.assert_called_once_with('model-A')
            self.assertEqual(paths,[str(model)])
            self.assertNotIn('',aliases)

    def test_an_unresolved_legacy_binding_is_not_an_explicit_original_decision(self):
        doc=self.fixture();doc['people'][1]['bindingUnresolved']=True
        with self.assertRaisesRegex(ValueError,'未确定的人物处理'):
            projects.compile_plan(doc,False)
        for clip in doc['clips']:
            clip['mode']='original'
        self.assertTrue(all(row['mode']=='original' for row in projects.compile_plan(doc,False)['rows']))


if __name__ == '__main__':
    unittest.main()
