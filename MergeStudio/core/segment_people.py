"""Per-segment people policy. Missing mode retains legacy projects' policy."""
from collections import Counter
from contextlib import closing
import json
import sqlite3


def mode_at(rows, frame):
    modes = {r.get('person_mode') for r in rows or []
             if r['start'] <= frame <= r['end']}
    return next((m for m in ('multi', 'unknown', 'single') if m in modes), None)


def validate_export(rows, references, mapping, default_model):
    modes = {r.get('person_mode') for r in rows or [] if r.get('mode') != 'original'}
    if modes & {'multi', 'unknown'} and (not references or not mapping):
        raise ValueError('多人或待确认片段需要人物参考与模型绑定；请先设置“人物与模型”或手动确认片段为单人')
    if 'single' in modes and not default_model:
        raise ValueError('单人片段需要选择当前换脸模型')


def apply_single(database, model):
    """Only an actually solitary valid face may use the current model."""
    with closing(sqlite3.connect(str(database))) as conn:
        conn.execute('CREATE TABLE IF NOT EXISTS identity_evidence(frame_idx INTEGER,face_idx INTEGER,payload TEXT,PRIMARY KEY(frame_idx,face_idx))')
        rows = conn.execute('SELECT frame_idx,face_idx FROM face_data').fetchall()
        counts = Counter(frame for frame, _ in rows)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        detections = dict(conn.execute('SELECT frame_idx,payload FROM detection_evidence')) if 'detection_evidence' in tables else {}
        for frame, face in rows:
            previous = conn.execute('SELECT payload FROM identity_evidence WHERE frame_idx=? AND face_idx=?',(frame,face)).fetchone()
            evidence = json.loads(previous[0]) if previous else {}
            if evidence.get('assignment_source') == 'manual':
                continue
            raw = json.loads(detections[frame]) if frame in detections else {}
            accepted = counts[frame] == 1 and raw.get('raw_detections', 1) == 1 and not raw.get('error')
            evidence.update(status='matched' if accepted else 'identity_ambiguous',
                            model=model if accepted else '', person_id='',
                            assignment_source='segment_single', person_mode='single')
            conn.execute('UPDATE face_data SET model=?,face_id=? WHERE frame_idx=? AND face_idx=?',
                         (evidence['model'],'',frame,face))
            conn.execute('INSERT OR REPLACE INTO identity_evidence VALUES(?,?,?)',(frame,face,json.dumps(evidence)))
        conn.commit()
