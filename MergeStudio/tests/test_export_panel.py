"""Progress semantics and file access; no model, GPU or real training involved."""
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from MergeStudio.api import routes_export as export
from MergeStudio.api import routes_reveal as reveal


@pytest.fixture
def job(monkeypatch, tmp_path):
    result = tmp_path / 'result.mp4'
    result.write_bytes(b'video-test')
    state = dict(running=True, job_id='job-a', stage=0, progress=0, message='',
                 output_path=str(result), export_mode='full', scope='', scope_kind='swap')
    monkeypatch.setattr(export, '_export_job', state)
    export._export_stop.clear()
    return state


def test_finalization_is_not_completion(job):
    export._update_progress(6, 'Encoding', 1, '编码完成，正在整理临时缓存…')
    assert job['running'] and job['phase'] == 'finalizing'
    with pytest.raises(HTTPException) as error:
        export.completed_output('job-a')
    assert error.value.status_code == 409


def test_original_and_segment_scoping(job):
    export._update_progress(6, 'Encoding', .2, '片段 1/3 · 保留原画（跳过换脸）')
    assert not job['progress_known'] and job['scope_kind'] == 'original'
    export._update_progress(0, 'Reading', .2, '片段 2/3')
    assert job['scope'] == '片段 2/3' and job['scope_kind'] == 'swap'
    export._update_progress(3, 'Swap', .4, '片段 2/3 · 40/100')
    assert job['progress_known']
    export._update_progress(6, 'Encoding', .99, '拼接原画与换脸片段，合入原音轨…')
    assert job['scope'] == '' and job['phase'] == 'finalizing'


def test_download_recovery_and_stale_jobs(job):
    app = FastAPI()
    app.include_router(export.router, prefix='/api')
    with TestClient(app, base_url='http://127.0.0.1:8005') as client:
        assert client.get('/api/export/progress/default').json()['job_id'] == 'job-a'
        assert client.get('/api/export/progress/old-job').status_code == 404
        assert client.post('/api/export/cancel/old-job').status_code == 409
        assert client.get('/api/export/download/job-a').status_code == 409
        job.update(running=False, message='Complete')
        assert client.get('/api/export/download/job-a').content == b'video-test'
        assert client.get('/api/export/download/job-a', headers={'Origin':'https://example.com'}).status_code == 403
        assert client.get('/api/export/download/old-job').status_code == 404


def test_reveal_current_result_outside_workspace(job, monkeypatch):
    app = FastAPI()
    app.include_router(reveal.router, prefix='/api')
    called = []
    monkeypatch.setattr('tools.faceid_browser.reveal_file_in_explorer', called.append)
    monkeypatch.setattr(reveal, '_workspace_root', lambda: __import__('pathlib').Path(job['output_path']).parent/'workspace')
    job.update(running=False, message='Complete')
    with TestClient(app, base_url='http://127.0.0.1:8005') as client:
        assert client.post('/api/export/reveal', json={'path':job['output_path']}).json()['status'] == 'ok'
        assert called == [job['output_path']]
        assert client.post('/api/export/reveal', json={'path':job['output_path']},headers={'Origin':'https://example.com'}).status_code == 403
