"""Media owned by a project, with a two-step move after its document is saved."""
import hashlib
import hmac
import json
import os
import secrets
import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

from . import merge_diagnostics as diag, project_document as projects


_move_key = secrets.token_bytes(32)


def find_fastcopy():
    for candidate in ('fcp', 'fcp.exe'):
        found = shutil.which(candidate)
        if found:
            return found
    for fallback in (
        Path.home() / 'FastCopy' / 'fcp.exe',
        Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'FastCopy' / 'fcp.exe',
    ):
        if fallback.is_file():
            return str(fallback)
    return None


def library_media_folder(project_id=None, folder_id=None):
    if project_id:
        return media_folder(project_id)
    bucket = 'inbox'
    if folder_id:
        if len(folder_id) != 32 or any(c not in '0123456789abcdef' for c in folder_id):
            raise ValueError('文件夹 ID 无效')
        bucket = folder_id
    root = projects.STORE.parent.resolve()
    folder = (root / 'library_media' / bucket).resolve()
    if root not in folder.parents:
        raise ValueError('工作区素材目录位置无效')
    return folder


def _copy_file_with_fcp(source: Path, destination_dir: Path, timeout: int = 600):
    fcp = find_fastcopy()
    if not fcp:
        return False
    kwargs = {'capture_output': True, 'text': True, 'timeout': timeout}
    if os.name == 'nt':
        kwargs['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    try:
        result = subprocess.run(
            [
                fcp,
                '/cmd=force_copy',
                '/verify',
                '/auto_close',
                '/force_close',
                '/no_ui',
                str(source),
                '/to=' + str(destination_dir) + os.sep,
            ],
            **kwargs,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError('FastCopy 复制超时，原文件已保留') from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or '').strip()
        raise RuntimeError('FastCopy 复制失败' + (f'：{detail}' if detail else ''))
    return True


def move_to_workspace(path, project_id=None, folder_id=None):
    """Copy+verify *path* into workspace via FastCopy (or shutil), then atomically unlink source under lock."""
    source = Path(path).resolve()
    if not source.is_file():
        raise ValueError('素材不存在：' + str(source))
    if Path(path).absolute() != source:
        raise ValueError('请用视频的实际路径移动文件，或选择引用原文件')
    folder = library_media_folder(project_id=project_id, folder_id=folder_id)
    if folder in source.parents or projects.STORE.resolve() in source.parents:
        return source
    with projects._lock:
        _check_shared(source)
    if (projects.STORE.parent / 'project-archives').resolve() in source.parents:
        raise ValueError('请引用或复制归档中的视频，以保留归档完整性')
    expected_size = source.stat().st_size
    expected_hash = diag.content_hash(source)
    slot = folder / uuid4().hex
    slot.mkdir(parents=True, exist_ok=True)
    target = slot / source.name
    try:
        used_fcp = _copy_file_with_fcp(source, slot)
        if not used_fcp:
            shutil.copy2(source, target)
        if not target.is_file() or target.stat().st_size != expected_size or diag.content_hash(target) != expected_hash:
            raise ValueError('移动校验失败，已中止操作')
        with projects._lock:
            _check_shared(source)
            if not source.exists():
                raise ValueError('移动期间原文件已消失，请手动检查')
            if source.stat().st_size != expected_size or diag.content_hash(source) != expected_hash:
                raise ValueError('移动期间原文件已变化，原文件已保留')
            source.unlink()
    except Exception:
        if target.exists() and source.exists():
            target.unlink(missing_ok=True)
        try:
            slot.rmdir()
        except OSError:
            pass
        raise
    return target


def media_folder(project_id):
    target = projects.project_path(project_id)
    root = target.parent.resolve()
    folder = root / project_id / 'media'
    if folder.resolve() != folder:
        raise ValueError('项目素材目录位置无效')
    return folder


def _ticket(project_id, source, fingerprint, destination):
    payload = json.dumps([project_id, str(source), fingerprint, str(destination)]).encode()
    return hmac.new(_move_key, payload, hashlib.sha256).hexdigest()


def _check_shared(source):
    for path in projects.STORE.glob('*.merge.json'):
        doc = json.loads(path.read_text('utf-8'))
        if any(Path(asset['path']).resolve() == source for asset in doc['assets']):
            raise ValueError('已有项目引用此视频，请选择引用或复制')


def import_path(path, project_id, mode):
    asset = projects.probe_asset(path)
    if mode == 'reference':
        return {'asset': asset}
    folder = media_folder(project_id)
    source = Path(asset['path'])
    if folder in source.parents:
        return {'asset': asset}
    if mode == 'move':
        if Path(path).absolute() != source:
            raise ValueError('请用视频的实际路径移动文件，或选择复制')
        _check_shared(source)
        if (projects.STORE.parent / 'project-archives').resolve() in source.parents:
            raise ValueError('请复制归档中的视频，以保留归档完整性')
    slot = folder / uuid4().hex
    slot.mkdir(parents=True)
    target = slot / source.name
    fingerprint = asset['fingerprint']
    try:
        shutil.copy2(source, target)
        if projects.fingerprint(source) != fingerprint or target.stat().st_size != source.stat().st_size:
            raise ValueError('复制期间原文件发生变化，请重试')
        asset.update(path=str(target), fingerprint=projects.fingerprint(target))
    except (OSError, ValueError):
        target.unlink(missing_ok=True)
        slot.rmdir()
        raise
    result = {'asset': asset}
    if mode == 'move':
        result['move'] = dict(source=str(source), sourceFingerprint=fingerprint,
                              destination=str(target), ticket=_ticket(project_id, source, fingerprint, target))
    return result


def finish_move(project_id, source, fingerprint, destination, ticket):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if not hmac.compare_digest(ticket, _ticket(project_id, source, fingerprint, destination)):
        raise ValueError('无法确认本次移动，请保留原文件')
    with projects._lock:
        doc = json.loads(projects.project_path(project_id).read_text('utf-8'))
        if (media_folder(project_id) not in destination.parents or
                not any(Path(asset['path']) == destination and asset['fingerprint'] == projects.fingerprint(destination)
                        for asset in doc['assets'])):
            raise ValueError('项目尚未保存有效副本，原文件已保留')
        if not source.exists():
            return
        _check_shared(source)
        if projects.fingerprint(source) != fingerprint:
            raise ValueError('原文件已变化，请手动检查')
        source.unlink()
