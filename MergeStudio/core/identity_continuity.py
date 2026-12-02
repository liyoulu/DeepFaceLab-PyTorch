"""Bridge short identity dropouts, never invent detections or extend a track.

Both ends must already match the same reference. Every intermediate frame
must also pass appearance, optical-flow and landmark checks. Recovered rows
never become new anchors, so weak evidence cannot propagate indefinitely.
"""
from collections import Counter, OrderedDict, defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import hashlib
import json
import sqlite3

import cv2
import numpy as np

from .detector.tracking import track_landmarks


def short_gaps(rows, max_gap=24):
    frames = defaultdict(list)
    for row in rows:
        frames[row['frame_idx']].append(row)
    left, pending, previous = None, [], None
    for idx, faces in sorted(frames.items()):
        if len(faces) != 1 or (previous is not None and idx != previous + 1):
            left, pending = None, []
        previous = idx
        if len(faces) != 1:
            continue  # Never guess correspondences through crossing people.
        row = faces[0]
        if row['model']:
            if (left and pending and row['face_id'] and
                    (left['model'], left['face_id']) == (row['model'], row['face_id'])):
                yield left, pending, row
            left = row if row['face_id'] else None
            pending = []
        elif row.get('face_id'):
            # A confirmed original-person match is not an identity dropout.
            left, pending = None, []
        elif left:
            pending.append(row)
            if len(pending) > max_gap:
                left, pending = None, []


def to_gray(image):
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    scale = min(1., 960 / gray.shape[1])
    if scale < 1:
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    return gray, scale


def motion_agrees(previous, current, previous_points, points):
    if previous.shape != current.shape:
        return False
    change = np.abs(cv2.resize(previous, (64, 36)).astype(float) -
                    cv2.resize(current, (64, 36))).mean()
    if change > 30:
        return False
    flow = track_landmarks(previous, current, previous_points)
    if flow is None or flow[1] < .7:
        return False
    iod = max(4., float(np.linalg.norm(points[36:42].mean(0) - points[42:48].mean(0))))
    error = np.linalg.norm(flow[0] - points, axis=1) / iod
    # Do not let a global median hide a misplaced eye or nose.
    return bool(np.median(error) <= .18 and
                max(error[a:b].mean() for a, b in [(27, 36), (36, 42), (42, 48)]) <= .18)


def motion_frame_key(frame, gray, points, scale=1.):
    """Identify one frame side of a directional motion check.

    The key binds the frame index (and the scale that scaled its landmarks),
    the gray shape and dtype, a SHA-256 digest of the contiguous gray array,
    and the scaled landmark bytes. Gray images are never retained.
    """
    if gray is None or points is None:
        return None
    contiguous = np.ascontiguousarray(gray)
    return (int(frame), tuple(int(v) for v in contiguous.shape), str(contiguous.dtype),
            hashlib.sha256(contiguous).digest(),
            float(scale), np.ascontiguousarray(points, np.float32).tobytes())


class MotionCache:
    """Task-local LRU memo of single directional motion_agrees results.

    Key order encodes direction: (previous key, current key). Only the boolean
    is stored -- never gray images, links, tracks or identities -- so the cache
    must stay within one run and is never shared between runs.
    """

    def __init__(self, capacity=65536):
        self.capacity = max(1, int(capacity))
        self._entries = OrderedDict()
        self.hits = 0
        self.misses = 0

    def __len__(self):
        return len(self._entries)

    def key(self, frame, gray, points, scale=1.):
        """Bind current pixels and face geometry without retaining image arrays."""
        return motion_frame_key(frame, gray, points, scale)

    def agrees(self, previous_key, key, evaluate):
        pair = (previous_key, key)
        result = self._entries.get(pair)
        if result is not None:
            self.hits += 1
            self._entries.move_to_end(pair)
            return result
        self.misses += 1
        result = bool(evaluate())
        self._entries[pair] = result
        if len(self._entries) > self.capacity:
            self._entries.popitem(last=False)
        return result


def precompute_light_motion(source, cache, queue_limit=6):
    """Precompute the same directional checks while tracked frames are available."""
    previous = None
    pending = deque()

    def calculate(left, right):
        left_frame, left_image, left_points = left
        right_frame, right_image, right_points = right
        try:
            left_gray, left_scale = to_gray(left_image)
            right_gray, right_scale = to_gray(right_image)
            left_points = left_points * left_scale
            right_points = right_points * right_scale
            size = max(4., float(np.ptp(left_points, axis=0).max()))
            if np.linalg.norm(left_points.mean(0) - right_points.mean(0)) > size * .6:
                return
            left_key = cache.key(left_frame, left_gray, left_points, left_scale)
            right_key = cache.key(right_frame, right_gray, right_points, right_scale)
            if cache.agrees(left_key, right_key,
                            lambda: motion_agrees(left_gray, right_gray, left_points, right_points)):
                cache.agrees(right_key, left_key,
                             lambda: motion_agrees(right_gray, left_gray, right_points, left_points))
        except (cv2.error, ValueError, np.linalg.LinAlgError):
            return

    with ThreadPoolExecutor(max_workers=1, thread_name_prefix='light-motion') as pool:
        try:
            for packet in source:
                while pending and pending[0].done():
                    pending.popleft().result()
                frame, image, cut, observation = packet
                current = None
                if (image is not None and observation is not None and len(observation[0]) == 1 and
                        observation[1].get('evidence_source') == 'light_tracking'):
                    points = np.asarray(observation[0][0]['landmarks'], dtype=np.float32)
                    if points.shape == (68, 2) and np.isfinite(points).all():
                        current = (frame, image, points.copy())
                if (current is not None and previous is not None and
                        previous[0] == frame - 1 and not cut and len(pending) < queue_limit):
                    pending.append(pool.submit(calculate, previous, current))
                previous = current
                yield packet
            while pending:
                pending.popleft().result()
        finally:
            for future in pending:
                future.cancel()
            close = getattr(source, 'close', None)
            if close:
                close()


def read_frame(frame_index, frame):
    reader = getattr(frame_index, 'read', None)
    if reader is not None:
        return reader(frame)
    path = frame_index.get(frame)
    return cv2.imread(str(path)) if path is not None else None


@contextmanager
def prefetch_frames(frame_index, frames):
    """Read one frame ahead, in order, using a single decoder thread."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        indices = iter(frames)
        index = next(indices, None)
        pending = pool.submit(read_frame, frame_index, index) if index is not None else None

        class PrefetchedFrames:
            def read(self, frame):
                nonlocal index, pending
                if pending is None or frame != index:
                    raise RuntimeError('Frame prefetch must be consumed in order')
                image = pending.result()
                index = next(indices, None)
                pending = pool.submit(read_frame, frame_index, index) if index is not None else None
                return image

        try:
            yield PrefetchedFrames()
        finally:
            if pending is not None:
                pending.cancel()


def motion_links(rows, frame_index, progress=None, shots=(), *, motion_cache=None):
    """Yield each frame's faces and their unique links to the previous frame."""
    cuts = set(shots)
    frames = defaultdict(list)
    for row in rows:
        frames[row['frame_idx']].append(row)
    previous_gray, previous_points, previous_idx = None, [], None
    previous_keys = []
    ordered = sorted(frames.items())
    for done, (frame, faces) in enumerate(ordered, 1):
        if progress:
            # 带进度的回调：repair 阶段据此报告百分比（这段是耗时大头）。
            try: progress(done, len(ordered))
            except TypeError: progress()
        image = read_frame(frame_index, frame)
        gray, scale = to_gray(image) if image is not None else (None, 1.)
        points = []
        for face in faces:
            try:
                pts = np.asarray(json.loads(face['landmarks']), np.float32) * scale
                points.append(pts if pts.shape == (68, 2) and np.isfinite(pts).all() else None)
            except (ValueError, TypeError, KeyError):
                points.append(None)
        links = []
        keys, current_keys = [], []
        if motion_cache is not None and gray is not None:
            current_keys = [motion_cache.key(frame, gray, pts, scale) if pts is not None else None
                            for pts in points]
            if previous_gray is not None and previous_idx == frame-1 and frame not in cuts:
                keys = previous_keys
        if gray is not None and previous_gray is not None and previous_idx == frame-1 and frame not in cuts:
            for i, left in enumerate(previous_points):
                if left is None:
                    continue
                for j, right in enumerate(points):
                    if right is None:
                        continue
                    size = max(4., float(np.ptp(left, axis=0).max()))
                    if np.linalg.norm(left.mean(0)-right.mean(0)) > size*.6:
                        continue
                    if motion_cache is None:
                        if (motion_agrees(previous_gray, gray, left, right) and
                                motion_agrees(gray, previous_gray, right, left)):
                            links.append((i, j))
                    elif (keys[i] is not None and current_keys[j] is not None and
                          motion_cache.agrees(keys[i], current_keys[j],
                                              lambda: motion_agrees(previous_gray, gray, left, right)) and
                          motion_cache.agrees(current_keys[j], keys[i],
                                              lambda: motion_agrees(gray, previous_gray, right, left))):
                        links.append((i, j))
        left_counts, right_counts = Counter(i for i, _ in links), Counter(j for _, j in links)
        parents = {j:i for i,j in links if left_counts[i] == right_counts[j] == 1}
        yield faces, parents
        previous_points, previous_gray, previous_idx = points, gray, frame
        previous_keys = current_keys


def _possible_gap_rows(rows, max_gap):
    """Keep complete frame groups around all possible short-gap anchors."""
    rows = list(rows)
    anchors = defaultdict(set)
    pending_frames = set()
    for row in rows:
        if row.get('_blocked'):
            continue
        frame = row['frame_idx']
        if row['model'] and row.get('face_id'):
            anchors[frame].add((row['model'], row['face_id']))
        elif not row['model'] and not row.get('face_id'):
            pending_frames.add(frame)

    keep = set()
    for first_pending in pending_frames:
        left = first_pending - 1
        candidates = anchors.get(left)
        if not candidates:
            continue
        for last_pending in range(first_pending, first_pending + max_gap):
            if last_pending not in pending_frames:
                break
            right = last_pending + 1
            if not candidates.isdisjoint(anchors.get(right, ())):
                keep.update(range(left, right + 1))

    # Keep even blocked and competing faces inside each window. They still
    # contribute to geometric ambiguity in the one-to-one linker.
    return [row for row in rows if row['frame_idx'] in keep]


def tracked_gaps(rows, frame_index, max_gap=24, progress=None, *, motion_cache=None):
    """Find short gaps between independent matches on the same motion track."""
    active = {}
    rows = _possible_gap_rows(rows, max_gap)
    for faces, parents in motion_links(rows, frame_index, progress, motion_cache=motion_cache):
        next_active = {}
        for j, row in enumerate(faces):
            if row.get('_blocked'): continue
            state = active.get(parents.get(j))
            if row['model']:
                if (state and state[1] and row['face_id'] and
                        (state[0]['model'], state[0]['face_id']) == (row['model'], row['face_id'])):
                    yield state[0], state[1], row
                # Two simultaneous anchors for one identity are ambiguous.
                if row['face_id'] and sum(r['face_id'] == row['face_id'] for r in faces) == 1:
                    next_active[j] = (row, [])
            elif (not row.get('face_id') and state and len(state[1]) < max_gap and
                  not any(r['model'] and r['face_id'] == state[0]['face_id'] for r in faces)):
                next_active[j] = (state[0], [*state[1], row])
        active = next_active


def recover_identity_gaps(db_path, frame_index, embeddings, clusters, crop_face,
                          embed_face, progress=None, max_gap=None, fps=30., threshold=.5, segments=None,shots=None,threshold_ranges=None,
                          *, motion_cache=None):
    max_gap = max(1, int(fps * .8)) if max_gap is None else max_gap
    report = {'candidate_gaps': 0, 'recovered_faces': 0, 'recovered_events':0,'rejected': {}}
    rejected = Counter()
    with closing(sqlite3.connect(str(db_path))) as conn:
        conn.row_factory = sqlite3.Row
        rows = [dict(row) for row in conn.execute(
            'SELECT frame_idx,face_idx,landmarks,model,face_id FROM face_data ORDER BY frame_idx,face_idx')]
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='identity_evidence'").fetchone():
            blocked=set()
            for f,i,payload in conn.execute('SELECT frame_idx,face_idx,payload FROM identity_evidence'):
                evidence=json.loads(payload)
                if (evidence.get('status') in ('manual_ignored','alignment_failed','processing_failed','original_person')
                        or evidence.get('assignment_source') in ('continuity','track','track_sampled','geometry_recovery','neighbour_reference')
                        or evidence.get('geometry_recovered')):
                    blocked.add((f,i))
            for row in rows: row['_blocked']=(row['frame_idx'],row['face_idx']) in blocked
        # Snapshot first: subsequent writes must not create more anchors.
        gaps = tracked_gaps(rows, frame_index, max_gap, progress, motion_cache=motion_cache)
        for left, pending, right in gaps:
            report['candidate_gaps'] += 1
            if any(left['frame_idx']<cut<=right['frame_idx'] for cut in shots or []):
                rejected['shot_boundary']+=1
                continue
            if segments:
                regions = [next((i for i, s in enumerate(segments)
                                 if s['start'] <= r['frame_idx'] <= s['end']), None)
                           for r in [left, *pending, right]]
                if len(set(regions)) != 1 or regions[0] is None or segments[regions[0]].get('person_mode') == 'single':
                    rejected['segment_boundary'] += 1
                    continue
            target = left['face_id']
            members = [k for k in clusters.get(target, [target]) if k in embeddings]
            if not members:
                rejected['missing_reference'] += 1
                continue
            previous_gray, previous_points, previous_key = None, None, None
            scores, failure = [], None
            for row in [left, *pending, right]:
                if progress:
                    progress()
                image = read_frame(frame_index, row['frame_idx'])
                try:
                    pts = np.asarray(json.loads(row['landmarks']), np.float32)
                except (TypeError, ValueError):
                    pts = np.empty((0, 2))
                if image is None or pts.shape != (68, 2) or not np.isfinite(pts).all():
                    failure = 'missing_image_or_points'
                    break
                gray, scale = to_gray(image)
                points = pts * scale
                key = motion_cache.key(row['frame_idx'], gray, points, scale) if motion_cache is not None else None
                if previous_gray is not None:
                    if motion_cache is not None:
                        agrees = motion_cache.agrees(previous_key, key, lambda: motion_agrees(
                            previous_gray, gray, previous_points, points))
                    else:
                        agrees = motion_agrees(previous_gray, gray, previous_points, points)
                    if not agrees:
                        failure = 'motion_or_scene_change'
                        break
                previous_gray, previous_points, previous_key = gray, points, key
                if row is left or row is right:
                    continue
                crop = crop_face(image, pts)
                if crop is None:
                    failure = 'invalid_crop'
                    break
                emb = embed_face(crop)
                target_score = max(float(emb @ embeddings[k]) for k in members)
                competitor = max((float(emb @ embeddings[k])
                                  for group, keys in clusters.items() if group not in (target, '__noise__')
                                  for k in keys if k in embeddings), default=-1.)
                # A lower score is allowed only inside this independently verified
                # two-sided gap; the normal frame-by-frame threshold stays at .50.
                from .export_pipeline import threshold_for_frame
                local_threshold=threshold_for_frame(row['frame_idx'],threshold,threshold_ranges)
                if (not np.isfinite(target_score) or target_score < max(.30, local_threshold-.08) or
                        target_score - competitor < .08):
                    failure = 'weak_or_ambiguous_identity'
                    break
                scores.append(target_score)
            if failure:
                rejected[failure] += 1
                continue
            with conn:
                for row, score in zip(pending, scores):
                    conn.execute("UPDATE face_data SET model=?,face_id=? WHERE frame_idx=? AND face_idx=? AND model=''",
                                 (left['model'], target, row['frame_idx'], row['face_idx']))
                    conn.execute('CREATE TABLE IF NOT EXISTS identity_evidence(frame_idx INTEGER,face_idx INTEGER,payload TEXT,PRIMARY KEY(frame_idx,face_idx))')
                    previous = conn.execute('SELECT payload FROM identity_evidence WHERE frame_idx=? AND face_idx=?',
                                            (row['frame_idx'], row['face_idx'])).fetchone()
                    evidence = json.loads(previous[0]) if previous else {}
                    evidence.update(status='matched', model=left['model'], person_id=target,
                                    assignment_source='continuity', continuity_score=score,
                                    anchors=[left['frame_idx'], right['frame_idx']])
                    conn.execute('INSERT OR REPLACE INTO identity_evidence VALUES(?,?,?)',
                                 (row['frame_idx'], row['face_idx'], json.dumps(evidence)))
            report['recovered_faces'] += len(pending)
            report['recovered_events'] += 1
    report['rejected'] = dict(rejected)
    return report
