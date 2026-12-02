"""Local identity recovery using two independently matched neighbouring frames."""
import json
from collections import Counter, defaultdict
from itertools import combinations
from time import perf_counter

import cv2
import numpy as np

from . import merge_diagnostics as diag
from .identity_continuity import motion_agrees, read_frame, to_gray

TRIAL_POLICY = 'two-neighbours-v1'
# 默认启用：短闪先用前后两张已认准的参考复认。旧缓存按策略签名自动重放。
TRIAL_ENABLED = True
SOURCE = 'neighbour_reference'
_MATCHED = ('matched', 'original_person')


def _iou(a, b):
    overlap = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
    area = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1])
    return overlap / max(1, area - overlap)


def _vector(encoded):
    if not encoded:
        return None
    vector = np.asarray(json.loads(encoded), np.float32)
    norm = np.linalg.norm(vector)
    return vector / norm if vector.ndim == 1 and np.isfinite(norm) and norm > 0 else None


def recover_if_enabled(conn, frames, people, settings, shots, check, progress=None):
    if settings.get('neighbour_policy') != TRIAL_POLICY:
        return {}
    started = perf_counter()
    count = recover(conn, frames, people, settings.get('identity_threshold', .5),
                    settings.get('identity_threshold_ranges', ()), shots, check, progress)
    return dict(neighbour_faces=count, neighbour_seconds=round(perf_counter() - started, 3))


def recover(conn, frames, people, threshold, overrides, shots, check, progress=None):
    from .export_pipeline import threshold_for_frame

    observations = defaultdict(list)
    occupied = set()
    cuts = set(shots)
    diag.ensure_vectors_index(conn)
    query = '''SELECT d.frame_idx, d.face_idx, d.face_rect, d.landmarks, e.payload, v.embedding, v.quality
               FROM face_data d JOIN identity_evidence e USING (frame_idx, face_idx)
               LEFT JOIN identity_vectors v INDEXED BY ix_identity_vectors_frame USING (frame_idx, face_idx)
               ORDER BY d.frame_idx, d.face_idx'''
    for frame, face, box, landmarks, payload, encoded, quality in conn.execute(query):
        check()
        ev = json.loads(payload)
        if ev.get('status') in _MATCHED:
            occupied.add((frame, ev.get('person_id')))
        observations[frame].append(dict(frame=frame, face=face, box=json.loads(box),
                                        points=np.asarray(json.loads(landmarks), np.float32),
                                        evidence=ev, encoded=encoded, quality=quality or 0))

    decoded = {}

    def image_at(frame):
        """帧的灰度/缩略缓存。目标按帧序处理，窗口够大时相邻目标互相命中，
        LazyFrames 的小间隔顺序读策略让取帧不再来回寻址。"""
        if frame in decoded:
            return decoded[frame]
        check()
        image = read_frame(frames, frame)
        if image is None:
            decoded[frame] = None
            return None
        value = (*to_gray(image), cv2.resize(image, (32, 32)).astype(np.float32) / 255)
        decoded[frame] = value
        if len(decoded) > 96:      # 滑动窗口：老帧用完即弃，内存不随全片增长
            for old in sorted(decoded)[:len(decoded) - 64]:
                decoded.pop(old, None)
        return value

    def motion(left, right):
        if _iou(left['box'], right['box']) < .2:
            return False
        a, b = image_at(left['frame']), image_at(right['frame'])
        if a is None or b is None:
            return False
        p, q = left['points'] * a[1], right['points'] * b[1]
        return (p.shape == q.shape == (68, 2) and np.isfinite(p).all() and np.isfinite(q).all()
                and motion_agrees(a[0], b[0], p, q) and motion_agrees(b[0], a[0], q, p))

    anchors = defaultdict(list)
    targets = []
    for frame, faces in observations.items():
        local = threshold_for_frame(frame, threshold, overrides)
        for row in faces:
            ev = row['evidence']
            if not row['encoded'] or not ev.get('alignment_quality', {}).get('ok', True):
                continue
            if (ev.get('status') == 'identity_unmatched' and ev.get('assignment_source') in (None, 'reference')):
                targets.append((row, local))
            elif (ev.get('status') in _MATCHED and ev.get('assignment_source') in ('reference', 'auto_reference')
                  and ev.get('person_id') in people and row['quality'] >= 30
                  and (ev.get('score') or 0) >= local and (ev.get('margin') or 0) >= .16):
                anchors[frame].append(row)

    proposals = []
    for done, (row, local) in enumerate(targets):
        check()
        if progress and (done % 100 == 0 or done == len(targets) - 1):
            progress(done + 1, len(targets))
        frame = row['frame']
        candidates = [anchor for pos in range(frame - 3, frame + 4) if pos != frame
                      for anchor in anchors.get(pos, ()) if _iou(row['box'], anchor['box']) >= .2]
        if len({a['frame'] for a in candidates}) < 2:
            continue
        vector = _vector(row['encoded'])
        if vector is None:
            continue
        passed = defaultdict(list)
        for anchor in sorted(candidates, key=lambda a: abs(a['frame'] - frame)):
            pos = anchor['frame']
            lo, hi = sorted((frame, pos))
            ref = _vector(anchor['encoded'])
            if ref is None or ref.shape != vector.shape:
                continue
            similarity = float(vector @ ref)
            if similarity < local or any(f in cuts for f in range(lo + 1, hi + 1)):
                continue
            images = [image_at(f) for f in range(lo, hi + 1)]
            if any(image is None for image in images) or any(
                    np.abs(a[2] - b[2]).mean() > .28 for a, b in zip(images, images[1:])):
                continue
            if not motion(anchor, row):
                continue
            if (any(other is not row and motion(anchor, other) for other in observations[frame])
                    or any(other is not anchor and motion(other, row) for other in observations[pos])):
                continue
            passed[anchor['evidence']['person_id']].append((pos, anchor['face'], ref, similarity))
        if len(passed) != 1:
            continue
        person, refs = next(iter(passed.items()))
        if (frame, person) in occupied:
            continue
        pair = next(((a, b) for a, b in combinations(refs, 2)
                     if a[0] != b[0] and float(a[2] @ b[2]) >= .6), None)
        if pair is None:
            continue
        model = people[person]['model']
        ev = dict(row['evidence'], status='matched' if model else 'original_person', person_id=person, model=model,
                  assignment_source=SOURCE, neighbour_anchors=[[a[0], a[1]] for a in pair],
                  neighbour_score=round(min(a[3] for a in pair), 4))
        proposals.append((frame, row['face'], person, model, json.dumps(ev)))

    counts = Counter((frame, person) for frame, _, person, _, _ in proposals)
    updates = [row for row in proposals if counts[row[0], row[2]] == 1]
    with conn:
        conn.executemany('UPDATE face_data SET model=?, face_id=? WHERE frame_idx=? AND face_idx=?',
                         ((model, person, frame, face) for frame, face, person, model, _ in updates))
        conn.executemany('UPDATE identity_evidence SET payload=? WHERE frame_idx=? AND face_idx=?',
                         ((payload, frame, face) for frame, face, _, _, payload in updates))
    return len(updates)
