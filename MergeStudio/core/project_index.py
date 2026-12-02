"""Logical folders and cover frames for the project library."""
import json
import os
import tempfile
from hashlib import sha256
from fractions import Fraction
from threading import Lock
from pathlib import Path
from uuid import uuid4

from filelock import FileLock

from . import project_document as projects


def read():
    path = projects.STORE / 'project-index.json'
    try:
        data = json.loads(path.read_text('utf-8'))
    except FileNotFoundError:
        data = {}
    return {'folders': [], 'locations': {}, 'videos': {}, 'favorites': {}, 'hidden': [], **data}


def _update(change):
    root = projects.STORE
    root.mkdir(parents=True, exist_ok=True)
    path = root / 'project-index.json'
    with FileLock(str(path) + '.lock', timeout=10):
        index = read()
        change(index)
        fd, tmp = tempfile.mkstemp(prefix='.project-index-', dir=root)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as handle:
                json.dump(index, handle, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
        finally:
            Path(tmp).unlink(missing_ok=True)
    return index


def add_folder(name):
    name = name.strip()
    if not name or len(name) > 120:
        raise ValueError('文件夹名称须为 1–120 个字符')

    def change(index):
        if any(folder['name'].casefold() == name.casefold() for folder in index['folders']):
            raise ValueError('已有同名文件夹')
        index['folders'].append({'id': uuid4().hex, 'name': name})

    return _update(change)


def move(project_id, folder_id):
    if not projects.project_path(project_id).is_file():
        raise FileNotFoundError('项目不存在')

    def change(index):
        if folder_id is None:
            index['locations'].pop(project_id, None)
        elif any(folder['id'] == folder_id for folder in index['folders']):
            index['locations'][project_id] = folder_id
        else:
            raise ValueError('目标文件夹不存在')

    return _update(change)


def video_id(path):
    canonical = os.path.normcase(str(Path(path).resolve()))
    return sha256(canonical.encode('utf-8')).hexdigest()


def video_record(asset):
    return {key: asset[key] for key in ('path', 'name', 'fingerprint', 'fps', 'totalFrames', 'width', 'height')}


def catalogue(index):
    videos = dict(index['videos'])
    for path in projects.STORE.glob('*.merge.json'):
        try:
            doc = json.loads(path.read_text('utf-8'))
            for asset in doc.get('assets', []):
                key = video_id(asset['path'])
                videos.setdefault(key, video_record(asset))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    from . import library_directories
    for asset in library_directories.video_records():
        videos.setdefault(video_id(asset['path']), asset)
    return videos


def preserve_project_videos(doc):
    assets = doc.get('assets', [])
    if not assets:
        return

    def change(index):
        for asset in assets:
            index['videos'].setdefault(video_id(asset['path']), video_record(asset))

    _update(change)


def add_video(path, folder_id=None, name=None):
    asset = video_record(projects.probe_asset(path))
    if name:
        asset['name'] = Path(name.replace('\\', '/')).name[:255] or asset['name']
    key = video_id(asset['path'])

    def change(index):
        if folder_id and not any(folder['id'] == folder_id for folder in index['folders']):
            raise ValueError('目标文件夹不存在')
        index['videos'][key] = asset
        if key in index['hidden']:
            index['hidden'] = [item for item in index['hidden'] if item != key]
        if folder_id:
            index['locations'][key] = folder_id

    return key, _update(change)


def favorite(path, start, end, enabled):
    key = video_id(path)
    mark = f'{key}:{start}:{end}' if start is not None else key
    if (start is None) != (end is None):
        raise ValueError('收藏范围不完整')
    asset = None
    if enabled:
        asset = catalogue(read()).get(key)
        if not asset:
            asset = video_record(projects.probe_asset(path))
        if start is not None and not 0 <= start < end <= asset['totalFrames']:
            raise ValueError('收藏范围超出素材')

    def change(index):
        if enabled:
            index['videos'].setdefault(key, asset)
            index['favorites'][mark] = {'videoId': key, 'sourceIn': start, 'sourceOut': end}
        else:
            index['favorites'].pop(mark, None)

    return _update(change)


def set_hidden(path, start, end, hidden):
    key = video_id(path)
    mark = f'{key}:{start}:{end}' if start is not None else key
    if (start is None) != (end is None):
        raise ValueError('隐藏范围不完整')

    def change(index):
        current = [item for item in index.get('hidden', []) if item != mark]
        if hidden:
            current.append(mark)
        index['hidden'] = current

    return _update(change)


def recycle_video(key):
    with projects._lock:
        current_index = read()
        asset = catalogue(current_index).get(key)
        if asset is None:
            raise FileNotFoundError('资源库中没有这个视频')
        target = Path(asset['path']).resolve()
        if projects.STORE.is_dir():
            for path in projects.STORE.glob('*.merge.json'):
                try:
                    doc = json.loads(path.read_text('utf-8'))
                except (OSError, ValueError):
                    continue
                for item in doc.get('assets', []):
                    try:
                        same = Path(item['path']).resolve() == target or video_id(item['path']) == key
                    except (OSError, KeyError, TypeError):
                        same = False
                    if same:
                        raise ValueError('已有项目引用此视频，请先从项目移除或删除项目')
        prefix = key + ':'
        undo = {
            'id': key,
            'asset': dict(asset),
            'folderId': current_index.get('locations', {}).get(key),
            'favorites': {
                mark_id: dict(mark) for mark_id, mark in current_index.get('favorites', {}).items()
                if mark.get('videoId') == key
            },
            'hidden': [
                item for item in current_index.get('hidden', [])
                if item == key or item.startswith(prefix)
            ],
        }
        recycled_file = False
        if target.is_file():
            projects._recycle_project(target)
            recycled_file = True

        def change(index):
            index['videos'].pop(key, None)
            index['locations'].pop(key, None)
            index['favorites'] = {
                mark_id: mark for mark_id, mark in index.get('favorites', {}).items()
                if mark.get('videoId') != key
            }
            index['hidden'] = [
                item for item in index.get('hidden', [])
                if item != key and not item.startswith(prefix)
            ]

        try:
            updated = _update(change)
        except Exception:
            if recycled_file and not target.is_file():
                try:
                    projects._restore_recycled(target)
                except Exception:
                    pass
            raise
        from . import library_directories
        library_directories.forget_video(target)
        return updated, undo


def restore_video(undo):
    if not isinstance(undo, dict) or not isinstance(undo.get('asset'), dict):
        raise ValueError('撤销信息无效')
    asset = dict(undo['asset'])
    raw_path = asset.get('path')
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError('缺少视频路径')
    target = Path(raw_path).resolve()
    if not target.is_file():
        projects._restore_recycled(target)
    if not target.is_file():
        raise FileNotFoundError('无法恢复原视频文件')
    key = video_id(target)
    asset['path'] = str(target)
    folder_id = undo.get('folderId')
    favorites = undo.get('favorites') if isinstance(undo.get('favorites'), dict) else {}
    hidden = undo.get('hidden') if isinstance(undo.get('hidden'), list) else []

    def change(index):
        index['videos'][key] = asset
        if folder_id and any(folder.get('id') == folder_id for folder in index.get('folders', [])):
            index['locations'][key] = folder_id
        for mark_id, mark in favorites.items():
            if isinstance(mark, dict) and mark.get('videoId') == key:
                index['favorites'][mark_id] = mark
        existing_hidden = list(index.get('hidden', []))
        for item in hidden:
            if isinstance(item, str) and item not in existing_hidden:
                existing_hidden.append(item)
        index['hidden'] = existing_hidden

    return _update(change)


def snapshot(index=None):
    index = read() if index is None else index
    return {**index, 'videos': [{'id': key, **asset} for key, asset in catalogue(index).items()],
            'favorites': [{'id': key, **mark} for key, mark in index['favorites'].items()],
            'hidden': list(index.get('hidden', []))}


def video_cover(key, frame):
    index = read()
    asset = index['videos'].get(key) or catalogue(index).get(key)
    if not asset or not 0 <= frame < asset['totalFrames']:
        raise FileNotFoundError('无可用视频缩略图')
    path = Path(asset['path'])
    stat = path.stat()
    jpeg = _thumbnail(str(path), frame, stat.st_mtime_ns, stat.st_size,
                      allow_previous=frame == asset['totalFrames'] - 1)
    if not jpeg:
        raise FileNotFoundError('无可用视频缩略图')
    return jpeg


def summary(doc):
    assets = doc.get('assets', [])
    clips = doc.get('clips', [])
    models = {*doc.get('candidateModelIds', []), doc.get('defaultModel'),
              *(person.get('model') for person in doc.get('people', []))}
    duration = sum(clip.get('durationFrames', 0) for clip in clips) / Fraction(doc.get('settings', {}).get('fps', '30'))
    referenced = {clip.get('assetId') for clip in clips}
    return {'assets': len(assets), 'models': sum(bool(model) for model in models),
            'duration': float(duration), 'hasCover': bool(assets),
            'sourceIds': [video_id(asset['path']) for asset in assets if asset.get('id') in referenced]}


def _thumbnail_frame(capture, frame, allow_previous):
    import cv2

    def seek(position):
        return capture.set(cv2.CAP_PROP_POS_FRAMES, position)

    exact = None
    if not frame or seek(frame):
        ok, image = capture.read()
        if ok and image is not None and image.size:
            if not allow_previous or not frame or image.max() > 3:
                return image
            exact = image
    if not allow_previous or not frame:
        return None

    # Some containers report more frames than the decoder can read at the end.
    # Seek back and decode forward so a failed random seek doesn't leave a blank tile.
    for distance in (4, 16, 64, 128):
        start = max(0, frame - distance)
        if seek(start):
            last = None
            for position in range(start, frame + 1):
                ok, image = capture.read()
                if not ok or image is None or not image.size:
                    break
                last = image
                if position == frame:
                    return last
            if last is not None:
                return exact if exact is not None else last
        if start == 0:
            break
    return exact


_cover_cache = {}
_cover_lock = Lock()


def cover_cache_usage(*, clear=False):
    with _cover_lock:
        count = len(_cover_cache)
        size = sum(len(body) for body in _cover_cache.values() if body is not None)
        if clear:
            _cover_cache.clear()
    return count, size


def _thumbnail(path, frame, mtime_ns, size, allow_previous=False):
    key = (path, frame, mtime_ns, size, allow_previous)
    with _cover_lock:
        if key in _cover_cache:
            cached = _cover_cache.pop(key)
            _cover_cache[key] = cached
            return cached
    jpeg = _encode_thumbnail(path, frame, allow_previous)
    with _cover_lock:
        _cover_cache[key] = jpeg
        if len(_cover_cache) > 48:
            del _cover_cache[next(iter(_cover_cache))]
    return jpeg


def _encode_thumbnail(path, frame, allow_previous):
    import cv2

    capture = cv2.VideoCapture(path)
    try:
        image = _thumbnail_frame(capture, frame, allow_previous)
    finally:
        capture.release()
    if image is None:
        return None
    height, width = image.shape[:2]
    ratio = min(1, 320 / max(height, width))
    if ratio < 1:
        image = cv2.resize(image, (max(1, round(width * ratio)), max(1, round(height * ratio))), interpolation=cv2.INTER_AREA)
    ok, jpeg = cv2.imencode('.jpg', image)
    return jpeg.tobytes() if ok else None


def cover(doc):
    assets = {asset['id']: asset for asset in doc.get('assets', [])}
    candidates = [(assets.get(clip['assetId']), clip.get('sourceIn', 0)) for clip in doc.get('clips', [])]
    candidates.extend((asset, 0) for asset in assets.values())
    seen = set()
    for asset, frame in candidates:
        if not asset or asset['id'] in seen:
            continue
        seen.add(asset['id'])
        path = Path(asset['path'])
        try:
            stat = path.stat()
        except OSError:
            continue
        jpeg = _thumbnail(str(path), frame, stat.st_mtime_ns, stat.st_size)
        if jpeg:
            return jpeg
    raise FileNotFoundError('此项目没有可读取的封面')
