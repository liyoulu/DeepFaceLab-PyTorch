import json
import sys
import threading
import types
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from MergeStudio.api import routes_analysis as api
from MergeStudio.core import merge_diagnostics as diag, analysis_jobs as jobs, repair_store


def test_read_only_plan_apply_and_undo_are_separate_and_source_checked(tmp_path,monkeypatch):
    monkeypatch.setattr(diag,'ROOT',tmp_path/'reports')
    monkeypatch.setattr(api,'idle',lambda:None)
    video=tmp_path/'source.mp4';video.write_bytes(b'source')
    fake=types.ModuleType('MergeStudio.api.routes_preview')
    fake._current_video=str(video);fake._last_detection={'frame_idx':3};fake._prediction_cache={3:'cached'}
    meta=diag.create_job(video)
    diag.update_job(meta['id'],status='complete',start=0,end=5)
    plan={'id':'b'*32,'job_id':meta['id'],'status':'complete','revision':0,'identity':diag.source_identity(video),
          'affected_frames':1,'unresolved':[],'updates':{'3':[{'anchor':'3:0','kind':'identity','person_id':'person','model_id':'model'}]}}
    diag.dump(jobs.plan_path(meta['id'],plan['id']),plan)
    app=FastAPI();app.include_router(api.router,prefix='/api')
    with patch.dict(sys.modules,{'MergeStudio.api.routes_preview':fake}),TestClient(app,base_url='http://127.0.0.1') as client:
        public=client.get(f'/api/analysis/jobs/{meta["id"]}/plans/{plan["id"]}').json()
        assert 'updates' not in public
        assert repair_store.read(video)['revision']==0
        result=client.post(f'/api/repairs/{meta["id"]}/{plan["id"]}/apply')
        assert result.status_code==200,result.text
        operation=result.json()
        assert repair_store.read(video)['revision']==1
        assert client.get('/api/repairs/state',params={'video_path':str(video)}).json()=={'revision':1,'operation_id':operation['operation_id']}
        assert client.post(f'/api/repairs/{meta["id"]}/{plan["id"]}/apply').status_code==409
        assert client.post('/api/repairs/undo',json=dict(operation_id=operation['operation_id'],revision=1,video_path=str(video))).status_code==200
        assert repair_store.read(video)['frames']=={}
        video.write_bytes(b'different source')
        assert client.post(f'/api/repairs/{meta["id"]}/{plan["id"]}/apply').status_code==409


def test_cancel_affects_only_analysis_job(tmp_path,monkeypatch):
    monkeypatch.setattr(diag,'ROOT',tmp_path/'reports')
    video=tmp_path/'source.mp4';video.write_bytes(b'source')
    meta=diag.create_job(video)
    owned,unrelated=threading.Event(),threading.Event()
    monkeypatch.setattr(jobs,'STOPS',{meta['id']:owned,'other':unrelated})
    jobs.cancel(meta['id'])
    assert owned.is_set() and not unrelated.is_set()


def test_repair_range_and_busy_rejection_create_no_orphan_plan(tmp_path,monkeypatch):
    monkeypatch.setattr(diag,'ROOT',tmp_path/'reports')
    video=tmp_path/'source.mp4';video.write_bytes(b'source')
    meta=diag.create_job(video)
    diag.update_job(meta['id'],status='complete',start=10,end=20)
    import pytest
    with pytest.raises(ValueError,match='范围'):
        jobs.repair_preview(meta['id'],{'operation':'redetect','start':0,'end':20})
    monkeypatch.setattr(jobs,'STOPS',{'other':threading.Event()})
    with pytest.raises(ValueError,match='正在运行'):
        jobs.repair_preview(meta['id'],{'operation':'redetect','start':10,'end':20})
    assert not list(diag.job_path(meta['id']).glob('plan-*.json'))


def test_cancelled_worker_holds_slot_until_it_has_exited(tmp_path,monkeypatch):
    import pytest
    monkeypatch.setattr(diag,'ROOT',tmp_path/'reports')
    video=tmp_path/'source.mp4';video.write_bytes(b'source')
    meta=diag.create_job(video)
    diag.update_job(meta['id'],status='complete',start=0,end=5)
    stopping=threading.Event();stopping.set()
    monkeypatch.setattr(jobs,'STOPS',{'stopping-worker':stopping})
    with pytest.raises(ValueError,match='正在运行'):
        jobs.start(str(video),{})
    with pytest.raises(ValueError,match='正在运行'):
        jobs.repair_preview(meta['id'],{'operation':'redetect'})
    assert not list(diag.job_path(meta['id']).glob('plan-*.json'))


def test_repair_preview_rejects_diagnosis_from_previous_revision(tmp_path,monkeypatch):
    import pytest
    monkeypatch.setattr(diag,'ROOT',tmp_path/'reports')
    video=tmp_path/'source.mp4';video.write_bytes(b'source')
    meta=diag.create_job(video)
    diag.update_job(meta['id'],status='complete',start=0,end=5,revision=0)
    repair_store.apply(video,dict(identity=meta['identity'],revision=0,updates={}))
    with pytest.raises(ValueError,match='重新诊断'):
        jobs.repair_preview(meta['id'],{'operation':'redetect'})
    assert not list(diag.job_path(meta['id']).glob('plan-*.json'))
