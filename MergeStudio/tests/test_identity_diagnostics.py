import json
import sqlite3
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

from MergeStudio.core import merge_diagnostics as diag, repair_store
from MergeStudio.core.identity_policy import profiles, identify, model_id


def test_explicit_reference_group_and_model_conflict():
    refs={'a':{'person_id':'person','embedding':[1,0]},'b':{'person_id':'person','embedding':[.8,.6]}}
    group=profiles(refs,{'a':'model-1','b':'model-1'})
    assert identify(np.float32([.8,.6]),group)['person_id']=='person'
    with pytest.raises(ValueError,match='不同模型'):
        profiles(refs,{'a':'model-1','b':'model-2'})


def test_low_threshold_never_resolves_competing_people():
    group=profiles({'a':[1,0],'b':[.999,.04]},{'a':'model-1','b':'model-2'})
    result=identify(np.float32([1,0]),group,.3)
    assert result['status']=='identity_ambiguous'
    assert result['model']==''


@pytest.mark.parametrize('vector',[[float('nan'),0],[0,0]])
def test_invalid_identity_evidence_never_matches(vector):
    with pytest.raises(ValueError,match='特征无效'):
        identify(vector,profiles({'ref':[1,0]},{'ref':'model'}))


def test_same_prefix_model_names_keep_distinct_identity(tmp_path):
    assert model_id(tmp_path/'a/身份C_one.dfm')!=model_id(tmp_path/'b/身份C_two.dfm')
    assert model_id(tmp_path/'a/身份C.dfm')!=model_id(tmp_path/'b/身份C.dfm')


@pytest.mark.parametrize('raw,faces,error,expected',[
    ([[]],[],None,'not_detected'),
    ([[(1,2,30,40)]],[],None,'alignment_failed'),
    ([[]],[],RuntimeError('inference failed'),'processing_failed'),
])
def test_raw_detection_alignment_and_runtime_failure_are_distinct(raw,faces,error,expected):
    class Detector:
        def extract(self,image):
            if error:raise error
            return raw
    def fake(detector,*args,**kwargs):
        detector.extract(None)
        return faces
    with patch('MergeStudio.core.detector.pipeline.detect_and_align',side_effect=fake):
        _,record=diag.detect_evidence(Detector(),object(),None)
    assert record['status']==expected


def test_repairs_are_source_scoped_versioned_and_undoable(tmp_path,monkeypatch):
    monkeypatch.setattr(diag,'ROOT',tmp_path/'reports')
    video=tmp_path/'video.mp4';video.write_bytes(b'first')
    plan={'identity':diag.source_identity(video),'revision':0,'updates':{'42':[{'anchor':'42:0','kind':'identity','person_id':'a','model_id':'model'}]}}
    result=repair_store.apply(video,plan)
    assert repair_store.read(video)['frames']['42'][0]['person_id']=='a'
    with pytest.raises(ValueError,match='版本'):
        repair_store.apply(video,plan)
    repair_store.undo(video,result['operation_id'],result['revision'])
    assert repair_store.read(video)['frames']=={}
    video.write_bytes(b'changed source')
    with pytest.raises(ValueError,match='源视频'):
        repair_store.apply(video,plan)


def test_stage_records_and_intervals_survive_temporary_frames(tmp_path,monkeypatch):
    monkeypatch.setattr(diag,'ROOT',tmp_path/'reports')
    video=tmp_path/'video.mp4';video.write_bytes(b'video')
    meta=diag.create_job(video)
    for idx,status in [(4,'not_detected'),(5,'identity_unmatched'),(6,'identity_unmatched'),(7,'processing_failed')]:
        diag.save_record(meta['id'],idx,{'status':status,'raw_detections':int(idx in (5,6)),'valid_alignments':int(idx in (5,6))})
    assert diag.intervals(meta['id'],'identity_unmatched')==[{'start':5,'end':6,'status':'identity_unmatched','label':'身份未匹配'}]
    assert diag.known_face_frames(video)=={5,6}


def test_cli_never_exposes_apply_export_or_process_control():
    import subprocess, sys
    tool=Path(__file__).parents[2]/'tools/merge_audit.py'
    for command in ('apply','export','stop'):
        result=subprocess.run([sys.executable,str(tool),command],capture_output=True,timeout=15)
        assert result.returncode==2 and b'invalid choice' in result.stderr


def test_repair_geometry_replaces_unique_box_and_rejects_ambiguous_overlap():
    points=np.zeros((68,2),np.float32);points[36:42]=[30,40];points[42:48]=[70,40]
    repair={'landmarks':points.tolist(),'face_rect':[0,0,100,100]}
    different=points+20
    faces=[{'landmarks':different,'face_rect':[0,0,100,100]}]
    assert repair_store.geometry_match(repair,faces)==(0,True)
    assert repair_store.geometry_match(repair,faces*2)==(None,False)
    assert repair_store.geometry_match(repair,[])==(None,True)


def test_local_retry_distinguishes_detector_from_identity_and_alignment(tmp_path,monkeypatch):
    import threading
    from MergeStudio.core import analysis_jobs as jobs
    from MergeStudio.core.detector.factory import DetectorFactory,LandmarkFactory
    import cv2
    monkeypatch.setattr(diag,'ROOT',tmp_path/'reports')
    video=tmp_path/'source.mp4';video.write_bytes(b'source')
    meta=diag.create_job(video);folder=diag.job_path(meta['id'])/'frames';folder.mkdir()
    face={'landmarks':np.zeros((68,2)).tolist(),'face_rect':[0,0,20,20],'alignment_quality':{'ok':True}}
    for idx,status in enumerate(('identity_unmatched','alignment_failed','not_detected')):
        cv2.imwrite(str(folder/f'{idx:08d}.jpg'),np.zeros((40,40,3),np.uint8))
        diag.save_record(meta['id'],idx,dict(status=status,detection_status='matched' if idx==0 else status,faces=[face] if idx!=2 else []))
    diag.update_job(meta['id'],status='complete',start=0,end=2)
    meta=diag.read_job(meta['id'])
    calls=[]
    monkeypatch.setattr(LandmarkFactory,'create',lambda *a:object())
    monkeypatch.setattr(DetectorFactory,'create',lambda name,*a:calls.append(name) or object())
    monkeypatch.setattr(diag,'detect_evidence',lambda *a,**k:([face],{}))
    with patch('MergeStudio.core.detector.pipeline.align_from_rect',return_value=[face]) as marker:
        plan=dict(id='a'*32,job_id=meta['id'],updates={},unresolved=[],status='running')
        jobs._preview(meta,plan,{'operation':'redetect'},threading.Event())
    assert calls==['RetinaFace_10g'] and marker.call_count==1
    assert set(plan['updates'])=={'1','2'}
    assert plan['unresolved'][0]['frame']==0


def test_bounded_analysis_does_not_decode_the_entire_video_for_count(tmp_path,monkeypatch):
    from MergeStudio.core import analysis_jobs as jobs
    video=tmp_path/'source.mkv';video.write_bytes(b'source')
    monkeypatch.setattr(jobs,'COUNTS',{})
    class Process:
        returncode=0
        def communicate(self,timeout=None):return b'{"streams":[{"nb_frames":"N/A"}]}',b''
        def poll(self):return 0
    class Capture:
        def get(self,_):return 23408
        def release(self):pass
    import threading
    with patch.object(jobs.subprocess,'Popen',return_value=Process()) as process,patch.object(jobs.cv2,'VideoCapture',return_value=Capture()):
        assert jobs.frame_count(str(video),threading.Event(),bounded=True)==23408
    assert process.call_count==1 and '-count_frames' not in process.call_args.args[0]
    assert jobs.COUNTS=={}  # An estimated bound cannot become export evidence.
