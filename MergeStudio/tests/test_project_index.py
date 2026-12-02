import json

import cv2
import numpy as np
from fastapi import FastAPI
from fastapi.testclient import TestClient

from MergeStudio.api.routes_sequence import router
from MergeStudio.core import project_document as projects, project_index


def test_library_groups_project_ids_and_reads_cover_without_moving_files(tmp_path, monkeypatch):
    monkeypatch.setattr(projects, 'STORE', tmp_path / 'projects')
    video = tmp_path / 'source.avi'
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*'MJPG'), 30, (48, 32))
    assert writer.isOpened()
    for color in ((0, 0, 0), (40, 100, 200), (50, 100, 200)):
        writer.write(np.full((32, 48, 3), color, dtype=np.uint8))
    writer.release()
    video_bytes = video.read_bytes()
    doc = projects.new_document('访谈')
    doc['revision'] = 1
    doc['assets'] = [{'id': 'source', 'path': str(video)}]
    doc['clips'] = [{'assetId': 'source', 'sourceIn': 1, 'durationFrames': 2}]
    projects.STORE.mkdir()
    project_file = projects.project_path(doc['id'])
    original = json.dumps(doc).encode()
    project_file.write_bytes(original)

    app = FastAPI()
    app.include_router(router, prefix='/api')
    with TestClient(app, base_url='http://localhost') as client:
        row = client.get('/api/projects').json()['projects'][0]
        assert row['assets'] == 1 and row['hasCover'] is True
        response = client.get(f'/api/projects/{doc["id"]}/cover')
        assert response.status_code == 200
        image = cv2.imdecode(np.frombuffer(response.content, dtype=np.uint8), cv2.IMREAD_COLOR)
        assert image.mean() > 90  # The clip starts on a bright frame, after the dark source first frame.
        folder = client.post('/api/project-index/folders', json={'name': '待复核'}).json()['folders'][0]
        assert client.post('/api/project-index/folders', json={'name': '待复核'}).status_code == 400
        endpoint = f'/api/project-index/projects/{doc["id"]}'
        assert client.put(endpoint, json={'folderId': folder['id']}).status_code == 200
        assert client.get('/api/project-index').json()['locations'] == {doc['id']: folder['id']}
        assert client.put(endpoint, json={'folderId': 'missing'}).status_code == 400
        assert client.put(endpoint, json={'folderId': None}).json()['locations'] == {}

    assert project_file.read_bytes() == original
    assert video.read_bytes() == video_bytes


def test_whole_video_and_half_open_piece_are_independent_index_marks(tmp_path, monkeypatch):
    monkeypatch.setattr(projects, 'STORE', tmp_path / 'projects')
    video = tmp_path / 'source.mp4'
    original = b'source placeholder'
    video.write_bytes(original)
    calls = []

    def probe(path):
        calls.append(path)
        return dict(path=str(video), name=video.name, fingerprint='stable', fps='30',
                    totalFrames=30, width=48, height=32)

    monkeypatch.setattr(projects, 'probe_asset', probe)
    app = FastAPI()
    app.include_router(router, prefix='/api')
    with TestClient(app, base_url='http://localhost') as client:
        added = client.post('/api/project-index/videos', json={'path': str(video)}).json()
        key = added['videoId']
        endpoint = '/api/project-index/favorites'
        whole = {'path': str(video), 'favorite': True}
        part = {**whole, 'sourceIn': 3, 'sourceOut': 13}
        assert client.put(endpoint, json=whole).status_code == 200
        assert client.put(endpoint, json=part).status_code == 200
        state = client.get('/api/project-index').json()
        assert [row['id'] for row in state['videos']] == [key]
        assert {row['id'] for row in state['favorites']} == {key, f'{key}:3:13'}
        assert client.put(endpoint, json={**whole, 'favorite': False}).status_code == 200
        state = client.get('/api/project-index').json()
        assert [row['id'] for row in state['videos']] == [key]
        assert [row['id'] for row in state['favorites']] == [f'{key}:3:13']
        assert client.put(endpoint, json={**part, 'sourceOut': 31}).status_code == 400
        hidden_endpoint = '/api/project-index/hidden'
        assert client.put(hidden_endpoint, json={'path': str(video), 'hidden': True}).status_code == 200
        assert client.put(hidden_endpoint, json={'path': str(video), 'sourceIn': 3, 'sourceOut': 13, 'hidden': True}).status_code == 200
        state = client.get('/api/project-index').json()
        assert set(state['hidden']) == {key, f'{key}:3:13'}
        assert client.put(hidden_endpoint, json={'path': str(video), 'hidden': False}).status_code == 200
        state = client.get('/api/project-index').json()
        assert state['hidden'] == [f'{key}:3:13']
        assert client.put(hidden_endpoint, json={'path': str(video), 'sourceIn': 3, 'hidden': True}).status_code == 400
    assert len(calls) == 1
    assert list(projects.STORE.glob('*.merge.json')) == []
    assert video.read_bytes() == original


def test_recycle_library_video_moves_file_and_blocks_referenced(tmp_path, monkeypatch):
    monkeypatch.setattr(projects, 'STORE', tmp_path / 'projects')
    video = tmp_path / 'clip.mp4'
    video.write_bytes(b'clip bytes')
    recycled = tmp_path / 'recycled-clip.mp4'
    monkeypatch.setattr(projects, '_recycle_project', lambda path: path.replace(recycled))
    monkeypatch.setattr(projects, '_restore_recycled', lambda path: recycled.replace(path))
    monkeypatch.setattr(projects, 'probe_asset', lambda path: dict(
        path=str(video.resolve()), name=video.name, fingerprint='fp', fps='30',
        totalFrames=30, width=48, height=32))
    app = FastAPI()
    app.include_router(router, prefix='/api')
    with TestClient(app, base_url='http://localhost') as client:
        key = client.post('/api/project-index/videos', json={'path': str(video)}).json()['videoId']
        client.put('/api/project-index/favorites', json={'path': str(video), 'favorite': True})
        client.put('/api/project-index/hidden', json={'path': str(video), 'hidden': True})
        endpoint = f'/api/project-index/videos/{key}'
        assert client.delete(endpoint, headers={'Origin': 'https://example.com'}).status_code == 403
        assert client.delete('/api/project-index/videos/unknown').status_code == 404

        doc = projects.new_document('占用中')
        doc['assets'] = [dict(id='b' * 32, path=str(video), name=video.name,
                             fingerprint=projects.fingerprint(video), fps='30',
                             totalFrames=30, width=48, height=32, analysis=None, assignments={})]
        saved = projects.save(doc, 0)
        assert client.delete(endpoint).status_code == 400
        assert video.is_file()

        projects.project_path(saved['id']).unlink()
        response = client.delete(endpoint)
        assert response.status_code == 200
        state = response.json()
        assert state['videos'] == []
        assert state['favorites'] == []
        assert state['hidden'] == []
        undo = state['undo']
        assert undo['id'] == key
        assert not video.exists()
        assert recycled.read_bytes() == b'clip bytes'

        assert client.post('/api/project-index/videos/restore', json={'undo': undo},
                           headers={'Origin': 'https://example.com'}).status_code == 403
        restored = client.post('/api/project-index/videos/restore', json={'undo': undo})
        assert restored.status_code == 200
        restored_state = restored.json()
        assert [row['id'] for row in restored_state['videos']] == [key]
        assert [row['id'] for row in restored_state['favorites']] == [key]
        assert restored_state['hidden'] == [key]
    assert video.read_bytes() == b'clip bytes'
    assert not recycled.exists()


def test_delete_recycles_project_document_but_keeps_its_video(tmp_path, monkeypatch):
    monkeypatch.setattr(projects, 'STORE', tmp_path / 'projects')
    video = tmp_path / 'source.mp4'
    video.write_bytes(b'video data')
    doc = projects.new_document('待删除项目')
    doc['assets'] = [dict(id='a' * 32, path=str(video), name=video.name,
                         fingerprint=projects.fingerprint(video), fps='30',
                         totalFrames=30, width=48, height=32, analysis=None, assignments={})]
    doc = projects.save(doc, 0)
    target = projects.project_path(doc['id'])
    recycled = tmp_path / target.name
    monkeypatch.setattr(projects, '_recycle_project', lambda path: path.replace(recycled))
    app = FastAPI()
    app.include_router(router, prefix='/api')
    endpoint = f'/api/projects/{doc["id"]}'
    with TestClient(app, base_url='http://localhost') as client:
        assert client.delete(endpoint).status_code == 200
        assert client.delete(endpoint).status_code == 200
        assert client.get(endpoint).status_code == 404
        assert not client.get('/api/projects').json()['projects']
        assert client.get('/api/project-index').json()['videos'][0]['path'] == str(video)
        assert client.put(endpoint, json={'document': doc, 'baseRevision': 0}).status_code == 409
        assert json.loads(recycled.read_text('utf-8')) == doc
        recycled.replace(target)
        assert client.put(endpoint, json={'document': doc, 'baseRevision': doc['revision']}).status_code == 200
    assert video.read_bytes() == b'video data'


def test_tail_thumbnail_uses_last_decodable_frame_when_count_is_overstated(tmp_path, monkeypatch):
    monkeypatch.setattr(projects, 'STORE', tmp_path / 'projects')
    video = tmp_path / 'bright-tail.avi'
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*'MJPG'), 30, (48, 32))
    assert writer.isOpened()
    try:
        for color in range(20, 220, 20):
            writer.write(np.full((32, 48, 3), color, dtype=np.uint8))
    finally:
        writer.release()

    project_index.preserve_project_videos({'assets': [
        dict(path=str(video), name=video.name, fingerprint='fixture', fps='30',
             totalFrames=16, width=48, height=32)
    ]})
    app = FastAPI()
    app.include_router(router, prefix='/api')
    endpoint = f'/api/project-index/videos/{project_index.video_id(video)}/cover'
    with TestClient(app) as client:
        exact = client.get(endpoint, params={'frame': 9})
        tail = client.get(endpoint, params={'frame': 15})
        assert exact.status_code == tail.status_code == 200
        assert tail.content == exact.content
        frame = cv2.imdecode(np.frombuffer(tail.content, dtype=np.uint8), cv2.IMREAD_COLOR)
        assert frame.mean() > 180


def test_tail_thumbnail_rechecks_black_seek_but_preserves_real_black():
    class Capture:
        def __init__(self, last):
            self.frames = [20, 40, 60, last]

        def set(self, prop, frame):
            assert prop == cv2.CAP_PROP_POS_FRAMES
            self.index = frame
            self.direct_tail = frame == 3
            return True

        def read(self):
            frame = 0 if self.direct_tail else self.frames[self.index]
            self.index += 1
            return True, np.full((4, 4, 3), frame, dtype=np.uint8)

    assert project_index._thumbnail_frame(Capture(180), 3, True).mean() == 180
    assert project_index._thumbnail_frame(Capture(0), 3, True).mean() == 0
