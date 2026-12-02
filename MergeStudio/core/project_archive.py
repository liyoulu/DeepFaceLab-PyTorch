"""Portable folder archives for saved sequence projects."""
from contextlib import ExitStack, closing
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from uuid import uuid4

from . import alignment_corrections, identity_plan, identity_signatures
from . import merge_diagnostics as diag, project_document as projects, repair_store, scan_evidence

MANIFEST = 'project.merge.json'
VERSION = 1


def _read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False).encode('utf-8')


def _sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _member(root, name):
    relative = Path(name)
    if relative.anchor or '..' in relative.parts or ':' in name:
        raise ValueError('工程内的路径无效')
    candidate = (root / relative).resolve(strict=True)
    if not candidate.is_relative_to(root) or not candidate.is_file():
        raise ValueError('工程文件不在归档目录内')
    return candidate


def _snapshot(source, target):
    with closing(sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True)) as existing:
        with closing(sqlite3.connect(target)) as output:
            existing.backup(output)
            output.execute('PRAGMA journal_mode=DELETE')


def _cover(video, target):
    import cv2
    capture = cv2.VideoCapture(str(video))
    try:
        ok, frame = capture.read()
        if not ok:
            return False
        height, width = frame.shape[:2]
        scale = min(1, 480 / max(height, width))
        if scale < 1:
            frame = cv2.resize(frame, (max(1, round(width * scale)), max(1, round(height * scale))),
                               interpolation=cv2.INTER_AREA)
        ok, data = cv2.imencode('.jpg', frame)
        if ok:
            target.write_bytes(data.tobytes())
        return bool(ok)
    finally:
        capture.release()


def pack(project_id, destination, exports=(), *, media_root=None):
    """Publish a complete archive into a new folder beside its staging directory."""
    doc = projects.validate(_read(projects.project_path(project_id)), check_files=True)
    if media_root is not None:
        media_root = Path(media_root).resolve(strict=True)
        if any(not Path(asset['path']).resolve(strict=True).is_relative_to(media_root)
               for asset in doc['assets']):
            raise ValueError('网页归档仅支持本机工作区内的素材')
    destination = Path(destination).resolve()
    if destination.exists() or not destination.parent.is_dir():
        raise ValueError('请选择已有父目录下的新工程文件夹')
    with TemporaryDirectory(prefix='.merge-pack-', dir=destination.parent) as temporary:
        root = Path(temporary) / 'archive'
        for directory in ('dst', 'analysis', 'exports'):
            (root / directory).mkdir(parents=True, exist_ok=True)
        files = {}
        paths = []
        for index, asset in enumerate(doc['assets']):
            video = Path(asset['path'])
            source_id = diag.source_identity(video)
            slot = root / 'analysis' / str(index)
            slot.mkdir()
            extension = video.suffix
            media = root / 'dst' / f'{index}{extension}'
            shutil.copy2(video, media)
            sources = {
                'corrections.json': alignment_corrections.ROOT / (alignment_corrections.source_key(video) + '.json'),
                'repairs.json': repair_store._path(video),
                'scan.sqlite': scan_evidence.path_for(asset['fingerprint']),
            }
            for name, source in sources.items():
                if source.is_file():
                    target = slot / name
                    if target.suffix == '.sqlite':
                        _snapshot(source, target)
                    else:
                        shutil.copy2(source, target)
            if doc.get('config', {}).get('detect_mode') == 'skip_dfl':
                aligned = video.parent / video.stem / 'aligned'
                target = media.parent / media.stem / 'aligned'
                for face in sorted(aligned.glob('*.jpg')):
                    if media_root is not None and not face.resolve(strict=True).is_relative_to(media_root):
                        raise ValueError('对齐文件超出本机工作区')
                    target.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(face, target / face.name)
            if asset.get('identityPlan'):
                token = identity_plan.validate(doc, asset)
                job = diag.job_path(token['jobId'])
                _snapshot(job / 'analysis.sqlite', slot / 'analysis.sqlite')
                shutil.copy2(job / 'job.json', slot / 'job.json')
                identity_plan.validate(doc, asset)
            if diag.source_identity(video) != source_id:
                raise ValueError('归档时源视频发生变化，请重试')
            paths.append(media.relative_to(root).as_posix())
        for asset, relative in zip(doc['assets'], paths):
            asset['path'] = relative
        for index, path in enumerate(exports):
            source = Path(path).resolve(strict=True)
            if not source.is_file():
                raise ValueError('成片必须是文件')
            shutil.copy2(source, root / 'exports' / f'{index + 1}-{source.name}')
        first = doc['assets'][0] if doc['assets'] else None
        cover = 'cover.jpg' if first and _cover(root / first['path'], root / 'cover.jpg') else None
        for path in root.rglob('*'):
            if path.is_file():
                files[path.relative_to(root).as_posix()] = _sha(path)
        (root / MANIFEST).write_bytes(_json(dict(version=VERSION, document=doc, files=files, cover=cover)))
        root.rename(destination)
    return inspect(destination)


def _manifest(path):
    selected = Path(path).resolve(strict=True)
    file = selected / MANIFEST if selected.is_dir() else selected
    root = file.parent
    data = _read(_member(root, file.name))
    if data.get('version') != VERSION or not isinstance(data.get('files'), dict):
        raise ValueError('不支持此工程归档格式')
    return root, data


def inspect(path):
    root, data = _manifest(path)
    cover = data.get('cover')
    document = data['document']
    return dict(name=document['name'], path=str(root), assets=len(document['assets']),
                analyses=sum(bool(asset.get('identityPlan')) for asset in document['assets']),
                hasCover=bool(cover and cover in data['files'] and _member(root, cover)),
                exports=sum(name.startswith('exports/') for name in data['files']))


def cover_path(path):
    root, data = _manifest(path)
    if data.get('cover') != 'cover.jpg' or 'cover.jpg' not in data['files']:
        raise FileNotFoundError('此工程没有预览图')
    return _member(root, 'cover.jpg')


def _install(source, target, rollback):
    if target.exists():
        if _sha(source) != _sha(target):
            raise ValueError('此素材已有不同的本地复核记录')
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open('rb') as src, target.open('xb') as dst:
        rollback.callback(target.unlink, missing_ok=True)
        shutil.copyfileobj(src, dst)


def unpack(path):
    """Register a new local project and recover its analysis under fresh job IDs."""
    root, data = _manifest(path)
    files = data['files']
    for name, expected in files.items():
        if _sha(_member(root, name)) != expected:
            raise ValueError('归档文件已变更：' + name)
    doc = projects.validate(data['document'])
    doc.update(id=uuid4().hex, revision=0)
    versions = None
    warnings = []
    with ExitStack() as rollback:
        for index, asset in enumerate(doc['assets']):
            video = asset['path']
            if not video.startswith('dst/') or video not in files:
                raise ValueError('归档缺少目标视频')
            asset['path'] = str(_member(root, video))
            source_id = diag.source_identity(asset['path'])
            asset['fingerprint'] = projects.fingerprint(asset['path'])
            slot = f'analysis/{index}/'
            key = diag.source_key(asset['path'])
            for name, target in {
                'repairs.json': repair_store._path(asset['path']),
                'corrections.json': alignment_corrections.ROOT / (key + '.json'),
                'scan.sqlite': scan_evidence.path_for(asset['fingerprint']),
            }.items():
                if slot + name in files:
                    _install(_member(root, slot + name), target, rollback)
            token = asset.get('identityPlan')
            if not token:
                continue
            if not {slot + 'job.json', slot + 'analysis.sqlite'} <= files.keys():
                raise ValueError('归档缺少分析文件')
            meta = _read(_member(root, slot + 'job.json'))
            settings = meta['settings']
            stored = settings.get('analysis_signature') or settings.get('identity_signature')
            if (meta.get('id') != token.get('jobId') or meta.get('status') != 'complete' or
                    token.get('version') != identity_plan.VERSION or not stored or
                    (token.get('analysisSignature') or token.get('signature')) != stored):
                raise ValueError('归档的分析记录与项目引用不一致')
            if versions is None:
                versions = identity_signatures.detector_versions(doc)
            if versions != settings.get('model_versions'):
                asset.pop('identityPlan')
                warnings.append(asset['name'] + ' 的检测或特征模型版本不同，需重新分析')
                continue
            signature = identity_signatures.analysis(doc, asset, versions=versions)
            job_id = uuid4().hex
            job = diag.job_path(job_id)
            job.mkdir(parents=True)
            rollback.callback(job.rmdir)
            _install(_member(root, slot + 'analysis.sqlite'), job / 'analysis.sqlite', rollback)
            settings.update(source=source_id, video_path=asset['path'],
                            analysis_signature=signature, identity_signature=signature)
            meta.update(id=job_id, identity=source_id)
            metadata = job / 'job.json'
            rollback.callback(metadata.unlink, missing_ok=True)
            metadata.write_bytes(_json(meta))
            token.update(jobId=job_id, analysisSignature=signature, signature=signature)
            identity_plan.validate(doc, asset)
        doc = projects.save(doc, 0)
        rollback.pop_all()
    return dict(document=doc, changedAssets=[], warnings=warnings)
