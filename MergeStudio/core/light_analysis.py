"""Three-frame detection cadence with lookahead verification."""
from collections import Counter, deque
from time import perf_counter

import cv2
import numpy as np

from .alignment_corrections import face_from_points
from .detector.tracking import track_landmarks
from .project_analysis import overlap


def shot_frames(frames, method):
    """Yield decoded frames with a boundary flag at the original frame index."""
    previous = None
    previous_score = 0.
    window = deque()
    for frame, image in frames:
        small = None if image is None else cv2.resize(image, (32, 32))
        if small is not None and method == 'adaptive':
            small = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        small = None if small is None else small.astype(np.float32)
        score = float(np.abs(small - previous).mean()) if small is not None and previous is not None else 0.
        previous = small
        if method == 'adaptive':
            window.append((frame, image, score))
            if len(window) < 5:
                continue
            if len(window) == 5:
                center_frame, center_image, center = window[2]
                local = sum(window[i][2] for i in (0, 1, 3, 4)) / 4
                # Without two preceding scores use the absolute early-frame rule.
                if not previous_score:
                    for early_frame, early_image, early in list(window)[:2]:
                        yield early_frame, early_image, early > 70
                    previous_score = 1.
                yield center_frame, center_image, center >= 15 and center >= 3 * max(local, 1.)
                window.popleft()
        else:
            cut = (min(score, abs(score - previous_score)) >= 25.5
                   if method == 'scdet' else score / 255 > .28)
            previous_score = score
            yield frame, image, cut
    if method == 'adaptive':
        for frame, image, score in list(window)[2 if previous_score else 0:]:
            yield frame, image, score > 70


def propagate(previous, current, face, face_type):
    # Use the same crop in both frames and keep enough room for face motion.
    height, width = current.shape[:2]
    if previous.shape != current.shape:
        return None
    x0, y0, x1, y1 = face['face_rect']
    padding = max(x1 - x0, y1 - y0)
    left, top = max(0, int(x0 - padding)), max(0, int(y0 - padding))
    right, bottom = min(width, int(x1 + padding)), min(height, int(y1 + padding))
    if right <= left or bottom <= top:
        return None
    offset = np.array([left, top], dtype=np.float32)
    scale = min(1., 360 / max(right - left, bottom - top))
    size = round((right - left) * scale), round((bottom - top) * scale)
    scale_xy = np.asarray(size, dtype=np.float32) / (right - left, bottom - top)

    def gray(image):
        crop = image[top:bottom, left:right]
        if scale < 1.:
            crop = cv2.resize(crop, size, interpolation=cv2.INTER_AREA)
        return cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)

    try:
        flow = track_landmarks(gray(previous), gray(current), (face['landmarks'] - offset) * scale_xy)
        if flow is None or flow[1] < .85 or flow[2] > 1.:
            return None
        result = face_from_points(flow[0] / scale_xy + offset, face_type, 'light_tracking')
        return result if np.isfinite(result['transform_mat']).all() else None
    except (cv2.error, ValueError, np.linalg.LinAlgError):
        return None


def analyze_frames(frames, detect, confirm, eligible, face_type, stats: Counter, *,
                   max_tracked=2, can_track=None):
    """Yield observations in order. A rejected window is fully detected before publication."""
    anchor = None
    stable = 0
    pending = []

    def full(packet, fallback=False):
        nonlocal anchor, stable
        frame, image, cut = packet
        if fallback:
            stats['fallback_frames'] += 1
        if cut or image is None or not eligible(frame):
            anchor, stable = None, 0
            return (*packet, None)
        faces, evidence = detect(frame, image)
        identity = confirm(frame, image, faces[0]) if len(faces) == 1 and evidence['raw_detections'] == 1 else None
        if identity:
            agrees = anchor and identity == anchor[2] and overlap(anchor[1]['face_rect'], faces[0]['face_rect']) >= .65
            stable = stable + 1 if agrees else 1
            anchor = (image, faces[0], identity)
        else:
            anchor, stable = None, 0
        return (*packet, (faces, evidence))

    for packet in frames:
        frame, image, cut = packet
        if stable >= 3 and not cut and image is not None and eligible(frame):
            previous, face = pending[-1][1:3] if pending else anchor[:2]
            started = perf_counter()
            tracked = propagate(previous, image, face, face_type)
            stats['tracking_seconds'] += perf_counter() - started
            if tracked is not None and len(pending) < max_tracked:
                if can_track is not None:
                    accepted = can_track(frame, tracked)
                else:
                    accepted = confirm(frame, image, tracked) == anchor[2]
                if accepted:
                    pending.append((packet, image, tracked))
                    continue
            if tracked is not None and (len(pending) == max_tracked or can_track is not None):
                last_identity = anchor[2]
                checked = full(packet)
                if (anchor and anchor[2] == last_identity and
                        overlap(anchor[1]['face_rect'], tracked['face_rect']) >= .65):
                    for saved, _, geometry in pending:
                        stats['tracked_frames'] += 1
                        yield (*saved, ([geometry], dict(status='matched', raw_detections=1,
                              valid_alignments=1, error='', evidence_source='light_tracking')))
                    pending.clear()
                    yield checked
                    continue
                for saved, _, _ in pending:
                    yield full(saved, fallback=True)
                pending.clear()
                anchor, stable = None, 0
                yield checked
                continue
        had_pending = bool(pending)
        if had_pending:
            anchor, stable = None, 0
            for saved, _, _ in pending:
                yield full(saved, fallback=True)
            pending.clear()
        yield full(packet, fallback=had_pending)
    for packet, _, _ in pending:
        yield full(packet, fallback=True)
