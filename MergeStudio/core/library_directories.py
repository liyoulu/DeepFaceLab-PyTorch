"""Configured source folders and automatically refreshed, read-only discovery."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import RLock
import json
import os
from subprocess import SubprocessError
import tempfile
import time

from filelock import FileLock


SETTINGS = Path(__file__).resolve().parents[1] / 'workspace' / 'library-directories.json'
VIDEO_EXTS = {'.mp4', '.avi', '.mov', '.mkv', '.webm', '.m4v'}
REFRESH_SECONDS = 60
_lock = RLock()
_workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix='library-scan')
_scans = {}
_video_cache = {}


def _identity(path):
    return os.path.normcase(os.path.abspath(path))


def read(model_roots=()):
    try:
        data = json.loads(SETTINGS.read_text('utf-8'))
    except FileNotFoundError:
        data = {}
    return {**data, 'models':data.get('models', [{'path':str(p), 'enabled':True} for p in model_roots]),
            'videos':data.get('videos', []), 'revision':data.get('revision', 0)}


def enabled_models(defaults):
    return tuple(Path(row['path']) for row in read(defaults)['models'] if row['enabled'])


def previous_model_roots(defaults):
    settings = read(defaults)
    return tuple(Path(path) for path in settings.get('knownModelRoots', []))


def save(kind, rows, revision, defaults):
    if kind not in {'models', 'videos'} or len(rows) > 32:
        raise ValueError('每类最多支持 32 个目录')
    normalized = []
    seen = set()
    for row in rows:
        path = Path(row.path.strip())
        if not path.is_absolute() or '\x00' in row.path:
            raise ValueError('请输入本机绝对路径或网络共享路径')
        key = _identity(path)
        if key in seen:
            raise ValueError('这个目录已经添加')
        seen.add(key)
        normalized.append({'path':os.path.normpath(str(path)), 'enabled':row.enabled})
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(SETTINGS) + '.lock', timeout=10):
        settings = read(defaults)
        if settings['revision'] != revision:
            return False
        previously_enabled = {_identity(row['path']) for row in settings[kind] if row['enabled']}
        if kind == 'models':
            prior = settings.get('knownModelRoots', [])
            settings['knownModelRoots'] = list(dict.fromkeys([*prior, *(row['path'] for row in settings['models'])]))
        settings[kind] = normalized
        settings['revision'] += 1
        fd, temporary = tempfile.mkstemp(prefix='.library-directories-', dir=SETTINGS.parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as file:
                json.dump(settings, file, ensure_ascii=False)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, SETTINGS)
        finally:
            Path(temporary).unlink(missing_ok=True)
    refresh_changed(kind, [row for row in normalized if _identity(row['path']) not in previously_enabled])
    return True


def _video_record(path, stat, known):
    from . import project_document as projects
    signature = (stat.st_size, stat.st_mtime_ns)
    prior = known.get(path)
    if prior and prior[0] == signature:
        return prior
    asset = projects.probe_asset(path, include_content_hash=False)
    return signature, {key:asset[key] for key in ('path','name','fingerprint','fps','totalFrames','width','height')}


def _scan(kind, path):
    root = Path(path)
    count = 0
    videos = {}
    failures = 0
    state = 'ready'
    with _lock:
        known = _video_cache.get(path, {})

    def failed(_error):
        nonlocal failures
        failures += 1

    try:
        if not root.is_dir():
            state = 'missing'
        else:
            extensions = {'.dfm'} if kind == 'models' else VIDEO_EXTS
            for parent, folders, files in os.walk(root, onerror=failed, followlinks=False):
                folders[:] = [name for name in folders if not (Path(parent) / name).is_junction()]
                for name in files:
                    file = Path(parent) / name
                    if file.suffix.lower() not in extensions:
                        continue
                    try:
                        file = file.resolve(strict=True)
                        if kind == 'videos':
                            videos[file] = _video_record(file, file.stat(), known)
                        elif not file.is_file():
                            continue
                        count += 1
                    except (OSError, RuntimeError, ValueError, KeyError, SubprocessError):
                        failed(None)
            if failures:
                state = 'partial' if count else 'error'
    except OSError:
        state = 'partial' if count else 'error'
    finally:
        with _lock:
            if kind == 'videos':
                _video_cache[path] = videos
            _scans[kind, path] = {'status':state, 'count':count if state != 'missing' else None, 'finished':time.monotonic()}


def _status(kind, row):
    if not row['enabled']:
        return {**row, 'status':'off', 'count':None}
    key = (kind, row['path'])
    with _lock:
        state = _scans.get(key)
        if not state or state['status'] != 'scan' and time.monotonic() - state['finished'] >= REFRESH_SECONDS:
            state = _scans[key] = {'status':'scan', 'count':state['count'] if state else None}
            _workers.submit(_scan, *key)
        return {**row, 'status':state['status'], 'count':state['count'], 'scan':state.get('finished')}


def status(defaults):
    settings = read(defaults)
    return {kind:[_status(kind, row) for row in settings[kind]] for kind in ('models','videos')} | {'revision':settings['revision']}


def refresh_changed(kind, rows):
    with _lock:
        for row in rows:
            key = (kind, row['path'])
            if row['enabled'] and _scans.get(key, {}).get('status') != 'scan':
                _scans.pop(key, None)


def video_records():
    rows = [row for row in read()['videos'] if row['enabled']]
    for row in rows:
        _status('videos', row)
    with _lock:
        return [asset for row in rows for _,asset in _video_cache.get(row['path'], {}).values()]


def forget_video(path):
    with _lock:
        for files in _video_cache.values():
            files.pop(Path(path), None)
