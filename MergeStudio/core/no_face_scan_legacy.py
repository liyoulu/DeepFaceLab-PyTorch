"""The sampling scan that full coverage replaced (scan version 4). Kept for comparison only.

Midpoints between frames already known to hold a face were probed, promising spans were
then read in order, and runs shorter than two seconds were dropped without a trace. The
evaluation tool runs it next to the new scan; nothing in the editor calls it.
"""
import math

import cv2

from .no_face_scan import MIN_ORIGINAL_SECONDS, VERIFY_BLOCK_SECONDS, ScanCancelled, iter_frames

SCAN_VERSION = 4   # the version this scan's results carry

def _screen(video, stop, progress, detector, known_faces, checkpoint):
    """Probe midpoints, then hand promising spans to sequential verification."""
    cap = cv2.VideoCapture(str(video))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if not cap.isOpened() or not math.isfinite(fps) or fps <= 0 or total <= 0:
            raise ValueError('无法读取视频或帧率')
        guard = max(2, math.ceil(fps * .3))
        minimum = max(3, math.ceil(fps * MIN_ORIGINAL_SECONDS))
        verify_block = max(minimum, math.ceil(fps * VERIFY_BLOCK_SECONDS))
        blocked = {frame for frame in known_faces if 0 <= frame < total}
        edges = [-1, *sorted(blocked), total]
        pending = [(left + 1, right - 1) for left, right in zip(edges, edges[1:]) if right - left - 1 >= minimum]
        remaining = sum(end - start + 1 for start, end in pending)
        probes = 0
        progress(0, total * 5)
        while pending:
            if checkpoint:
                checkpoint()
            if stop.is_set():
                raise ScanCancelled()
            start, end = pending.pop()
            size = end - start + 1
            remaining -= size
            frame = (start + end) // 2
            found = False
            if cap.set(cv2.CAP_PROP_POS_FRAMES, frame):
                ok, image = cap.read()
                if ok:
                    try:
                        found = bool(len(detector.extract(image, threshold=.15, min_face_size=8)[0]))
                    except Exception:
                        pass  # Verify this span sequentially instead of trusting a failed sample.
            if found:
                blocked.add(frame)
            if found or size > verify_block:
                for lo, hi in ((frame + 1, end), (start, frame - 1)):
                    if hi - lo + 1 >= minimum:
                        pending.append((lo, hi))
                        remaining += hi - lo + 1
            probes += 1
            if probes % 16 == 0:
                progress(total - remaining, total * 5)
        if stop.is_set():
            raise ScanCancelled()
    finally:
        cap.release()

    candidates = []
    start = 0
    for boundary in [*sorted(blocked), total]:
        left = start + (guard if start else 0)
        right = boundary - 1 - (guard if boundary < total else 0)
        if right - left + 1 >= minimum:
            candidates.append((start, boundary - 1))
        start = boundary + 1
    progress(total, total * 5)
    return candidates, fps, total, guard, minimum


def scan_video(video, stop, progress, detector=None, verifier=None, known_faces=None, pause=None):
    def checkpoint():
        while pause and pause():
            if stop.wait(.25):
                raise ScanCancelled()

    checkpoint()
    if detector is None:
        from modelhub.onnx.TinyMog.TinyMog import TinyMog
        from xlib.onnxruntime import get_cpu_device_info
        device = get_cpu_device_info()
        device._intra_threads = 2
        detector = TinyMog(device)
    # Reject short misses; keep a little swap footage next to detected faces
    # and unknown frames. No interpolation between sampled frames.
    candidates, fps, total, guard, minimum = _screen(video, stop, progress, detector, known_faces or (), checkpoint)

    def close(end):
        nonlocal start
        if start is None:
            return
        left = start + (guard if start > 0 else 0)
        right = end - (guard if end < total - 1 else 0)
        if right - left + 1 >= minimum:
            ranges.append({'start': left, 'end': right})
        start = None

    ranges = []
    unknown = 0
    start = None
    verifier_failed = False
    span = 0

    def wanted(frame, _fps, _total):
        nonlocal span
        while span < len(candidates) and frame > candidates[span][1]:
            span += 1
        return span < len(candidates) and frame >= candidates[span][0]

    last = None
    frames = iter_frames(video, stop, lambda done, size: progress(size + 4 * done, size * 5),
                         wanted, candidates[-1][1], checkpoint) if candidates else ()
    for index, image, _, _ in frames:
        if last is not None and index != last + 1:
            close(last)
        if image is None:
            # An early decode failure makes subsequent frame identity
            # uncertain: retain the remaining area as swap/unknown.
            close(index - 1)
            unknown += total - index
            break
        last = index
        try:
            # Lower threshold and small-box allowance favor keeping faces
            # in the swap pipeline. TinyMog preserves aspect ratio itself.
            count = len(detector.extract(image, threshold=.15, min_face_size=8)[0])
            if count == 0:
                if verifier is None and not verifier_failed:
                    try:
                        from modelhub.onnx.RetinaFace.RetinaFace import RetinaFace
                        from xlib.onnxruntime import get_cpu_device_info
                        device = get_cpu_device_info()
                        device._intra_threads = 2
                        verifier = RetinaFace(device,model_name='det_500m')
                    except Exception:
                        verifier_failed = True
                if verifier_failed:
                    raise ValueError('第二检测器不可用，不能确认无脸')
                count = len(verifier.extract(image,threshold=.15,min_face_size=8)[0])
        except Exception:
            count, unknown = None, unknown + 1
        if count == 0:
            if start is None:
                start = index
        else:
            close(index - 1)
    if last is not None:
        close(last)
    if unknown >= total:
        raise ValueError('所有帧均未能确认，未设置任何原画片段')
    return {'ranges': ranges, 'total': total, 'fps': fps, 'unknown': min(total, unknown),
            'guard_frames': guard, 'min_frames': minimum, 'detector': 'TinyMog + RetinaFace_500m CPU',
            'scan_version': SCAN_VERSION, 'origin': 'auto_scan'}
