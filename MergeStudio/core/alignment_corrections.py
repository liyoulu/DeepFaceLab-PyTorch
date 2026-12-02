"""Source-scoped, persistent landmark overrides shared by preview and export."""
import hashlib
import json
import os
import threading
from pathlib import Path
from contextlib import closing
import numpy as np
from .detector.alignment import FACE_TYPES
from .detector.pipeline import box_from_landmarks
from facelib.LandmarksProcessor import get_transform_mat

ROOT = Path(__file__).resolve().parents[1] / 'workspace' / 'alignment_corrections'
LOCK = threading.RLock()


def source_key(video):
    from . import merge_diagnostics as diag
    return diag.source_key(video)


def read(video):
    try:
        path = ROOT / (source_key(video)+'.json')
    except OSError:
        return {}
    with LOCK:
        if not path.exists(): return {}
        return json.loads(path.read_text(encoding='utf8')).get('frames', {})


def save(video, updates, remove=None):
    key = source_key(video)
    with LOCK:
        frames = read(video)
        if remove is not None:
            for idx in remove: frames.pop(str(idx), None)
        for idx, rows in updates.items():
            frames[str(idx)] = rows
        ROOT.mkdir(parents=True, exist_ok=True)
        path = ROOT / (key+'.json')
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps({'source':os.path.abspath(video),'frames':frames},ensure_ascii=False),encoding='utf8')
        tmp.replace(path)


def face_from_points(points, face_type='whole_face', source='manual'):
    pts = np.asarray(points,np.float32)
    if pts.shape != (68,2) or not np.isfinite(pts).all():
        raise ValueError('需要有限的 68 个二维标记点')
    if min(np.ptp(pts,axis=0)) < 2:
        raise ValueError('标记点范围过小')
    face_type = face_type if face_type in FACE_TYPES else 'whole_face'
    return {'face_rect':tuple(int(v) for v in box_from_landmarks(pts)),
            'landmarks':pts, 'transform_mat':get_transform_mat(pts,256,FACE_TYPES[face_type]),
            'out_size':256,'face_type':face_type,'face_type_enum':FACE_TYPES[face_type],
            '_correction':source,'alignment_quality':{'ok':True,'source':source,'reasons':[]}}


def propagated_target(row, faces):
    """Locate propagated geometry independently of detector list ordering.

    Return (index, safe). None/safe means a missing detection may be appended;
    None/unsafe means competing/nearby faces prevent a reliable association.
    """
    points = np.asarray(row.get('reference_landmarks', row['landmarks']), np.float32)
    if points.shape != (68, 2) or not np.isfinite(points).all():
        return None, False
    iod = max(4., float(np.linalg.norm(points[36:42].mean(0)-points[42:48].mean(0))))
    ranked, nearby = [], False
    for i, face in enumerate(faces):
        other = np.asarray(face['landmarks'], np.float32)
        if other.shape != points.shape or not np.isfinite(other).all():
            continue
        center = float(np.linalg.norm(other.mean(0)-points.mean(0))) / iod
        nearby |= center < 2.
        error = float(np.median(np.linalg.norm(other-points, axis=1))) / iod
        if center < 1. and error < .45:
            ranked.append((error, i))
    ranked.sort()
    if not ranked:
        return None, not nearby
    if len(ranked) > 1 and ranked[1][0]-ranked[0][0] < .1:
        return None, False
    return ranked[0][1], True


def apply(faces, rows, face_type='whole_face'):
    """Replace only the requested face; preserve other identities in the frame."""
    result = list(faces)
    for row in rows:
        corrected = face_from_points(row['landmarks'], face_type, row.get('source','manual'))
        corrected['_correction_anchor'] = row.get('anchor')
        idx = int(row.get('face_idx',0))
        if row.get('source') == 'propagated':
            idx, safe = propagated_target(row, result)
            if not safe:
                continue
            if idx is None:
                idx = len(result)
        if 0 <= idx < len(result): result[idx] = corrected
        elif idx == len(result): result.append(corrected)
    return result


def apply_to_export_db(video, db_path, zero_based, allowed_frames=None):
    """FFmpeg frames start at 1, preview and DFL frames start at 0."""
    import sqlite3
    rows = read(video)
    if not rows: return 0
    applied = 0
    with closing(sqlite3.connect(str(db_path))) as conn:
        for key, corrections in rows.items():
            frame_idx = int(key)+(0 if zero_based else 1)
            if allowed_frames is not None and frame_idx not in allowed_frames:
                continue
            for row in corrections:
                f = face_from_points(row['landmarks'])
                fi = int(row.get('face_idx',0))
                if row.get('source') == 'propagated':
                    detected = conn.execute('SELECT face_idx,landmarks FROM face_data WHERE frame_idx=? ORDER BY face_idx',
                                            (frame_idx,)).fetchall()
                    target, safe = propagated_target(row, [{'landmarks': json.loads(r[1])} for r in detected])
                    if not safe:
                        continue
                    fi = detected[target][0] if target is not None else max((r[0] for r in detected), default=-1)+1
                conn.execute('INSERT INTO face_data (frame_idx,face_idx,face_rect,landmarks,transform_mat,out_size) '
                    'VALUES (?,?,?,?,?,?) ON CONFLICT(frame_idx,face_idx) DO UPDATE SET '
                    'face_rect=excluded.face_rect,landmarks=excluded.landmarks,transform_mat=excluded.transform_mat',
                    (frame_idx,fi,json.dumps(f['face_rect']),json.dumps(row['landmarks']),
                     json.dumps(f['transform_mat'].tolist()),256))
                applied += 1
        conn.commit()
    return applied
