"""Versioned, source-bound local repairs shared by preview and export."""
import json
import threading
import uuid
from pathlib import Path
from contextlib import closing
import sqlite3
import numpy as np

from . import merge_diagnostics as diag

LOCK = threading.RLock()


def _path(video):
    return diag.ROOT / 'repairs' / (diag.source_key(video)+'.json')


def read(video):
    with LOCK:
        path = _path(video)
        return json.loads(path.read_text('utf8')) if path.exists() else {'revision': 0, 'frames': {}, 'history': []}


def merge_frame_rows(saved, updates):
    """Use the same anchor replacements in preview and when saving."""
    rows = list(saved)
    for update in updates:
        rows = [row for row in rows if row.get('anchor') != update.get('anchor')]
        rows.append(update)
    return rows


def apply(video, plan):
    with LOCK:
        state = read(video)
        if plan['identity'] != diag.source_identity(video) or plan['revision'] != state['revision']:
            raise ValueError('源视频或项目修复版本已改变，请重新预检')
        before = dict(state['frames'])
        for idx, updates in plan['updates'].items():
            key = str(idx)
            state['frames'][key] = merge_frame_rows(state['frames'].get(key, []), updates)
        operation = uuid.uuid4().hex
        state['history'].append({'id': operation, 'before': before})
        state['revision'] += 1
        diag.dump(_path(video), state)
        return {'operation_id': operation, 'revision': state['revision'], 'affected_frames': len(plan['updates'])}


def undo(video, operation_id, revision):
    with LOCK:
        state = read(video)
        if state['revision'] != revision or not state['history'] or state['history'][-1]['id'] != operation_id:
            raise ValueError('只能撤销当前版本的最近一次修复')
        state['frames'] = state['history'].pop()['before']
        state['revision'] += 1
        diag.dump(_path(video), state)
        return {'revision': state['revision']}


def closest(points, faces):
    choices = []
    pts = np.asarray(points, np.float32)
    iod = max(4., float(np.linalg.norm(pts[36:42].mean(0)-pts[42:48].mean(0))))
    for idx, face in enumerate(faces):
        other = np.asarray(face.get('landmarks', []), np.float32)
        if other.shape == (68, 2):
            choices.append((float(np.median(np.linalg.norm(other-pts, axis=1)))/iod, idx))
    choices.sort()
    if not choices or choices[0][0] > .25 or (len(choices)>1 and choices[1][0]-choices[0][0] < .08):
        return None
    return choices[0][1]


def geometry_match(repair, faces):
    """Replace a unique overlapping detection; never duplicate an ambiguous one."""
    idx = closest(repair['landmarks'],faces)
    if idx is not None:
        return idx, True
    a = np.asarray(repair['face_rect'],np.float32)
    overlapping = []
    for i, face in enumerate(faces):
        b = np.asarray(face.get('face_rect',[]),np.float32)
        if a.shape != (4,) or b.shape != (4,):
            continue
        intersection = np.maximum(0,np.minimum(a[2:],b[2:])-np.maximum(a[:2],b[:2])).prod()
        union = np.maximum(0,a[2:]-a[:2]).prod()+np.maximum(0,b[2:]-b[:2]).prod()-intersection
        iou = float(intersection/max(union,1.))
        if iou > .1:
            overlapping.append((iou,i))
    overlapping.sort(reverse=True)
    if overlapping and overlapping[0][0] >= .5 and (len(overlapping)==1 or overlapping[0][0]-overlapping[1][0] >= .2):
        return overlapping[0][1], True
    return None, not overlapping


def overlay(video, frame_idx, faces, state=None):
    from facelib import FaceType, LandmarksProcessor
    result = list(faces)
    rows = (read(video) if state is None else state)['frames'].get(str(frame_idx), [])
    for row in sorted(rows,key=lambda r:r['kind']!='redetect'):
        idx = closest(row['landmarks'], result)
        if row['kind'] == 'redetect':
            idx, safe = geometry_match(row,result)
            if not safe:
                continue
            pts = np.asarray(row['landmarks'], np.float32)
            face = {'landmarks': pts, 'face_rect': row['face_rect'], 'out_size': 256,
                    'transform_mat': LandmarksProcessor.get_transform_mat(pts,256,FaceType.WHOLE_FACE),
                    'face_type_enum': FaceType.WHOLE_FACE, 'face_type': 'whole_face',
                    'alignment_quality': {'ok': True, 'source': 'manual_repair'}}
            if idx is None:
                result.append(face)
                idx = len(result)-1
            else:
                result[idx] = face
        if idx is not None and row.get('model_id'):
            result[idx]['identity_override'] = row
    return result


def apply_to_db(video, db_path, zero_based=False, allowed_frames=None, phase='all'):
    state = read(video)
    if not state['frames']:
        return 0
    applied = 0
    with closing(sqlite3.connect(str(db_path), timeout=30)) as conn:
        for idx, repairs in state['frames'].items():
            frame = int(idx)+(0 if zero_based else 1)
            if allowed_frames is not None and frame not in allowed_frames:
                continue
            raw = conn.execute('SELECT face_idx,landmarks,face_rect FROM face_data WHERE frame_idx=? ORDER BY face_idx',(frame,)).fetchall()
            faces = [{'landmarks':json.loads(r[1]),'face_rect':json.loads(r[2])} for r in raw]
            for repair in repairs:
                if phase=='geometry' and repair['kind']!='redetect':
                    continue
                if phase=='identity' and not repair.get('model_id'):
                    continue
                match = closest(repair['landmarks'], faces)
                if repair['kind']=='redetect' and phase!='identity':
                    match, safe = geometry_match(repair,faces)
                    if not safe:
                        continue
                if match is None:
                    if repair['kind'] != 'redetect' or allowed_frames is None:
                        continue
                    fi = max((r[0] for r in raw),default=-1)+1
                    conn.execute('INSERT INTO face_data VALUES(?,?,?,?,?,?,?,?)',
                                 (frame,fi,json.dumps(repair['face_rect']),json.dumps(repair['landmarks']),'[]',256,'',''))
                    raw.append((fi,json.dumps(repair['landmarks']),json.dumps(repair['face_rect'])))
                    faces.append({'landmarks':repair['landmarks'],'face_rect':repair['face_rect']})
                else:
                    fi = raw[match][0]
                if repair['kind'] == 'redetect' and phase!='identity':
                    from facelib import FaceType, LandmarksProcessor
                    mat = LandmarksProcessor.get_transform_mat(np.asarray(repair['landmarks'],np.float32),256,FaceType.WHOLE_FACE)
                    conn.execute('UPDATE face_data SET landmarks=?,transform_mat=?,face_rect=? WHERE frame_idx=? AND face_idx=?',
                                 (json.dumps(repair['landmarks']),json.dumps(mat.tolist()),json.dumps(repair['face_rect']),frame,fi))
                if repair.get('model_id'):
                    conn.execute('UPDATE face_data SET model=?,face_id=? WHERE frame_idx=? AND face_idx=?',
                                 (repair['model_id'],repair['person_id'],frame,fi))
                    conn.execute('CREATE TABLE IF NOT EXISTS identity_evidence(frame_idx INTEGER,face_idx INTEGER,payload TEXT,PRIMARY KEY(frame_idx,face_idx))')
                    conn.execute('INSERT OR REPLACE INTO identity_evidence VALUES(?,?,?)',
                                 (frame,fi,json.dumps(dict(status='matched',model=repair['model_id'],person_id=repair['person_id'],assignment_source='manual'))))
                applied += 1
        conn.commit()
    return applied
