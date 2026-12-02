"""资源管理器定位接口的路径、来源和错误处理测试。"""
import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(monkeypatch, tmp_path):
    from MergeStudio.api import routes_reveal as rr
    from MergeStudio.api.server import create_app

    # workspace root 指到 tmp
    monkeypatch.setattr(rr, "_workspace_root", lambda: tmp_path)

    opened = []
    monkeypatch.setattr("tools.faceid_browser.reveal_file_in_explorer", opened.append)

    app = create_app()
    with TestClient(app, base_url='http://127.0.0.1:8002') as c:
        c._opened = opened
        c._tmp = tmp_path
        yield c


def test_reveal_inside_workspace_ok(client):
    f = client._tmp / "result.mp4"
    f.write_bytes(b"x")
    r = client.post("/api/export/reveal", json={"path": str(f)})
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert client._opened == [str(f.resolve())]


def test_reveal_outside_workspace_rejected(client):
    r = client.post("/api/export/reveal", json={"path": r"C:\Windows\explorer.exe"})
    assert r.status_code == 200
    assert r.json()["status"] == "error"
    assert not client._opened


def test_reveal_missing_file_rejected(client):
    r = client.post("/api/export/reveal", json={"path": str(client._tmp / "nope.mp4")})
    assert r.json()["status"] == "error"
    assert not client._opened


def test_reveal_indexed_video_by_id(client, monkeypatch):
    import json
    from MergeStudio.core import project_document as projects, project_index

    root = client._tmp / 'projects'
    root.mkdir()
    monkeypatch.setattr(projects, 'STORE', root)
    video = client._tmp / 'external video.mp4'
    video.write_bytes(b'video')
    doc = projects.new_document('示例')
    doc['assets'] = [dict(path=str(video), name=video.name, fingerprint='fixture',
                          fps='30', totalFrames=30, width=48, height=32)]
    target = projects.project_path(doc['id'])
    target.write_text(json.dumps(doc), encoding='utf-8')
    video_endpoint = f'/api/project-index/videos/{project_index.video_id(video)}/reveal'

    assert client.post(video_endpoint, headers={'Origin': 'https://example.com'}).status_code == 403
    assert client.post(f'/api/projects/{doc["id"]}/reveal').status_code in (404, 405)
    assert client.post('/api/project-index/videos/unknown/reveal', json={'path': str(video)}).status_code == 404
    assert not client._opened
    assert client.post(video_endpoint).json() == {'status': 'ok'}
    assert client._opened == [str(video.resolve())]

    def unavailable(path):
        raise OSError('shell unavailable')

    monkeypatch.setattr("tools.faceid_browser.reveal_file_in_explorer", unavailable)
    assert client.post(video_endpoint).status_code == 500
    video.unlink()
    assert client.post(video_endpoint).status_code == 404
    assert len(client._opened) == 1
