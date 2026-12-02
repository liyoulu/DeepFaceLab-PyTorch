"""预案预览的内存态：只带当前帧、校验版本与范围、绝不落盘。"""
import pytest

from MergeStudio.core import merge_diagnostics as diag, analysis_jobs as jobs, repair_store


def _fixture(tmp_path, monkeypatch):
    monkeypatch.setattr(diag, 'ROOT', tmp_path / 'reports')
    video = tmp_path / 'source.mp4'
    video.write_bytes(b'source')
    meta = diag.create_job(video)
    diag.update_job(meta['id'], status='complete', start=0, end=5)
    plan = {'id': 'c' * 32, 'job_id': meta['id'], 'status': 'complete', 'revision': 0,
            'identity': diag.source_identity(video), 'affected_frames': 2, 'unresolved': [],
            'updates': {'3': [{'anchor': '3:0', 'kind': 'identity', 'person_id': 'p', 'model_id': 'm'}],
                        '4': [{'anchor': '4:0', 'kind': 'identity', 'person_id': 'p', 'model_id': 'm'}]}}
    diag.dump(jobs.plan_path(meta['id'], plan['id']), plan)
    return str(video), meta, plan


def test_preview_state_carries_only_the_requested_frame(tmp_path, monkeypatch):
    video, meta, plan = _fixture(tmp_path, monkeypatch)
    state = jobs.preview_state(meta['id'], plan['id'], video, 3)
    assert set(state['frames']) == {'3'}
    assert state['frames']['3'][0]['model_id'] == 'm'
    assert state['revision'] == 0
    assert repair_store.read(video)['revision'] == 0, '预览不写盘'


def test_preview_state_preserves_unaffected_saved_repairs_on_the_same_frame(tmp_path, monkeypatch):
    video, meta, plan = _fixture(tmp_path, monkeypatch)
    pending = plan['updates']['3'][0]
    retained = {'anchor': '3:1', 'kind': 'identity', 'person_id': 'q', 'model_id': 'other'}
    saved = {**pending, 'model_id': 'old'}
    repair_store.apply(video, {**plan, 'updates': {'3': [saved, retained]}})
    diag.update_job(meta['id'], revision=1)
    plan['revision'] = 1
    diag.dump(jobs.plan_path(meta['id'], plan['id']), plan)

    state = jobs.preview_state(meta['id'], plan['id'], video, 3)
    assert state['frames'] == {'3': [retained, pending]}
    assert repair_store.read(video)['frames'] == {'3': [saved, retained]}

    repair_store.apply(video, plan)
    assert repair_store.read(video)['frames']['3'] == state['frames']['3']


def test_preview_state_rejects_frames_outside_the_diagnosed_range(tmp_path, monkeypatch):
    video, meta, plan = _fixture(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match='范围'):
        jobs.preview_state(meta['id'], plan['id'], video, 9)


def test_preview_state_refuses_a_plan_whose_revision_drifted(tmp_path, monkeypatch):
    video, meta, plan = _fixture(tmp_path, monkeypatch)
    repair_store.apply(video, plan)
    with pytest.raises(ValueError):
        jobs.preview_state(meta['id'], plan['id'], video, 3)


def test_preview_state_refuses_another_source_file(tmp_path, monkeypatch):
    video, meta, plan = _fixture(tmp_path, monkeypatch)
    other = tmp_path / 'other.mp4'
    other.write_bytes(b'other source')
    with pytest.raises(ValueError, match='源视频'):
        jobs.preview_state(meta['id'], plan['id'], str(other), 3)


def test_the_preview_route_hands_the_plan_ids_to_the_renderer(monkeypatch):
    """前端只要带上 repairJob/repairPlan，渲染就拿到 (job, plan)；不带就走原来的路径。"""
    from MergeStudio.api import routes_sequence as seq
    from MergeStudio.core import sequence_preview

    seen = []

    def fake(document, frame, inspect_faces=False, repair=None):
        seen.append(repair)
        return 'image', {'faces': []}

    monkeypatch.setattr(sequence_preview, 'render_frame', fake)
    from MergeStudio.api import routes_export
    monkeypatch.setattr(routes_export, '_job_alive', lambda: False)

    seq.preview(seq.PreviewRequest(document={}, frame=12, repairJob='job-1', repairPlan='plan-1'))
    seq.preview(seq.PreviewRequest(document={}, frame=12))
    assert seen == [('job-1', 'plan-1'), None]

    with pytest.raises(Exception):
        seq.preview(seq.PreviewRequest(document={}, frame=12, repairJob='job-1'))

    def explode(document, frame, inspect_faces=False, repair=None):
        raise ValueError('预案已过期，请重新检查')

    monkeypatch.setattr(sequence_preview, 'render_frame', explode)
    with pytest.raises(Exception) as error:
        seq.preview(seq.PreviewRequest(document={}, frame=12, repairJob='job-1', repairPlan='plan-1'))
    assert '预案已过期' in str(getattr(error.value, 'detail', error.value))


def test_preview_progress_only_reports_matched_targets_largest_first():
    from MergeStudio.core.sequence_preview import _merge_target_rects
    faces = [
        {'face_rect': [1, 1, 100, 100], 'identity': {'status': 'original_person'}},
        {'face_rect': [1, 1, 10, 10], 'identity': {'status': 'matched'}},
        {'rect': [1, 1, 20, 20], 'identity': {'status': 'matched'}},
        {'rect': [3, 3, 50, 50], 'identity': {'status': 'manual_ignored'}},
    ]
    assert _merge_target_rects(faces) == [[1, 1, 20, 20], [1, 1, 10, 10]]


def test_preview_cache_uses_current_source_and_rechecks_repair_plan(tmp_path, monkeypatch):
    import numpy as np
    from MergeStudio.core import sequence_preview

    video, meta, plan = _fixture(tmp_path, monkeypatch)
    other = str(tmp_path / 'other.mp4')
    rows = [
        dict(video_path=other, sequenceIn=0, durationFrames=1, sourceIn=0, sourceOut=1,
             sourceFps='30', clipId='first', mode='original'),
        dict(video_path=video, sequenceIn=1, durationFrames=6, sourceIn=0, sourceOut=6,
             sourceFps='30', clipId='second', mode='original'),
    ]
    monkeypatch.setattr(sequence_preview, '_frame_cache', {})
    monkeypatch.setattr(sequence_preview, '_cached_plan', lambda _: (
        'fixture', dict(rows=rows, settings={'fps': '30', 'width': 32, 'height': 32}, totalFrames=7)))
    reads = []
    def read(path, frame):
        reads.append((path, frame))
        return True, np.zeros((32, 32, 3), np.uint8)
    monkeypatch.setattr(sequence_preview, '_read_frame', read)
    revisions = {other: 0, video: 0}
    monkeypatch.setattr(repair_store, 'read', lambda path: {'revision': revisions[path], 'frames': {}})
    sequence_preview.render_frame({}, 4)
    sequence_preview.render_frame({}, 4)
    assert reads == [(video, 3)]
    revisions[video] = 1
    sequence_preview.render_frame({}, 4)
    assert reads == [(video, 3), (video, 3)]

    revisions[video] = 0
    sequence_preview.render_frame({}, 4, repair=(meta['id'], plan['id']))
    diag.update_job(meta['id'], status='cancelled')
    with pytest.raises(ValueError, match='先完成诊断'):
        sequence_preview.render_frame({}, 4, repair=(meta['id'], plan['id']))


def test_preview_exposes_target_coordinates_before_render_returns(monkeypatch):
    import asyncio
    from uuid import uuid4
    from fastapi.testclient import TestClient
    from MergeStudio.api import routes_export, routes_sequence as seq
    from MergeStudio.api.server import create_app
    from MergeStudio.core import sequence_preview

    token = uuid4()
    target = [[20, 30, 80, 90]]
    monkeypatch.setattr(routes_export, '_job_alive', lambda: False)

    def render(document, frame, *, on_faces, **options):
        assert asyncio.run(seq.preview_progress(token)) == {'rects': None}
        on_faces(target)
        assert asyncio.run(seq.preview_progress(token)) == {'rects': target}
        return 'result', {'faces': []}

    monkeypatch.setattr(sequence_preview, 'render_frame', render)
    with TestClient(create_app()) as client:
        assert client.get(f'/api/sequence/preview-progress/{token}').json() == {'rects': None}
        response = client.post('/api/sequence/preview', json={'document': {}, 'frame': 0, 'progressId': str(token)})
        assert response.status_code == 200
        assert response.json()['image'] == 'result'
        assert client.get(f'/api/sequence/preview-progress/{token}').json() == {'rects': target}
        assert client.get(f'/api/sequence/preview-progress/{uuid4()}').json() == {'rects': None}
