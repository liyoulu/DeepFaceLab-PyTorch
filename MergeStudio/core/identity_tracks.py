"""Resolve weak per-frame identity scores using independently linked faces."""
import json
from collections import Counter
from contextlib import nullcontext

import numpy as np

from . import merge_diagnostics as diag
from .identity_continuity import motion_agrees, motion_links, prefetch_frames, to_gray
from .identity_policy import identify


def _load_track_observations(conn, *, include_landmarks=True):
    observations = []
    occupied = Counter()
    # 分表拉取再内存关联：identity_vectors 列无类型亲和，SQLite LEFT JOIN 会退化成全表嵌套扫描。
    vectors = {(f, fi): (emb, q or 0) for f, fi, emb, q in conn.execute(
        'SELECT frame_idx, face_idx, embedding, quality FROM identity_vectors')}
    if include_landmarks:
        rows = conn.execute(
            'SELECT d.frame_idx, d.face_idx, d.landmarks, e.payload '
            'FROM face_data d JOIN identity_evidence e USING (frame_idx, face_idx) '
            'ORDER BY d.frame_idx, d.face_idx')
    else:
        rows = ((f, fi, None, p) for f, fi, p in conn.execute(
            'SELECT frame_idx, face_idx, payload FROM identity_evidence ORDER BY frame_idx, face_idx'))
    for frame, face, landmarks, payload in rows:
        evidence = json.loads(payload)
        if evidence.get('status') in ('matched', 'original_person'):
            occupied[frame, evidence.get('person_id')] += 1
        encoded, quality = vectors.get((frame, face), (None, 0))
        if ((not encoded and evidence.get('assignment_source') != 'track_pending') or
                evidence.get('geometry_recovered') or evidence.get('status') in
                ('alignment_failed', 'processing_failed', 'manual_ignored') or
                evidence.get('assignment_source') == 'manual'):
            continue
        observations.append(dict(frame_idx=frame, face_idx=face, landmarks=landmarks,
                                 evidence=evidence, encoded=encoded, quality=quality))
    return observations, occupied


def _vote_tracks(conn, tracks, occupied, people, *, write_labels=True):
    proposals, track_labels = [], []
    for track_id, track in tracks:
        if len(track) < 2:
            continue
        anchors = [row for row in track if row['evidence'].get('status') in
                   ('matched', 'original_person') and row['evidence'].get('person_id')
                   and row['evidence'].get('assignment_source') != 'neighbour_reference']
        persons = {row['evidence']['person_id'] for row in anchors}
        if write_labels and len(persons) <= 1:
            for row in track:
                row['evidence']['track_id'] = track_id
                track_labels.append((json.dumps(row['evidence']), row['frame_idx'], row['face_idx']))
        if len(persons) != 1:
            continue
        person = next(iter(persons))
        if person not in people:
            continue
        samples = []
        for row in sorted(anchors, key=lambda row: -row['quality']):
            if row['quality'] < 30 or occupied[row['frame_idx'], person] > 1 or not row['encoded']:
                continue
            vector = np.asarray(json.loads(row['encoded']), dtype=np.float32)
            norm = float(np.linalg.norm(vector))
            if norm <= 0:
                continue
            vector = vector / norm
            if not samples or max(float(vector @ sample) for sample in samples) < .995:
                samples.append(vector)
            if len(samples) == 5:
                break
        if len(samples) < 2:
            continue
        model = people[person]['model']
        for row in track:
            evidence = row['evidence']
            if (evidence.get('status') != 'identity_unmatched' or
                    occupied[row['frame_idx'], person]):
                continue
            proposals.append((row, person, model, track_id))
    counts = Counter((row['frame_idx'], pid) for row, pid, _, _ in proposals)
    updates = []
    for row, person, model, track_id in proposals:
        frame, face = row['frame_idx'], row['face_idx']
        if counts[frame, person] != 1:
            continue
        evidence = dict(row['evidence'], status='matched' if model else 'original_person',
                        assignment_source='track' if row['encoded'] else 'track_sampled',
                        person_id=person, model=model,
                        track_id=track_id)
        updates.append((frame, face, model, person, json.dumps(evidence)))
    with conn:
        if track_labels:
            conn.executemany('UPDATE identity_evidence SET payload=? WHERE frame_idx=? AND face_idx=?', track_labels)
        if updates:
            conn.executemany('UPDATE face_data SET model=?,face_id=? WHERE frame_idx=? AND face_idx=?',
                             ((model, person, frame, face) for frame, face, model, person, _ in updates))
            conn.executemany('UPDATE identity_evidence SET payload=? WHERE frame_idx=? AND face_idx=?',
                             ((payload, frame, face) for frame, face, _, _, payload in updates))
    return len(updates)


def apply_tracks(conn, frame_index, people, shots, progress, *, motion_cache=None, prefetch=False):
    """Promote weak observations only when a track has independent agreement."""
    observations, occupied = _load_track_observations(conn)
    if not any(row['evidence']['status'] in ('identity_unmatched', 'identity_ambiguous')
               for row in observations):
        return 0
    tracks, active = [], {}
    frames = sorted({row['frame_idx'] for row in observations}) if prefetch else ()
    reader = prefetch_frames(frame_index, frames) if prefetch else nullcontext(frame_index)
    with reader as source:
        for faces, parents in motion_links(observations, source, progress, shots,
                                           motion_cache=motion_cache):
            current = {}
            for index, observation in enumerate(faces):
                track = active.get(parents.get(index))
                if track is None:
                    track = []
                    tracks.append(track)
                track.append(observation)
                current[index] = track
            active = current

    labeled = [(f"{track[0]['frame_idx']}:{track[0]['face_idx']}", track) for track in tracks if len(track) >= 2]
    return _vote_tracks(conn, labeled, occupied, people, write_labels=True)


def reapply_saved_tracks(conn, people, check=lambda: None):
    """按分析库里已存的 track_id 重做轨迹投票（纯数据库，不读视频、不算光流）。"""
    check()
    observations, occupied = _load_track_observations(conn, include_landmarks=False)
    if not any(row['evidence']['status'] in ('identity_unmatched', 'identity_ambiguous')
               for row in observations):
        return 0
    grouped = {}
    for row in observations:
        tid = row['evidence'].get('track_id')
        if tid:
            grouped.setdefault(tid, []).append(row)
    check()
    return _vote_tracks(conn, list(grouped.items()), occupied, people, write_labels=False)


def fill_deferred_embeddings(conn, frames, people, threshold, ranges, check, *, embedding=None):
    """Fall back to ordinary matching when sampled track evidence did not agree."""
    from .export_pipeline import _identity_crop, threshold_for_frame
    from .face_embedder import compute_embedding
    import cv2

    if embedding is None:
        embedding = compute_embedding

    rows = conn.execute("""
        SELECT d.frame_idx, d.face_idx, d.landmarks, e.payload
        FROM face_data d JOIN identity_evidence e USING (frame_idx, face_idx)
        WHERE json_extract(e.payload, '$.assignment_source') = 'track_pending'
        ORDER BY d.frame_idx, d.face_idx
    """).fetchall()
    pending = []

    def flush():
        with conn:
            for frame, face, evidence, identity_vector in pending:
                if identity_vector is not None:
                    vector, quality = identity_vector
                    conn.execute('INSERT INTO identity_vectors VALUES(?,?,?,?)',
                                 (frame, face, json.dumps(vector.tolist()), quality))
                    conn.execute('UPDATE face_data SET model=?,face_id=? WHERE frame_idx=? AND face_idx=?',
                                 (evidence['model'], evidence['person_id'], frame, face))
                conn.execute('UPDATE identity_evidence SET payload=? WHERE frame_idx=? AND face_idx=?',
                             (json.dumps(evidence), frame, face))
        pending.clear()

    for frame, face, landmarks, payload in rows:
        check()
        evidence = json.loads(payload)
        local = threshold_for_frame(frame, threshold, ranges)
        identity_vector = None
        try:
            image = frames.read(frame)
            if image is None:
                raise ValueError('无法读取待核对帧')
            crop = _identity_crop(image, np.asarray(json.loads(landmarks), np.float32))
            vector = embedding(crop)
            hit = identify(vector, people, local)
            quality = float(cv2.Laplacian(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var())
        except Exception as error:
            evidence.update(status='processing_failed', error=str(error))
        else:
            evidence.update(hit)
            identity_vector = (vector, quality)
        evidence.update(assignment_source='reference', threshold=round(local, 4))
        pending.append((frame, face, evidence, identity_vector))
        if len(pending) == 64:
            flush()
    if pending:
        flush()
    return len(rows)


def report_progress(job_id, check):
    """Keep the shared job running and cancellable while linking a long clip."""
    from . import merge_diagnostics as diag
    diag.update_job(job_id, phase='tracks', progress=74)

    def update(done, total):
        check()
        if done % 40 == 0 or done == total:
            diag.update_job(job_id, progress=74 + 4 * done / max(1, total))
    return update


def recover_geometry(conn, job_id, frame_index, people, settings, shots, fps, check):
    """Recover a fully bracketed gap with one independently detected face per frame."""
    from . import merge_diagnostics as diag
    from .detector.factory import DetectorFactory, LandmarkFactory, get_device_info
    from .detector.pipeline import align_from_rect
    from .export_pipeline import _identity_crop, threshold_for_frame
    from .face_embedder import compute_embedding

    rows = {row['frame_idx']: row for row in diag.iter_records(job_id)
            if row['status'] in ('not_detected', 'alignment_failed')}
    if not rows:
        return 0
    faces = {}
    for frame, payload in conn.execute('SELECT frame_idx,payload FROM identity_evidence ORDER BY frame_idx'):
        faces.setdefault(frame, []).append(json.loads(payload))
    blocked = set(shots)
    max_frames = max(1, int(.8 * fps))
    detector, landmarker = None, None
    recovered = 0
    for left in sorted(faces):
        check()
        left_faces = faces[left]
        if (len(left_faces) != 1 or left_faces[0].get('status') != 'matched'
                or left_faces[0].get('assignment_source') == 'neighbour_reference'):
            continue
        person = left_faces[0].get('person_id')
        if person not in people:
            continue
        right = left + 1
        while right - left <= max_frames:
            status = rows.get(right, {}).get('status')
            if status not in ('not_detected', 'alignment_failed'):
                break
            right += 1
        if right == left + 1 or right not in faces or len(faces[right]) != 1:
            continue
        right_face = faces[right][0]
        if (right_face.get('status') != 'matched' or right_face.get('person_id') != person
                or right_face.get('assignment_source') == 'neighbour_reference'):
            continue
        if any(frame in blocked for frame in range(left + 1, right + 1)):
            continue
        start_image, end_image = frame_index.read(left), frame_index.read(right)
        if start_image is None or end_image is None:
            continue
        if landmarker is None:
            try:
                device = get_device_info()
                landmarker = LandmarkFactory.create(settings.get('landmarker', 'insightface-2d106det'), device)
            except Exception:
                return recovered
        previous, scale = to_gray(start_image)
        old_points = np.asarray(faces[left][0]['landmarks'], dtype=np.float32) * scale
        pending = []
        for frame in range(left + 1, right):
            check()
            image = frame_index.read(frame)
            if image is None:
                break
            raw = rows[frame]
            try:
                if raw['status'] == 'alignment_failed':
                    boxes = raw.get('faces') or []
                    if len(boxes) != 1:
                        break
                    detected = align_from_rect(landmarker, image, boxes[0]['face_rect'],
                                               settings.get('config', {}).get('face_type', 'whole_face'), margin=.15)
                else:
                    if detector is None:
                        detector = DetectorFactory.create('RetinaFace_10g', device)
                    detected, _ = diag.detect_evidence(
                        detector, landmarker, image,
                        face_type_str=settings.get('config', {}).get('face_type', 'whole_face'), margin=.4)
                if len(detected) != 1 or not detected[0].get('alignment_quality', {}).get('ok', True):
                    break
                candidate = detected[0]
                points = np.asarray(candidate['landmarks'], dtype=np.float32)
                gray, scale = to_gray(image)
                current_points = points * scale
                if not motion_agrees(previous, gray, old_points, current_points):
                    break
                threshold = threshold_for_frame(frame, settings.get('identity_threshold', .5),
                                                settings.get('identity_threshold_ranges', []))
                vector = compute_embedding(_identity_crop(image, points))
                hit = identify(vector, people, max(.30, threshold - .08))
                if hit['status'] != 'matched' or hit['person_id'] != person:
                    break
            except Exception:
                break
            pending.append((frame, candidate, hit, vector))
            previous, old_points = gray, current_points
        end_gray, scale = to_gray(end_image)
        end_points = np.asarray(faces[right][0]['landmarks'], dtype=np.float32) * scale
        if len(pending) != right - left - 1 or not motion_agrees(previous, end_gray, old_points, end_points):
            continue
        with conn:
            for frame, candidate, hit, vector in pending:
                rect = [float(value) for value in candidate['face_rect']]
                points = np.asarray(candidate['landmarks']).tolist()
                record = dict(hit, face_idx=0, face_rect=rect, landmarks=points,
                              alignment_quality=candidate.get('alignment_quality', {'ok': True}),
                              assignment_source='geometry_recovery', geometry_recovered=True)
                conn.execute('DELETE FROM face_data WHERE frame_idx=?', (frame,))
                conn.execute('DELETE FROM identity_evidence WHERE frame_idx=?', (frame,))
                conn.execute('INSERT INTO face_data VALUES(?,?,?,?,?,?,?,?)',
                             (frame, 0, json.dumps(rect), json.dumps(points),
                              json.dumps(np.asarray(candidate['transform_mat']).tolist()),
                              int(candidate.get('out_size', 256)), hit['model'], person))
                conn.execute('INSERT INTO identity_evidence VALUES(?,?,?)', (frame, 0, json.dumps(record)))
                conn.execute('DELETE FROM identity_vectors WHERE frame_idx=?', (frame,))
                conn.execute('INSERT INTO identity_vectors VALUES(?,?,?,?)',
                             (frame, 0, json.dumps(np.asarray(vector).tolist()), 0))
                row = dict(rows[frame], status='matched', valid_alignments=1, faces=[record])
                conn.execute('UPDATE records SET payload=? WHERE frame_idx=?', (json.dumps(row), frame))
        recovered += len(pending)
    return recovered
