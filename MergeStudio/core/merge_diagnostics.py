"""Persistent per-stage evidence. A missing assignment is never a missing face."""
from contextlib import closing
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
import uuid

ROOT = Path(__file__).resolve().parents[2] / 'workspace' / 'merge_diagnostics'
VERSION = 1
LABELS = {'not_detected': '未检出', 'alignment_failed': '对齐失败',
          'identity_unmatched': '身份未匹配', 'identity_ambiguous': '身份歧义',
          'processing_failed': '处理失败', 'matched': '已分配模型',
          'composited': '已合成', 'original': '已忽略', 'original_person': '已忽略人物',
          'manual_ignored': '已忽略误检'}


_HASH_CHUNK = 1024 * 1024  # 1 MiB per sample window


@lru_cache(maxsize=512)
def _fast_content_hash(path_str, size, mtime_ns):
    """Fast content fingerprint: file size + head/middle/tail 1 MiB SHA-256."""
    hasher = hashlib.sha256()
    hasher.update(f'v1:{size}:'.encode('ascii'))
    with open(path_str, 'rb') as handle:
        if size <= _HASH_CHUNK * 3:
            while True:
                chunk = handle.read(_HASH_CHUNK)
                if not chunk:
                    break
                hasher.update(chunk)
        else:
            for offset in (0, (size - _HASH_CHUNK) // 2, size - _HASH_CHUNK):
                handle.seek(offset)
                hasher.update(handle.read(_HASH_CHUNK))
    return hasher.hexdigest()


def content_hash(video):
    path = os.path.normcase(os.path.abspath(video))
    stat = Path(path).stat()
    return _fast_content_hash(path, stat.st_size, stat.st_mtime_ns)


def source_content_identity(video):
    path = os.path.normcase(os.path.abspath(video))
    stat = Path(path).stat()
    return [stat.st_size, _fast_content_hash(path, stat.st_size, stat.st_mtime_ns)]


def source_identity(video):
    path = os.path.normcase(os.path.abspath(video))
    stat = Path(path).stat()
    return [path, stat.st_size, stat.st_mtime_ns]


def source_key(video):
    return content_hash(video)


def matches_source(meta, video):
    """Check whether *video* matches *meta* (by content hash when available, else exact identity)."""
    content_id = meta.get('content_identity')
    if content_id is not None:
        return source_content_identity(video) == content_id
    return meta.get('identity') == source_identity(video)


def dump(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.' + uuid.uuid4().hex + '.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False), encoding='utf8')
    for _ in range(20):
        try:
            temp.replace(path)
            return
        except PermissionError:
            # Windows：读取方还开着旧文件，等它读完再原子替换。
            time.sleep(.02)
    temp.replace(path)


def job_path(job_id):
    if len(job_id) != 32 or any(c not in '0123456789abcdef' for c in job_id):
        raise ValueError('无效诊断任务')
    return ROOT / job_id


def create_job(video, settings=None):
    jid = uuid.uuid4().hex
    path = job_path(jid)
    path.mkdir(parents=True)
    config = settings or {}
    config_version = hashlib.sha256(json.dumps(config,sort_keys=True).encode()).hexdigest()[:20]
    content_id = source_content_identity(video)
    meta = dict(id=jid, version=VERSION, config_version=config_version, identity=source_identity(video),
                content_hash=content_id[1], content_identity=content_id,
                status='running', created=time.time(), done=0, total=0, error='', settings=config)
    dump(path/'job.json', meta)
    with closing(sqlite3.connect(path/'analysis.sqlite')) as conn:
        conn.execute('CREATE TABLE records(frame_idx INTEGER PRIMARY KEY,payload TEXT NOT NULL)')
        conn.commit()
    return meta


def read_job(jid):
    path = job_path(jid)/'job.json'
    last=None
    for _ in range(20):
        try:
            return json.loads(path.read_text(encoding='utf8'))
        except PermissionError as error:
            # Windows：update_job 正在原子替换，短暂重试（轮询端常见）。
            last=error;time.sleep(.02)
    raise last


def update_job(jid, **changes):
    meta = read_job(jid)
    meta.update(changes)
    dump(job_path(jid)/'job.json', meta)
    return meta


def ensure_vectors_index(conn):
    """identity_vectors 建表时没有主键：缺索引时对它的 JOIN 是逐脸全表扫描，
    而每行是 ~7KB 的 JSON 特征串——恢复阶段与导出建库的耗时大头都在这。
    旧分析库没有这个索引，消费方在跑 JOIN 前幂等补建（表不存在时跳过）。"""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='identity_vectors'").fetchone():
        return
    conn.execute('CREATE INDEX IF NOT EXISTS ix_identity_vectors_frame ON identity_vectors(frame_idx, face_idx)')
    conn.commit()


def save_record(jid, frame, record):
    save_records(jid,[dict(record,frame_idx=int(frame))])


def save_records(jid, rows):
    with closing(sqlite3.connect(job_path(jid)/'analysis.sqlite', timeout=30)) as conn:
        conn.executemany('INSERT OR REPLACE INTO records VALUES(?,?)',
                         [(int(row['frame_idx']),json.dumps(row,ensure_ascii=False)) for row in rows])
        conn.commit()


def records(jid, start=None, end=None):
    with closing(sqlite3.connect(job_path(jid)/'analysis.sqlite', timeout=30)) as conn:
        rows = conn.execute('SELECT payload FROM records WHERE frame_idx>=? AND frame_idx<=? ORDER BY frame_idx',
                            (0 if start is None else start, 2**63-1 if end is None else end)).fetchall()
    return [json.loads(row[0]) for row in rows]


def iter_records(jid):
    """Bounded records for full-source processing, without loading the movie into RAM."""
    with closing(sqlite3.connect(job_path(jid)/'analysis.sqlite',timeout=30)) as conn:
        cursor=conn.execute('SELECT payload FROM records ORDER BY frame_idx')
        while True:
            rows=cursor.fetchmany(64)
            if not rows: break
            for row in rows: yield json.loads(row[0])


def frame_score(record):
    """这一帧里最低的身份分数；没算过就返回 None。

    分数已经在诊断时写进记录（identity_policy.identify 返回 score，
    analysis_jobs 把 faces=results 一起存），这里只是把它取出来用。
    """
    def usable(value):
        return isinstance(value, (int, float)) and value == value      # 排除 NaN

    faces = record.get('faces') or []
    scores = [float(f['score']) for f in faces
              if isinstance(f, dict) and usable(f.get('score'))]
    if scores:
        return min(scores)
    if usable(record.get('score')):
        return float(record['score'])
    return None


def intervals(jid, reason=None, start=None, end=None):
    out = []
    for record in records(jid, start, end):
        code, frame = record['status'], record['frame_idx']
        if reason and code != reason:
            continue
        score = frame_score(record)
        if out and out[-1]['status'] == code and out[-1]['end'] + 1 == frame:
            out[-1]['end'] = frame
            # 段级分数取最低：能不能救回这一段，看最差的那一帧
            values = [v for v in (out[-1].get('score'), score) if v is not None]
            out[-1]['score'] = min(values) if values else None
        else:
            out.append({'start': frame, 'end': frame, 'status': code,
                        'label': LABELS[code], 'score': score})
    return out


class DetectorEvidence:
    def __init__(self, detector):
        self.detector, self.count, self.passes = detector, 0, 0

    def __getattr__(self, name):
        value = getattr(self.detector, name)
        if name not in ('extract', 'extract_with_kps'):
            return value
        def call(*args, **kwargs):
            result = value(*args, **kwargs)
            boxes = result if name == 'extract_with_kps' else (result[0] if result and isinstance(result[0], list) else result)
            self.count += len(boxes or [])
            self.passes += 1
            return result
        return call


def detect_evidence(detector, landmarker, image, **options):
    from .detector.pipeline import detect_and_align
    from .detector.plausibility import GatedDetector
    # 几何门槛套在证据计数之内：纹理误检框进不了标点器，候选全被挡的帧
    # 按真实语义记 not_detected（raw_detections=0），不再以 alignment_failed 计数。
    trace = DetectorEvidence(GatedDetector(detector))
    try:
        faces = detect_and_align(trace, landmarker, image, **options)
        valid = sum(f.get('alignment_quality', {}).get('ok', True) for f in faces)
        status = 'not_detected' if trace.count == 0 else 'alignment_failed' if valid == 0 else 'matched'
        return faces, {'status': status, 'detection_status':status,'raw_detections': trace.count,
                       'detection_passes': trace.passes, 'valid_alignments': valid, 'error': ''}
    except Exception as error:
        return [], {'status': 'processing_failed', 'detection_status':'processing_failed','raw_detections': trace.count,
                    'valid_alignments': 0, 'error': f'{type(error).__name__}: {error}'}


def frame_status(evidence, faces):
    if evidence['status'] in ('processing_failed', 'not_detected', 'alignment_failed','original','manual_ignored'):
        return evidence['status']
    statuses = {f.get('status', 'alignment_failed') for f in faces}
    for code in ('processing_failed', 'identity_ambiguous', 'identity_unmatched', 'alignment_failed', 'matched', 'original_person','manual_ignored'):
        if code in statuses:
            return code
    return 'alignment_failed'


def known_face_frames(video):
    try:
        identity = source_identity(video)
    except OSError:
        return set()
    known = set()
    if not ROOT.exists():
        return known
    for path in ROOT.glob('*/job.json'):
        try:
            meta = json.loads(path.read_text('utf8'))
            if meta.get('identity') != identity:
                continue
            with closing(sqlite3.connect(path.parent/'analysis.sqlite',timeout=5)) as conn:
                known.update(row[0] for row in conn.execute("SELECT frame_idx FROM records WHERE "
                    "coalesce(json_extract(payload,'$.raw_detections'),0)>0 OR coalesce(json_extract(payload,'$.valid_alignments'),0)>0"))
        except (OSError,ValueError,sqlite3.Error):
            continue
    return known
