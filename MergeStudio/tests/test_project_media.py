import json
from pathlib import Path

import pytest

from MergeStudio.core import project_document as projects, project_media


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setattr(projects, 'STORE', tmp_path / 'projects')
    path = tmp_path / '测试源.mp4'
    path.write_bytes(b'video fixture')

    def probe(path):
        path = Path(path).resolve(strict=True)
        return dict(path=str(path), name=path.name, fingerprint=projects.fingerprint(path))

    monkeypatch.setattr(projects, 'probe_asset', probe)
    return path


def record(project_id, asset):
    path = projects.project_path(project_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'assets': [asset]}), 'utf-8')


def finish(project_id, move):
    project_media.finish_move(project_id, move['source'], move['sourceFingerprint'],
                              move['destination'], move['ticket'])


def test_reference_and_copy_keep_source(source):
    project_id = '1' * 32
    reference = project_media.import_path(source, project_id, 'reference')['asset']
    assert Path(reference['path']) == source
    assert not projects.STORE.exists()
    copied = project_media.import_path(source, project_id, 'copy')['asset']
    target = Path(copied['path'])
    assert project_media.media_folder(project_id) in target.parents
    assert target.name == source.name
    assert target.read_bytes() == source.read_bytes()
    assert copied['fingerprint'] == projects.fingerprint(target)


def test_move_requires_saved_copy_and_refuses_shared_source(source):
    project_id = '1' * 32
    staged = project_media.import_path(source, project_id, 'move')
    assert source.is_file()
    with pytest.raises(FileNotFoundError):
        finish(project_id, staged['move'])
    assert source.is_file()
    record(project_id, staged['asset'])
    other_id = '2' * 32
    record(other_id, {'path': str(source)})
    with pytest.raises(ValueError, match='已有项目引用'):
        finish(project_id, staged['move'])
    assert source.is_file()
    record(other_id, staged['asset'])
    finish(project_id, staged['move'])
    assert not source.exists()
    assert Path(staged['asset']['path']).read_bytes() == b'video fixture'


def test_move_to_workspace_with_fallback_and_project_dir(source, monkeypatch):
    project_id = '3' * 32
    monkeypatch.setattr(project_media, 'find_fastcopy', lambda: None)
    other_id = '4' * 32
    record(other_id, {'path': str(source)})
    with pytest.raises(ValueError, match='已有项目引用'):
        project_media.move_to_workspace(source, project_id=project_id)
    assert source.is_file()
    projects.project_path(other_id).unlink()

    moved = project_media.move_to_workspace(source, project_id=project_id)
    assert not source.exists()
    assert project_media.media_folder(project_id) in moved.parents
    assert moved.read_bytes() == b'video fixture'
    # 已在工作区目录内再次移动应保持原位不报错
    assert project_media.move_to_workspace(moved, project_id=project_id) == moved


def test_move_to_workspace_into_library_inbox(source):
    moved = project_media.move_to_workspace(source)
    assert not source.exists()
    assert project_media.library_media_folder() in moved.parents
    assert moved.read_bytes() == b'video fixture'


def test_move_to_workspace_fcp_timeout_preserves_source(source, monkeypatch):
    import subprocess
    monkeypatch.setattr(project_media, 'find_fastcopy', lambda: 'fcp.exe')

    def fake_run(cmd, **kwargs):
        assert '/cmd=force_copy' in cmd
        assert kwargs.get('timeout', 0) > 0
        raise subprocess.TimeoutExpired(cmd, kwargs['timeout'])

    monkeypatch.setattr(project_media.subprocess, 'run', fake_run)
    with pytest.raises(RuntimeError, match='超时'):
        project_media.move_to_workspace(source)
    assert source.is_file()
    assert source.read_bytes() == b'video fixture'


