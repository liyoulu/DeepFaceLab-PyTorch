"""Prepared source decisions, real media/SQLite/encoding, controlled face inference."""
import copy
import json
import math
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing, ExitStack, nullcontext
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from MergeStudio.core import identity_plan as plans, analysis_jobs as jobs, merge_diagnostics as diag
from MergeStudio.core import project_document as projects, export_pipeline as pipeline
from MergeStudio.core.identity_policy import profiles
from MergeStudio.core import identity_signatures as signatures
from MergeStudio.core.sequence_preview import render_frame
from MergeStudio.core.sequence_export import run_sequence_export
from MergeStudio.core.identity_continuity import recover_identity_gaps


class IdentityPlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.stack=ExitStack();self.stack.enter_context(patch.object(diag,'ROOT',self.root/'diagnostics'))
        self.stack.enter_context(patch('MergeStudio.core.identity_signatures.detector_versions',return_value={'fixture':1}))
        # 参考重提走真实素材+landmarker，fixtures 里用可确定性恒等替换（存的特征=当前空间）。
        def fixture_space(document):
            return {str(person['id'])+':'+str(i): np.asarray(ref['embedding'],np.float32)
                    for person in document.get('people',[]) for i,ref in enumerate(person.get('references',[]))
                    if ref.get('embedding')}
        self.stack.enter_context(patch('MergeStudio.core.reference_vectors.document_reference_vectors',side_effect=fixture_space))
        self.video=self.root/'source.mp4'
        result=__import__('subprocess').run([pipeline._FFMPEG,'-v','error','-y','-f','lavfi','-i','color=c=gray:size=64x64:rate=10:duration=0.3','-c:v','libx264','-pix_fmt','yuv420p',str(self.video)],capture_output=True)
        self.assertEqual(result.returncode,0,result.stderr)
        a=projects.probe_asset(self.video)
        self.doc=projects.new_document('Plan fixture');self.doc.update(settings=dict(fps='10',width=64,height=64),identityScope='selected',identityThreshold=.5)
        self.doc['assets']=[a];self.doc['clips']=[dict(id='c',assetId=a['id'],sourceIn=0,sourceOut=3,durationFrames=3,mode='inherit',volume=1,config={})]
        self.doc['people']=[dict(id='A',name='A',model='model-A',references=[dict(embedding=[1.,0.,0.])]),dict(id='B',name='B',model='',references=[dict(embedding=[0.,0.,1.])])]
        self.points=np.random.default_rng(3).uniform([12,12],[50,50],(68,2)).astype(np.float32)
        self.points[36:42]=[22,25];self.points[42:48]=[42,25]
        self.crop=np.random.default_rng(2).integers(0,256,(112,112,3),dtype=np.uint8)

    def tearDown(self):
        from MergeStudio.core.sequence_preview import reset_caches
        reset_caches()
        self.stack.close();self.tmp.cleanup()

    def run_plan(self,middle=None,protected=False,bad_alignment=False,motion=True,vectors=None):
        if protected:self.doc['assets'][0]['originalRanges']=[dict(start=1,end=1)]
        settings=plans.settings_for(self.doc,self.doc['assets'][0]);settings['identity_signature']=plans.digest(settings)
        meta=diag.create_job(self.video,settings)
        weak=np.float32([.46,math.sqrt(1-.46**2),0]) if middle is None else np.float32(middle)
        vectors=[np.float32([1,0,0]),weak,np.float32([1,0,0]),weak] if vectors is None else list(vectors)
        if protected or bad_alignment:vectors=[np.float32([1,0,0])]*2
        index=0
        def detect(*args,**kwargs):
            nonlocal index
            face=dict(face_rect=[8,8,58,58],landmarks=self.points.copy(),transform_mat=np.float32([[1,0,0],[0,1,0]]),out_size=256,alignment_quality={'ok':not(bad_alignment and index==1)})
            index+=1
            return [face],dict(status='matched',raw_detections=1,valid_alignments=1,error='')
        with patch('MergeStudio.core.detector.factory.DetectorFactory.create',return_value=object()),patch('MergeStudio.core.detector.factory.LandmarkFactory.create',return_value=object()), \
             patch.object(diag,'detect_evidence',side_effect=detect),patch('MergeStudio.core.export_pipeline._identity_crop',return_value=self.crop), \
             patch('MergeStudio.core.face_embedder.compute_embedding',side_effect=vectors), (patch('MergeStudio.core.identity_continuity.motion_agrees',return_value=motion) if motion is not None else nullcontext()):
            jobs._run(meta['id'],threading.Event())
        meta=diag.read_job(meta['id']);self.assertEqual(meta['status'],'complete',meta.get('error'))
        result=plans.result(meta['id']);self.doc['assets'][0]['identityPlan']=result['plan']
        self.doc['automaticIdentity']=True
        return result

    def test_light_request_keeps_completed_full_analysis_available(self):
        full = self.run_plan()['id']
        meta = diag.read_job(full)
        index = diag.ROOT/'identity-index'/(meta['settings']['analysis_signature']+'.json')
        diag.dump(index, {'jobId': full})
        with patch.object(jobs, 'start', side_effect=lambda video, settings: diag.create_job(video, settings)) as create:
            self.assertEqual(plans.start(self.doc, str(self.video))['id'], full)
            light = plans.start(self.doc, str(self.video), analysis_mode='light')
            self.assertNotEqual(light['id'], full)
            self.assertEqual(diag.read_job(light['id'])['settings']['analysis_mode'], 'light')
            self.assertEqual(plans.start(self.doc, str(self.video))['id'], full)
            self.assertEqual(create.call_count, 1)
        self.assertEqual(json.loads(index.read_text('utf8'))['jobId'], full)

    def replay_setup(self):
        previous = self.run_plan()['id']
        meta = diag.read_job(previous)
        index = diag.ROOT/'identity-index'/(meta['settings']['analysis_signature']+'.json')
        diag.dump(index, {'jobId': previous})
        self.doc['people'][0]['references'][0]['embedding'] = [-1., 0., 0.]
        return previous, index

    def wait_for_replay(self, job_id):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with jobs.LOCK:
                if job_id not in jobs.STOPS:
                    return diag.read_job(job_id)
            time.sleep(.02)
        self.fail('identity replay did not finish')

    def test_changed_reference_replays_tracks_and_keeps_manual_and_excluded_frames(self):
        from MergeStudio.core import identity_tracks, identity_neighbours

        previous, index = self.replay_setup()
        with closing(sqlite3.connect(diag.job_path(previous)/'analysis.sqlite')) as conn:
            for frame, evidence in [
                (0, dict(status='matched', assignment_source='manual', person_id='A', model='model-A')),
                (2, dict(status='manual_ignored', assignment_source='sequence_ignore')),
            ]:
                conn.execute('UPDATE identity_evidence SET payload=? WHERE frame_idx=?',
                             (json.dumps(evidence), frame))
            conn.commit()
        old_records = diag.records(previous)
        with ExitStack() as stack:
            reapply = stack.enter_context(patch.object(identity_tracks, 'reapply_saved_tracks',
                                                       wraps=identity_tracks.reapply_saved_tracks))
            track = stack.enter_context(patch.object(identity_tracks, 'apply_tracks', wraps=identity_tracks.apply_tracks))
            fallback = stack.enter_context(patch.object(identity_tracks, 'fill_deferred_embeddings',
                                                        wraps=identity_tracks.fill_deferred_embeddings))
            geometry = stack.enter_context(patch.object(identity_tracks, 'recover_geometry', wraps=identity_tracks.recover_geometry))
            neighbour = stack.enter_context(patch.object(identity_neighbours, 'recover_if_enabled',
                                                          wraps=identity_neighbours.recover_if_enabled))
            detect = stack.enter_context(patch.object(diag, 'detect_evidence', side_effect=AssertionError('full detection reran')))
            replay = plans.start(self.doc, self.video)
            meta = self.wait_for_replay(replay['id'])
        self.assertEqual(meta['status'], 'complete', meta.get('error'))
        self.assertNotEqual(replay['id'], previous)
        self.assertEqual(json.loads(index.read_text(encoding='utf-8'))['jobId'], replay['id'])
        reapply.assert_called_once()
        self.assertTrue(meta.get('recovery', {}).get('fast_vector_replay'))
        for stage in (track, fallback, geometry, neighbour, detect):
            stage.assert_not_called()
        faces = [record['faces'][0] for record in diag.records(replay['id'])]
        self.assertEqual(faces[0]['assignment_source'], 'manual')
        self.assertEqual(faces[0]['model'], 'model-A')
        self.assertEqual(faces[1]['status'], 'identity_unmatched')
        self.assertEqual(faces[2]['assignment_source'], 'sequence_ignore')
        self.assertNotIn('model', faces[2])
        self.assertEqual(diag.read_job(previous)['status'], 'complete')
        self.assertEqual(diag.records(previous), old_records)

    def test_fast_vector_replay_rescues_new_angle_and_keeps_tracks_without_video_io(self):
        from MergeStudio.core import identity_continuity, identity_signatures, identity_tracks

        # 帧 0/2 像参考 [1,0,0]，帧 1 是新角度 [0,1,0]；先不给新角度参考，让帧 1 处于未匹配，但带已有 track_id
        previous = self.run_plan(middle=[0, 1, 0], motion=False)['plan']['jobId']
        with closing(sqlite3.connect(diag.job_path(previous)/'analysis.sqlite')) as conn:
            for frame in (0, 1, 2):
                ev = json.loads(conn.execute('SELECT payload FROM identity_evidence WHERE frame_idx=?', (frame,)).fetchone()[0])
                ev['track_id'] = '0:0'
                conn.execute('UPDATE identity_evidence SET payload=? WHERE frame_idx=?', (json.dumps(ev), frame))
            conn.commit()
        diag.dump(diag.ROOT/'identity-index'/(identity_signatures.analysis(self.doc, self.doc['assets'][0])+'.json'), dict(jobId=previous))
        # 模拟审阅「确认并加入参考」：把新角度 [0,1,0] 加入人物 A 参考
        self.doc['people'][0]['references'].append(dict(key='a:1', embedding=[0, 1, 0]))
        with ExitStack() as stack:
            stack.enter_context(patch.object(cv2, 'VideoCapture', side_effect=AssertionError('video should not be opened')))
            stack.enter_context(patch.object(identity_continuity, 'motion_links', side_effect=AssertionError('optical flow should not run')))
            reapply = stack.enter_context(patch.object(identity_tracks, 'reapply_saved_tracks', wraps=identity_tracks.reapply_saved_tracks))
            replay = plans.start(self.doc, self.video)
            meta = self.wait_for_replay(replay['id'])
        self.assertEqual(meta['status'], 'complete', meta.get('error'))
        self.assertTrue(meta['recovery'].get('fast_vector_replay'))
        reapply.assert_called_once()
        faces = [record['faces'][0] for record in diag.records(replay['id'])]
        self.assertEqual(faces[1]['status'], 'matched')
        self.assertEqual(faces[1]['person_id'], 'A')
        self.assertEqual(faces[1]['model'], 'model-A')

    def test_local_repair_keeps_analysis_signature_and_overlays_preview_and_export(self):
        from MergeStudio.core import identity_signatures, repair_store

        result = self.run_plan(middle=[0, 1, 0], motion=False)
        token = result['plan']
        self.doc['assets'][0]['identityPlan'] = token
        before_sig = identity_signatures.analysis(self.doc, self.doc['assets'][0])
        repair_plan = dict(
            identity=diag.source_identity(self.video),
            revision=0,
            updates={'1': [dict(anchor='1:0', kind='redetect', face_rect=[8, 8, 58, 58],
                                landmarks=self.points.tolist(), model_id='model-A', person_id='A')]},
        )
        repair_store.apply(self.video, repair_plan)
        after_sig = identity_signatures.analysis(self.doc, self.doc['assets'][0])
        self.assertEqual(before_sig, after_sig)
        # 分析签名未失效：validate 依然通过
        self.assertEqual(plans.validate(self.doc, self.doc['assets'][0])['jobId'], token['jobId'])
        row = projects.compile_plan(self.doc)['rows'][0]
        # 预览消费期（faces_at）在第 1 帧叠加修复，第 0 帧不变
        repaired_faces = plans.faces_at(row['identity_plan'], 1, row['face_model_map'])
        self.assertEqual(repaired_faces[0]['identity']['status'], 'matched')
        self.assertEqual(repaired_faces[0]['identity']['model'], 'model-A')
        self.assertEqual(repaired_faces[0]['identity']['assignment_source'], 'manual_repair')
        untouched = plans.faces_at(row['identity_plan'], 0, row['face_model_map'])
        self.assertEqual(untouched[0]['identity']['assignment_source'], 'reference')
        # 导出消费期（populate_database）看到完全一致的修复结果
        database = self.root/'repaired_export.db'
        pipeline._init_db(database).close()
        plans.populate_database(row['identity_plan'], database, {1, 2, 3}, row['face_model_map'])
        with closing(sqlite3.connect(database)) as conn:
            self.assertEqual(
                conn.execute('SELECT frame_idx, model, face_id FROM face_data ORDER BY frame_idx').fetchall(),
                [(1, 'model-A', 'A'), (2, 'model-A', 'A'), (3, 'model-A', 'A')],
            )

    def test_failed_or_cancelled_replay_leaves_previous_plan_in_use(self):
        previous, index = self.replay_setup()
        old_records = diag.records(previous)

        def cancelled(job_id, settings, stop):
            entered.set()
            if not stop.wait(5):
                raise RuntimeError('test did not send cancellation')
            jobs.check(stop)

        for status, worker in [('error', None), ('cancelled', cancelled)]:
            with self.subTest(status=status):
                entered = threading.Event()
                with patch.object(plans, '_replay', side_effect=worker or RuntimeError('failed replay')):
                    replay = plans.start(self.doc, self.video)
                    if status == 'cancelled':
                        self.assertTrue(entered.wait(5))
                        jobs.cancel(replay['id'])
                    self.assertEqual(self.wait_for_replay(replay['id'])['status'], status)
                self.assertEqual(json.loads(index.read_text(encoding='utf-8'))['jobId'], previous)
                self.assertEqual(diag.records(previous), old_records)
                self.assertEqual(plans.validate(self.doc, self.doc['assets'][0])['jobId'], previous)

    def test_short_dropout_is_automatically_recovered_with_frozen_anchors(self):
        result=self.run_plan()
        self.assertEqual(result['recoveredFaces'],1);self.assertEqual(result['recoveredEvents'],1)
        self.assertEqual(result['events'],[])
        row=projects.compile_plan(self.doc)['rows'][0]
        face=plans.faces_at(row['identity_plan'],1,row['face_model_map'])[0]
        self.assertEqual((face['identity']['status'],face['identity']['person_id'],face['identity']['assignment_source']),('matched','A','continuity'))
        database=self.root/'export.db';pipeline._init_db(database).close()
        plans.populate_database(row['identity_plan'],database,{1,2,3},row['face_model_map'])
        with closing(sqlite3.connect(database)) as conn:
            self.assertEqual(conn.execute('SELECT frame_idx,model,face_id FROM face_data ORDER BY frame_idx').fetchall(),[(1,'model-A','A'),(2,'model-A','A'),(3,'model-A','A')])

    def test_known_original_person_and_competing_identity_never_become_a_dropout(self):
        result=self.run_plan(middle=[0,0,1]);self.assertEqual(result['recoveredFaces'],0)
        row=projects.compile_plan(self.doc)['rows'][0]
        face=plans.faces_at(row['identity_plan'],1,row['face_model_map'])[0]
        self.assertEqual(face['identity']['status'],'original_person');self.assertEqual(face['identity']['model'],'')

    def test_alignment_failure_is_not_classified_as_no_face_or_repaired(self):
        result=self.run_plan(bad_alignment=True)
        self.assertEqual(result['recoveredFaces'],0);self.assertEqual(result['events'][0]['reason'],'alignment_failed')

    def test_protected_original_is_kept_without_new_clips(self):
        result=self.run_plan(protected=True);self.assertEqual(result['events'],[])
        before=copy.deepcopy(self.doc['clips']);rows=projects.compile_plan(self.doc)['rows']
        self.assertEqual([r['mode'] for r in rows],['swap','original','swap']);self.assertEqual(self.doc['clips'],before)

    def test_cache_survives_rename_repeat_and_trim_and_only_analysis_changes_invalidate(self):
        from MergeStudio.core import identity_signatures as signatures
        def policy(doc): return signatures.policy(doc,doc['assets'][0])
        self.run_plan();token=plans.validate(self.doc,self.doc['assets'][0])
        base=policy(self.doc)
        self.doc['people'][0]['name']='Renamed';repeat=copy.deepcopy(self.doc['clips'][0]);repeat['id']='repeat';self.doc['clips'].append(repeat)
        self.assertEqual(plans.validate(self.doc,self.doc['assets'][0]),token)
        # 判定层变化（阈值/参考）不再作废计划：只有 policy 层过期，消费期重算。
        changed=copy.deepcopy(self.doc);changed['identityThreshold']=.6
        self.assertEqual(plans.validate(changed,changed['assets'][0])['analysisSignature'],token['analysisSignature'])
        self.assertNotEqual(policy(changed),base)
        changed=copy.deepcopy(self.doc);changed['people'][0]['references'][0]['embedding']=[0,1,0]
        self.assertEqual(plans.validate(changed,changed['assets'][0])['analysisSignature'],token['analysisSignature'])
        self.assertNotEqual(policy(changed),base)
        # 分析层变化必须重跑：换检测器（以及几何/角度/源文件）。
        for field,value in [('detector','Different')]:
            changed=copy.deepcopy(self.doc);changed[field]=value
            with self.assertRaises(ValueError):plans.validate(changed,changed['assets'][0])

    def test_current_policy_is_applied_at_consumption_without_new_analysis(self):
        self.run_plan();row=projects.compile_plan(self.doc)['rows'][0]
        before=plans.faces_at(row['identity_plan'],1,row['face_model_map'],
                              row['identity_decisions'],row['identity_policy'])[0]
        self.assertEqual(before['identity']['person_id'],'A')
        # 换掉 A 的参考：同一次分析、同一份缓存，判定立刻按新策略重算。
        self.doc['people'][0]['references'][0]['embedding']=[0.,1.,0.]
        row=projects.compile_plan(self.doc)['rows'][0]
        after=plans.faces_at(row['identity_plan'],1,row['face_model_map'],
                             row['identity_decisions'],row['identity_policy'])[0]
        self.assertNotEqual(after['identity'].get('person_id'),'A')
        self.assertNotEqual(after['identity']['status'],'matched')

    def test_recomputing_with_the_same_policy_is_stable(self):
        self.run_plan();row=projects.compile_plan(self.doc)['rows'][0]
        first=plans.faces_at(row['identity_plan'],1,row['face_model_map'],None,row['identity_policy'])[0]
        second=plans.faces_at(row['identity_plan'],1,row['face_model_map'],None,row['identity_policy'])[0]
        self.assertEqual(first['identity'],second['identity'])
        # 策略没变时，短断恢复的帧仍然算数。
        self.assertEqual(first['identity']['status'],'matched')
        self.assertEqual(first['identity']['assignment_source'],'continuity')

    def test_manual_decisions_apply_at_consumption_and_do_not_invalidate_the_plan(self):
        self.run_plan();row=projects.compile_plan(self.doc)['rows'][0]
        face=plans.faces_at(row['identity_plan'],0,row['face_model_map'],None,row['identity_policy'])[0]
        rect=list(face['face_rect'])
        self.doc['assets'][0]['identityIgnored']=[dict(frame=0,rect=rect)]
        self.doc['assets'][0]['identityConfirms']=[dict(frame=2,rect=rect,personId='A',model='model-A')]
        row=projects.compile_plan(self.doc)['rows'][0]
        ignored=plans.faces_at(row['identity_plan'],0,row['face_model_map'],
                               row['identity_decisions'],row['identity_policy'])[0]
        confirmed=plans.faces_at(row['identity_plan'],2,row['face_model_map'],
                                 row['identity_decisions'],row['identity_policy'])[0]
        self.assertEqual(ignored['identity']['status'],'manual_ignored')
        self.assertEqual(confirmed['identity']['status'],'matched')
        self.assertEqual(confirmed['identity']['assignment_source'],'manual')
        # 人工决定属于判定层：计划本身仍然有效，不需要重新分析。
        plans.validate(self.doc,self.doc['assets'][0])

    def test_moved_video_and_original_ranges_keep_analysis_cache(self):
        first = self.run_plan()
        old_sig = first['plan']['analysisSignature']
        index = diag.ROOT / 'identity-index' / (old_sig + '.json')
        diag.dump(index, {'jobId': first['id']})
        moved = Path(self.video).parent / 'relocated' / 'renamed.mp4'
        moved.parent.mkdir(parents=True, exist_ok=True)
        Path(self.video).rename(moved)
        doc_moved = copy.deepcopy(self.doc)
        doc_moved['assets'][0]['path'] = str(moved)
        doc_moved['assets'][0]['fingerprint'] = projects.fingerprint(moved)
        with patch.object(jobs, 'start', side_effect=AssertionError('should reuse analysis cache')):
            reused = plans.start(doc_moved, str(moved))
        self.assertEqual(reused['status'], 'complete')
        self.assertEqual(reused['plan']['jobId'], first['plan']['jobId'])
        self.assertEqual(reused['plan']['analysisSignature'], old_sig)
        # 项目级 originalRanges 变动只影响判定层，不作废分析层签名。
        doc_ranges = copy.deepcopy(doc_moved)
        doc_ranges['assets'][0]['originalRanges'] = [dict(start=0, end=1)]
        s_before = plans.settings_for(doc_moved, doc_moved['assets'][0])
        s_after = plans.settings_for(doc_ranges, doc_ranges['assets'][0])
        self.assertEqual(s_before['analysis_signature'], s_after['analysis_signature'])
        self.assertNotEqual(s_before['policy_signature'], s_after['policy_signature'])

    def test_local_geometry_override_cannot_silently_reuse_global_source_geometry(self):
        self.run_plan();self.doc['clips'][0]['config']={'face_margin':.7}
        with self.assertRaisesRegex(ValueError,'片段覆盖了检测或对齐参数'):
            projects.compile_plan(self.doc)

    def test_manual_local_threshold_is_respected_by_automatic_recovery(self):
        self.doc['identityThresholdRanges']=[dict(start=1,end=1,threshold=.7)]
        result=self.run_plan();self.assertEqual(result['recoveredFaces'],0)
        self.assertEqual(result['events'][0]['reason'],'identity_unmatched')

    def test_preview_without_plan_uses_the_assets_detection_angles_and_local_threshold(self):
        a=self.doc['assets'][0];a['angleSegments']=[dict(start=0,end=2,angles=[90])];a['identityThresholdRanges']=[dict(start=0,end=2,threshold=.8)]
        face=dict(face_rect=[8,8,58,58],landmarks=self.points,transform_mat=np.float32([[1,0,0],[0,1,0]]),out_size=256,alignment_quality={'ok':True})
        with patch('MergeStudio.core.detector.factory.DetectorFactory.create',return_value=object()),patch('MergeStudio.core.detector.factory.LandmarkFactory.create',return_value=object()), \
             patch.object(diag,'detect_evidence',return_value=([face],dict(status='matched',raw_detections=1,valid_alignments=1,error=''))) as detect, \
             patch.object(pipeline,'_identity_crop',return_value=self.crop),patch('MergeStudio.core.face_embedder.compute_embedding',return_value=np.float32([.7,math.sqrt(.51),0])):
            _,info=render_frame(self.doc,1)
        self.assertEqual(detect.call_args.kwargs['detection_angles'],[90]);self.assertEqual(info['faces'][0]['identity']['status'],'identity_unmatched')

    def test_global_source_overrides_do_not_leak_to_another_asset_in_a_multi_source_project(self):
        self.doc['angleSegments']=[dict(start=0,end=2,angles=[90])];self.doc['identityThresholdRanges']=[dict(start=0,end=2,threshold=.8)]
        b=copy.deepcopy(self.doc['assets'][0]);b['id']='b';self.doc['assets'].append(b)
        c=copy.deepcopy(self.doc['clips'][0]);c.update(id='second',assetId='b');self.doc['clips'].append(c)
        rows=projects.compile_plan(self.doc)['rows'];self.assertEqual(rows[1]['angle_segments'],[]);self.assertEqual(rows[1]['identity_threshold_ranges'],[])
        settings=plans.settings_for(self.doc,b);self.assertEqual(settings['angle_segments'],[]);self.assertEqual(settings['identity_threshold_ranges'],[])

    def test_preview_and_real_encoded_export_consume_plan_without_detection_or_rematching(self):
        self.run_plan();row=projects.compile_plan(self.doc)['rows'][0];decisions=[]
        def swap(frames,database,*args,**kwargs):
            with closing(sqlite3.connect(database)) as conn:decisions.extend(conn.execute('SELECT model,face_id FROM face_data ORDER BY frame_idx'))
        with patch('MergeStudio.core.detector.factory.DetectorFactory.create',side_effect=AssertionError('unexpected redetection')), \
             patch('MergeStudio.core.sequence_preview.predictor_for',return_value=(lambda x:x,256)), \
             patch('MergeStudio.api.routes_preview.get_xseg_extractor',return_value=None), \
             patch('MergeStudio.core.merger.MergeMaskedFace',side_effect=lambda image,*a,**k:(image,np.full(image.shape[:2],255,np.uint8))):
            image,info=render_frame(self.doc,1)
        self.assertTrue(image.startswith('data:image/jpeg;base64,'));self.assertEqual(info['faces'][0]['identity']['person_id'],'A')
        with patch.object(pipeline,'_stage2_detect_frames_mp',side_effect=AssertionError('unexpected redetection')), \
             patch.object(pipeline,'_stage3_match_faces',side_effect=AssertionError('unexpected rematching')),patch.object(pipeline,'_stage4_swap_faces_mp',side_effect=swap):
            run_sequence_export(projects.compile_plan(self.doc),self.root/'result.mp4')
        self.assertEqual(decisions,[('model-A','A')]*3);self.assertEqual(pipeline.probe_frame_count(self.root/'result.mp4'),3)

    def test_new_shot_cannot_bridge_even_if_a_motion_probe_would_accept(self):
        result=self.run_plan();database=diag.job_path(result['id'])/'analysis.sqlite'
        with closing(sqlite3.connect(database)) as conn:
            conn.execute("UPDATE face_data SET model='',face_id='' WHERE frame_idx=1")
            conn.execute('UPDATE identity_evidence SET payload=? WHERE frame_idx=1',(json.dumps(dict(status='identity_unmatched')),));conn.commit()
        index={i:diag.job_path(result['id'])/'frames'/f'{i:08d}.jpg' for i in range(3)}
        # 诊断帧不再批量落盘：这里预置读穿缓存，等价于 LazyFrames 按需抽到的帧。
        frames_dir=diag.job_path(result['id'])/'frames';frames_dir.mkdir(parents=True)
        for i in range(3):cv2.imwrite(str(frames_dir/f'{i:08d}.jpg'),np.full((64,64,3),128,np.uint8))
        with patch('MergeStudio.core.identity_continuity.motion_agrees',return_value=True):
            report=recover_identity_gaps(database,index,{'a':np.float32([1,0,0])},{'A':['a']},lambda *_:self.crop,lambda _:np.float32([1,0,0]),shots=[1])
        self.assertEqual(report['recovered_faces'],0);self.assertEqual(report['rejected']['shot_boundary'],1)

    def test_auto_templates_use_only_quality_original_matches_and_do_not_propagate(self):
        database=self.root/'templates.db';conn=pipeline._init_db(database)
        conn.execute('CREATE TABLE identity_vectors(frame_idx,face_idx,embedding,quality)');conn.execute('CREATE TABLE identity_evidence(frame_idx,face_idx,payload,PRIMARY KEY(frame_idx,face_idx))')
        for frame,angle in enumerate([45,75,120]):
            vector=[math.cos(math.radians(angle)),math.sin(math.radians(angle)),0]
            conn.execute('INSERT INTO identity_vectors VALUES(?,?,?,?)',(frame,0,json.dumps(vector),100))
            conn.execute('INSERT INTO face_data(frame_idx,face_idx) VALUES(?,?)',(frame,0))
            # 帧 0 是用户参考高置信认出的脸（L1 直认出的样子）；帧 1/2 当时未认出。
            status='matched' if frame==0 else 'identity_unmatched'
            evidence=dict(status=status,assignment_source='reference')
            if frame==0:evidence.update(person_id='A')
            conn.execute('INSERT INTO identity_evidence VALUES(?,?,?)',(frame,0,json.dumps(evidence)))
        conn.commit()
        people=profiles({'a':dict(person_id='A',embedding=[1,0,0]),'b':dict(person_id='B',embedding=[0,0,1])},{'a':'model-A','b':''})
        _,summary=plans.enrich(conn,people,.5)
        self.assertEqual(summary['referenceCount'],1)
        self.assertEqual([row['frame'] for row in summary['sources']['A']],[0])   # 抬线的帧 1 不回灌成参考
        self.assertEqual(conn.execute('SELECT model FROM face_data WHERE frame_idx=1').fetchone()[0],'model-A')
        self.assertEqual(conn.execute('SELECT model FROM face_data WHERE frame_idx=2').fetchone()[0],'')
        conn.close()

    def test_actual_optical_flow_and_landmark_probe_accepts_a_static_textured_track(self):
        writer=cv2.VideoWriter(str(self.video),cv2.VideoWriter_fourcc(*'mp4v'),10,(64,64));self.assertTrue(writer.isOpened())
        picture=cv2.resize(self.crop,(64,64))
        for _ in range(3):writer.write(picture)
        writer.release()
        self.doc['assets'][0]['fingerprint']=projects.fingerprint(self.video)
        result=self.run_plan(motion=None)
        self.assertEqual(result['recoveredFaces'],1)

    def test_cancelled_analysis_never_publishes_a_partial_plan(self):
        settings=plans.settings_for(self.doc,self.doc['assets'][0]);settings['identity_signature']=plans.digest(settings)
        meta=diag.create_job(self.video,settings);stop=threading.Event();stop.set();jobs._run(meta['id'],stop)
        value=plans.result(meta['id']);self.assertEqual(value['status'],'cancelled');self.assertNotIn('plan',value)

    def test_matching_completed_analysis_is_reused_without_starting_another_job(self):
        value=self.run_plan();token=value['plan'];diag.dump(diag.ROOT/'identity-index'/(token['signature']+'.json'),dict(jobId=token['jobId']))
        with patch.object(jobs,'start',side_effect=AssertionError('should reuse complete cache')):
            again=plans.start(self.doc,str(self.video))
        self.assertEqual(again['id'],value['id']);self.assertEqual(again['plan'],token)

    def test_dfl_saved_geometry_loads_without_source_images_and_preserves_sparse_face_index(self):
        from unittest.mock import Mock
        aligned=self.root/'aligned';aligned.mkdir();sample=aligned/'00001_7.jpg';sample.write_bytes(b'fixture')
        before=sample.read_bytes();database=self.root/'aligned.db'
        face=Mock();face.has_data.return_value=True;face.get_source_filename.return_value='00001.jpg'
        face.get_source_landmarks.return_value=self.points;face.get_source_rect.return_value=[8,8,58,58]
        face.get_image_to_face_mat.return_value=np.float32([[1,0,0],[0,1,0]])
        with patch('DFLIMG.DFLIMG.DFLIMG.load',return_value=face):
            pipeline._stage2_read_dfl_aligned(aligned,self.root/'missing-source-images',database,lambda *a:None,threading.Event(),require_frames=False)
        with closing(sqlite3.connect(database)) as conn:
            self.assertEqual(conn.execute('SELECT frame_idx,face_idx FROM face_data').fetchall(),[(1,7)])
        self.assertEqual(sample.read_bytes(),before);self.assertFalse((self.root/'missing-source-images').exists())

    def test_scan_retry_recovers_faces_the_primary_detector_misses(self):
        """无脸扫描看到脸而主检测器漏检的帧：当场换检测器重检，身份仍按正常阈值判。"""
        from MergeStudio.core.project_document import fingerprint as _fingerprint
        from MergeStudio.core.scan_evidence import Evidence
        with Evidence(_fingerprint(self.video), None) as store:
            store.add([(1, 1, 1, 0, 0, None)])      # 帧 1：扫描看到了脸
        face=dict(face_rect=[8,8,58,58],landmarks=self.points.copy(),transform_mat=np.float32([[1,0,0],[0,1,0]]),out_size=256,alignment_quality={'ok':True})
        calls=[]
        def detect(*args,**kwargs):
            calls.append(1)
            if len(calls)==2:      # 帧 1 的主检测（文档选的检测器）：整帧漏检
                return [],dict(status='not_detected',raw_detections=0,valid_alignments=0,error='')
            return [face],dict(status='matched',raw_detections=1,valid_alignments=1,error='')
        created=[]
        settings=plans.settings_for(self.doc,self.doc['assets'][0]);settings['identity_signature']=plans.digest(settings)
        meta=diag.create_job(self.video,settings)
        weak=np.float32([.46,math.sqrt(1-.46**2),0])
        with patch('MergeStudio.core.detector.factory.DetectorFactory.create',side_effect=lambda name,device:created.append(name) or object()), \
             patch('MergeStudio.core.detector.factory.LandmarkFactory.create',return_value=object()), \
             patch.object(diag,'detect_evidence',side_effect=detect), \
             patch('MergeStudio.core.export_pipeline._identity_crop',return_value=self.crop), \
             patch('MergeStudio.core.face_embedder.compute_embedding',side_effect=[np.float32([1,0,0]),weak,np.float32([1,0,0])]):
            jobs._run(meta['id'],threading.Event())
        meta=diag.read_job(meta['id']);self.assertEqual(meta['status'],'complete',meta.get('error'))
        records=diag.records(meta['id'])
        self.assertIn('RetinaFace_10g',created)
        # 帧 1 被重检找回：是「有脸但分数不够」，不再是未检出；重检来源记进帧证据
        self.assertEqual(records[1]['status'],'identity_unmatched')
        self.assertEqual(records[1]['evidence_source'],'scan_retry')
        self.assertEqual(records[0]['status'],'matched')
        self.assertNotIn('evidence_source',records[0])

    def test_reference_hints_cluster_faces_that_just_miss_the_threshold(self):
        result=self.run_plan(motion=False)      # 帧 1 弱向量 .46：像 A 却低于阈值（关掉连续性补回，让它留在未匹配）
        job=result['plan']['jobId']
        settings=diag.read_job(job)['settings']
        people=profiles(settings['face_db'],settings['face_model_map'])
        hints=plans._reference_hints(job,people,.5,[],min_frames=1)
        self.assertEqual([hint['personId'] for hint in hints],['A'])
        self.assertEqual(hints[0]['count'],1)
        self.assertEqual(hints[0]['samples'][0]['frame'],1)
        self.assertEqual(result['referenceHints'],[])   # 帧数不足时结果不带提示
        self.assertEqual(plans._reference_hints(job,people,.5,[],min_frames=30),[])


class EnrichSelectionTests(unittest.TestCase):
    """enrich 的参考选法（work/ceiling-lab/levers/参考链式扩充重选 的实验规则）：
    分散取样、二级 track 来源、链式轮数上限、防漂移下限。"""

    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.conn=sqlite3.connect(Path(tmp.name)/'analysis.sqlite');self.addCleanup(self.conn.close)
        self.conn.execute('CREATE TABLE identity_vectors(frame_idx,face_idx,embedding,quality)')
        self.conn.execute('CREATE TABLE identity_evidence(frame_idx,face_idx,payload,PRIMARY KEY(frame_idx,face_idx))')
        self.conn.execute('CREATE TABLE face_data(frame_idx,face_idx,model,face_id)')
        self.people={'A':dict(model='model-A',references=[np.float32([1.,0.,0.])])}

    def add_face(self,frame,vector,quality=100.,evidence=None,face=0):
        vector=np.asarray(vector,np.float32)
        self.conn.execute('INSERT INTO identity_vectors VALUES(?,?,?,?)',
                          (frame,face,json.dumps([float(v) for v in vector]),quality))
        self.conn.execute('INSERT INTO face_data VALUES(?,?,?,?)',(frame,face,'',''))
        row=dict(status='identity_unmatched',assignment_source='reference')
        row.update(evidence or {})
        self.conn.execute('INSERT INTO identity_evidence VALUES(?,?,?)',(frame,face,json.dumps(row)))

    def unit(self,vector):
        vector=np.asarray(vector,np.float32);return vector/np.linalg.norm(vector)

    def chain_from(self,origin,count,step=.68,dim=16):
        """相邻相似度恰为 step 的向量链（正交补构造）；隔一个的相似度 step²<SAME_CLUSTER_SIM。"""
        full=np.zeros(dim,np.float32);full[:len(origin)]=origin
        origin=self.unit(full)
        def complement(used):
            q=np.linalg.qr(np.stack([np.asarray(v,np.float64) for v in used]).T,mode='complete')[0]
            return q[:,len(used)]
        out=[.7*origin+math.sqrt(1-.7**2)*complement([origin])]
        for _ in range(count-1):
            out.append(step*out[-1]+math.sqrt(1-step*step)*complement([origin]+out))
        return [self.unit(v) for v in out]

    def test_diverse_sampling_dedupes_covered_looks_and_keeps_the_sharpest_of_each_cluster(self):
        eye=np.eye(8,dtype=np.float32)
        vectors=dict(dup=eye[0].copy(),near=self.unit(.8*eye[0]+.6*eye[1]),a=eye[2].copy(),
                     b=self.unit(.9*eye[2]+math.sqrt(1-.81)*eye[3]),
                     sharp=self.unit(.55*eye[4]+math.sqrt(1-.55**2)*eye[5]),dull=eye[4].copy())
        quality=dict(dup=200,near=150,a=100,b=90,sharp=80,dull=70)
        picked=plans._pick_diverse(list(vectors),vectors,quality,[eye[0]])
        # dup/near 与已有参考同长相（再清晰也不收）；b 与 a 同簇且更不清晰；dull 让位给更清晰的 sharp
        self.assertEqual(picked,['a','sharp'])

    def test_diverse_sampling_caps_each_round(self):
        eye=np.eye(20,dtype=np.float32)
        vectors={n:eye[n].copy() for n in range(20)}
        quality={n:20-n for n in vectors}
        picked=plans._pick_diverse(list(vectors),vectors,quality,[eye[0]])
        self.assertEqual(len(picked),12)              # 一轮最多 12 张
        self.assertNotIn(0,picked)                    # 与已有参考相同的长相不收

    def test_track_proven_faces_are_tier2_references_behind_the_original_similarity_gate(self):
        self.add_face(0,self.unit([.7,math.sqrt(.51),0]),evidence=dict(status='matched',person_id='A'))
        self.add_face(1,self.unit([.6,0,.8]),evidence=dict(status='matched',person_id='A',assignment_source='track'))
        self.add_face(2,self.unit([.45,0,.893]),evidence=dict(status='matched',person_id='A',assignment_source='track'))
        self.add_face(3,self.unit([.7,math.sqrt(.51),0]),evidence=dict(status='matched',person_id='A',assignment_source='track'))
        _,summary=plans.enrich(self.conn,self.people,.5)
        self.assertEqual(summary['referenceCount'],2)
        self.assertEqual([(row['frame'],row['stage']) for row in summary['sources']['A']],
                         [(0,'tier1'),(1,'tier2')])   # track 相似度不足阈值的不收；与一级同长相的不重复收

    def test_chain_expansion_stops_at_the_five_round_cap(self):
        chain=self.chain_from([1.,0.,0.],10)
        origin=np.zeros(16,np.float32);origin[0]=1.
        self.people={'A':dict(model='model-A',references=[origin])}
        self.assertGreaterEqual(float(chain[6]@chain[5]),plans.CHAIN_GATE_FLOOR)   # 第 6 轮仍有货可收
        self.assertLess(float(chain[6]@chain[5]),plans.NEW_LOOK_SIM)
        for frame,vector in enumerate(chain):
            self.add_face(frame,vector,evidence=dict(status='matched',person_id='A'))
        _,summary=plans.enrich(self.conn,self.people,.5)
        self.assertEqual(summary['chainRounds'],plans.CHAIN_ROUNDS)
        self.assertEqual(summary['referenceCount'],6)     # 一级 1 张 + 每轮 1 张 × 5 轮
        self.assertEqual([row['frame'] for row in summary['sources']['A']],[0,1,2,3,4,5])
        self.assertEqual([row['stage'] for row in summary['sources']['A']],
                         ['tier1','chain_r1','chain_r2','chain_r3','chain_r4','chain_r5'])

    def test_drift_floor_blocks_anchors_and_lifts(self):
        look=self.unit([.7,math.sqrt(.51),0.])            # 一级：对原始参考 0.7
        follower=self.unit([.6,.3,.74])                   # 链式锚：经 look 认回、对原始参考 0.60 ≥ 下限
        drifted=self.unit([.2,.52,.82])                   # 靠参考能过阈值，但对原始参考只有 0.20
        self.add_face(10,look,evidence=dict(status='matched',person_id='A'))
        self.add_face(11,self.unit(.68*look+math.sqrt(1-.68**2)*np.float32([-.7141,.7,0.])),
                      evidence=dict(status='matched',person_id='A'))   # 与 look 相似 0.68、与原始参考不像：链式收
        self.add_face(12,follower)
        self.add_face(13,drifted)
        _,summary=plans.enrich(self.conn,self.people,.5)
        self.assertEqual(summary['chainRounds'],2)
        self.assertEqual([(row['frame'],row['stage']) for row in summary['sources']['A']],
                         [(10,'tier1'),(11,'chain_r1'),(12,'chain_r2')])
        self.assertEqual(summary['matchedFaces'],1)       # follower 抬线；drifted 被下限拦回
        rows={f:(m,p) for f,m,p in self.conn.execute('SELECT frame_idx,model,face_id FROM face_data')}
        self.assertEqual(rows[12],('model-A','A'))
        self.assertEqual(rows[13],('',''))
        evidence=dict((f,json.loads(p)) for f,p in
                      self.conn.execute('SELECT frame_idx,payload FROM identity_evidence'))
        self.assertEqual((evidence[13]['status'],evidence[13]['assignment_source']),
                         ('identity_unmatched','reference'))   # 下限拦回的脸保持未匹配


class ModelVersionTests(unittest.TestCase):
    def test_replacing_detector_weights_invalidates_the_source_signature_without_loading_inference(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);implementation=root/'Detector.py';implementation.write_text('# fixture')
            weight=root/'detector.onnx';weight.write_bytes(b'first');arcface=root/'arcface.bin';arcface.write_bytes(b'arcface')
            with patch('inspect.getfile',return_value=str(implementation)), \
                 patch('MergeStudio.core.detector.factory.DetectorFactory._load',return_value=object), \
                 patch('MergeStudio.core.detector.factory.LandmarkFactory._load',return_value=object), \
                 patch('MergeStudio.core.face_embedder._find_model',return_value=arcface):
                document=dict(people=[]);first=plans.digest(signatures.detector_versions(document));weight.write_bytes(b'new model weights')
                self.assertNotEqual(plans.digest(signatures.detector_versions(document)),first)


if __name__=='__main__':unittest.main()
