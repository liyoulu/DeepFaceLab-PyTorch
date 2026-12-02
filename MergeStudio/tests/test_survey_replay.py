"""导入即体检（survey）与绑定后的秒级重放（L1/L2）：真实媒体与 SQLite，控制人脸推理。"""
import subprocess
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack, nullcontext
from pathlib import Path
from unittest.mock import patch

import numpy as np

from MergeStudio.core import identity_plan as plans, analysis_jobs as jobs, merge_diagnostics as diag
from MergeStudio.core import project_document as projects, export_pipeline as pipeline
from MergeStudio.core.sequence_preview import reset_caches


class SurveyReplayTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.stack=ExitStack();self.stack.enter_context(patch.object(diag,'ROOT',self.root/'diagnostics'))
        self.stack.enter_context(patch('MergeStudio.core.identity_signatures.detector_versions',return_value={'fixture':1}))
        # 参考重提走真实素材+landmarker，fixtures 里用确定性恒等替换（存的特征=当前空间）。
        def fixture_space(document):
            return {str(person['id'])+':'+str(i): np.asarray(ref['embedding'],np.float32)
                    for person in document.get('people',[]) for i,ref in enumerate(person.get('references',[]))
                    if ref.get('embedding')}
        self.stack.enter_context(patch('MergeStudio.core.reference_vectors.document_reference_vectors',side_effect=fixture_space))
        self.video=self.root/'source.mp4'
        result=subprocess.run([pipeline._FFMPEG,'-v','error','-y','-f','lavfi','-i','color=c=gray:size=64x64:rate=10:duration=0.4','-c:v','libx264','-pix_fmt','yuv420p',str(self.video)],capture_output=True)
        self.assertEqual(result.returncode,0,result.stderr)
        a=projects.probe_asset(self.video)
        self.doc=projects.new_document('Survey fixture');self.doc.update(settings=dict(fps='10',width=64,height=64),identityScope='selected',identityThreshold=.5)
        self.doc['assets']=[a];self.doc['clips']=[dict(id='c',assetId=a['id'],sourceIn=0,sourceOut=4,durationFrames=4,mode='inherit',volume=1,config={})]
        self.doc['people']=[]
        self.points=np.random.default_rng(3).uniform([12,12],[50,50],(68,2)).astype(np.float32)
        self.points[36:42]=[22,25];self.points[42:48]=[42,25]
        self.crop=np.random.default_rng(2).integers(0,256,(112,112,3),dtype=np.uint8)

    def tearDown(self):
        reset_caches();self.stack.close();self.tmp.cleanup()

    def _detect_stub(self,vectors):
        index=0
        def detect(*args,**kwargs):
            nonlocal index
            face=dict(face_rect=[8,8,58,58],landmarks=self.points.copy(),transform_mat=np.float32([[1,0,0],[0,1,0]]),out_size=256,alignment_quality={'ok':True})
            index+=1
            return [face],dict(status='matched',raw_detections=1,valid_alignments=1,error='')
        return detect,index

    def _scan(self,settings,vectors,motion=True):
        meta=diag.create_job(self.video,settings)
        detect,_=self._detect_stub(vectors)
        with patch('MergeStudio.core.detector.factory.DetectorFactory.create',return_value=object()), \
             patch('MergeStudio.core.detector.factory.LandmarkFactory.create',return_value=object()), \
             patch.object(diag,'detect_evidence',side_effect=detect), \
             patch('MergeStudio.core.export_pipeline._identity_crop',return_value=self.crop), \
             patch('MergeStudio.core.face_embedder.compute_embedding',side_effect=[v.copy() for v in vectors]), \
             (patch('MergeStudio.core.identity_continuity.motion_agrees',return_value=motion) if motion is not None else nullcontext()):
            jobs._run(meta['id'],threading.Event())
        meta=diag.read_job(meta['id']);self.assertEqual(meta['status'],'complete',meta.get('error'))
        return meta

    def _wait(self,job_id,timeout=30):
        deadline=time.time()+timeout
        while time.time()<deadline:
            meta=diag.read_job(job_id)
            if meta['status']!='running': return meta
            time.sleep(.1)
        return diag.read_job(job_id)

    def test_survey_runs_without_people_or_model_and_binding_replays_without_rescan(self):
        """无人物/模型也能体检；绑定模型后用已存特征重放，不重新扫描。"""
        settings=plans.settings_for(self.doc,self.doc['assets'][0],survey=True)
        self.assertTrue(settings.get('survey'))
        meta=self._scan(settings,[np.float32([1,0,0])]*4)
        self.assertFalse((diag.job_path(meta['id'])/'frames').exists())  # 体检不落诊断帧
        # 直接 create_job 的扫描没有写索引；补上（plans.start 会按它找到这次体检）。
        diag.dump(diag.ROOT/'identity-index'/(settings['analysis_signature']+'.json'),dict(jobId=meta['id']))
        result=plans.result(meta['id'])
        self.assertTrue(result['survey'])
        self.assertEqual(len(result['autoCandidates']),1)
        top=result['autoCandidates'][0]
        self.assertEqual(top['count'],4)
        self.assertTrue(top['faces'] and top['faces'][0]['embedding'])
        # 绑定人物+模型后走正式 start：索引命中、判定层不同 → 重放，jobs.start 不被调用。
        self.doc['people']=[dict(id='A',name='A',model='model-A',references=[dict(embedding=[1.,0.,0.])])]
        with patch.object(jobs,'start',side_effect=AssertionError('绑定后不应重新扫描')):
            job=plans.start(self.doc,self.video)
        meta=self._wait(job['id'])
        self.assertEqual(meta['status'],'complete',meta.get('error'))
        self.assertIsNone(meta['settings'].get('survey'))
        # 全量分析同样不批量留帧：恢复期按需抽的帧在收尾时已删光。
        frames_dir=diag.job_path(meta['id'])/'frames'
        self.assertFalse(frames_dir.is_dir() and list(frames_dir.glob('*.jpg')))
        self.doc['assets'][0]['identityPlan']=plans.result(meta['id'])['plan'];self.doc['automaticIdentity']=True
        row=projects.compile_plan(self.doc)['rows'][0]
        face=plans.faces_at(row['identity_plan'],0,row['face_model_map'],row['identity_decisions'],row['identity_policy'])[0]
        self.assertEqual(face['identity']['status'],'matched')
        self.assertEqual(face['identity']['person_id'],'A')

    def test_policy_change_after_formal_analysis_replays_instead_of_rescanning(self):
        """正式分析后换参考：重放重判，不重扫；结论随新策略翻转。"""
        self.doc['people']=[dict(id='A',name='A',model='model-A',references=[dict(embedding=[1.,0.,0.])])]
        with patch('MergeStudio.core.detector.factory.DetectorFactory.create',return_value=object()), \
             patch('MergeStudio.core.detector.factory.LandmarkFactory.create',return_value=object()), \
             patch.object(diag,'detect_evidence',side_effect=self._detect_stub(None)[0]), \
             patch('MergeStudio.core.export_pipeline._identity_crop',return_value=self.crop), \
             patch('MergeStudio.core.face_embedder.compute_embedding',side_effect=[np.float32([1,0,0]).copy() for _ in range(4)]), \
             patch('MergeStudio.core.identity_continuity.motion_agrees',return_value=True):
            job=plans.start(self.doc,self.video)
            meta=self._wait(job['id'])
        self.assertEqual(meta['status'],'complete',meta.get('error'))
        self.doc['assets'][0]['identityPlan']=plans.result(meta['id'])['plan'];self.doc['automaticIdentity']=True
        row=projects.compile_plan(self.doc)['rows'][0]
        face=plans.faces_at(row['identity_plan'],0,row['face_model_map'],row['identity_decisions'],row['identity_policy'])[0]
        self.assertEqual(face['identity']['status'],'matched')
        # 换掉 A 的参考 → 判定层变化 → 重放（不重扫），结论翻转为未匹配。
        self.doc['people'][0]['references'][0]['embedding']=[0.,1.,0.]
        with patch.object(jobs,'start',side_effect=AssertionError('换参考不应重新扫描')), \
             patch('MergeStudio.core.identity_continuity.motion_agrees',return_value=True):
            job=plans.start(self.doc,self.video)
            meta=self._wait(job['id'])
        self.assertEqual(meta['status'],'complete',meta.get('error'))
        row=projects.compile_plan(self.doc)['rows'][0]
        face=plans.faces_at(row['identity_plan'],0,row['face_model_map'],row['identity_decisions'],row['identity_policy'])[0]
        self.assertNotEqual(face['identity']['status'],'matched')


if __name__=='__main__':
    unittest.main()
