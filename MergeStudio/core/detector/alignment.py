"""Bounded landmark re-estimation with an undistorted off-image crop."""
import math
import cv2
import numpy as np
from facelib import FaceType
from facelib.LandmarksProcessor import get_transform_mat
from .landmarks import landmark106to68
from .quality import check

FACE_TYPES = {'half_face': FaceType.HALF, 'midfull_face': FaceType.MID_FULL,
              'full_face': FaceType.FULL, 'whole_face': FaceType.WHOLE_FACE,
              'head': FaceType.HEAD}
ALIGNMENT_VERSION = 'square-crop-v2'


def square_crop(image, rect, margin):
    """Keep the requested square geometry; pad only its missing pixels."""
    l, t, r, b = np.asarray(rect[:4], dtype=float)
    h, w = image.shape[:2]
    if not np.isfinite([l, t, r, b, margin]).all() or r <= l or b <= t:
        return None
    half = max(2, int(max(r-l, b-t) * (.5 + max(0., min(2., margin)))))
    # Reject nonsensical/outside boxes before allocating a padded image.
    if half > max(h, w)*2 or r < 0 or b < 0 or l > w or t > h:
        return None
    cx, cy = int((l+r)/2), int((t+b)/2)
    x0, y0, x1, y1 = cx-half, cy-half, cx+half, cy+half
    sx0, sy0, sx1, sy1 = max(0,x0), max(0,y0), min(w,x1), min(h,y1)
    if sx1 <= sx0 or sy1 <= sy0:
        return None
    crop = cv2.copyMakeBorder(image[sy0:sy1, sx0:sx1], sy0-y0, y1-sy1,
                             sx0-x0, x1-sx1, cv2.BORDER_CONSTANT, value=(0,0,0))
    return crop, (x0, y0, x1, y1)


def keypoint_error(points, kps):
    """Independent detector-5 / landmarker-68 disagreement in inter-eye units."""
    if kps is None or len(kps) < 5 or len(points) != 68:
        return None
    kps = np.asarray(kps, np.float32)[:5,:2]
    if not np.isfinite(kps).all():
        return None
    iod = float(np.linalg.norm(kps[1]-kps[0]))
    if iod < 4:
        return None
    observed = np.array([points[36:42].mean(0), points[42:48].mean(0),
                         points[30], points[48], points[54]])
    return float(np.median(np.linalg.norm(observed-kps, axis=1))/iod)


def estimate_face(landmarker, image, rect, face_type='whole_face', margin=.4,
                  kps=None, det_angle=0, manual=False):
    """Try one normal crop; retry tighter crops only on suspicious landmarks."""
    from .pipeline import box_from_landmarks, facemesh_to_align_mat
    if face_type not in FACE_TYPES:
        face_type = 'whole_face'
    margins = [float(margin)]
    best = None
    for attempt, m in enumerate(margins):
        cropped = square_crop(image, rect, m)
        if cropped is None:
            continue
        crop, crop_rect = cropped
        angle = float(det_angle)
        if kps is not None and len(kps) >= 5:
            kp = np.asarray(kps)
            eye, mouth = kp[:2,:2].mean(0), kp[3:5,:2].mean(0)
            angle = math.degrees(math.atan2(eye[0]-mouth[0], -(eye[1]-mouth[1])))
        rot = None
        if abs(angle) > 30:
            ch, cw = crop.shape[:2]
            rot = cv2.getRotationMatrix2D((cw//2,ch//2), angle, 1.)
            crop = cv2.warpAffine(crop, rot, (cw,ch), flags=cv2.INTER_CUBIC)
        try:
            raw = landmarker.extract(crop)
            if raw is None or not len(raw):
                continue
            if isinstance(raw, np.ndarray) and raw.ndim == 1 and raw.size >= 204:
                pts = raw.reshape(-1,3)[-68:,:2].astype(np.float32).copy()
                pts = (pts+1.) * np.array([crop.shape[1]/2, crop.shape[0]/2])
            else:
                pts = np.asarray(raw[0],np.float32).copy()[:,:2]
            if pts.ndim != 2 or pts.shape[1] != 2 or not np.isfinite(pts).all():
                continue
            if rot is not None:
                pts = cv2.transform(pts[None], cv2.invertAffineTransform(rot))[0]
            pts += np.float32(crop_rect[:2])
            if len(pts) == 106:
                pts = landmark106to68(pts)
            elif len(pts) > 68 and len(pts) != 468:
                pts = pts[:68]
            if len(pts) not in (68,468):
                continue
            if len(pts) == 468:
                ok, reasons, score = True, [], 1.
                mat = facemesh_to_align_mat(pts, image.shape)
            else:
                ok, reasons, score = check(pts, rect)
                mat = get_transform_mat(pts, 256, FACE_TYPES[face_type])
            discrepancy = keypoint_error(pts, kps)
            if discrepancy is not None and discrepancy > .28:
                ok = False
                reasons = reasons + ['检测五点与五官标记点不一致']
            quality = {'ok': bool(ok), 'reasons': reasons, 'score': float(score),
                       'keypoint_error': discrepancy, 'attempts': attempt+1,
                       'version': ALIGNMENT_VERSION}
            box = box_from_landmarks(pts, expand=.12)
            face = {'face_rect': tuple(int(v) for v in box), 'crop_rect': crop_rect,
                    'detection_rect': tuple(float(v) for v in rect[:4]),
                    'detector_keypoints': None if kps is None else np.asarray(kps).tolist(),
                    'landmarks':pts.astype(np.float32), 'transform_mat':mat,
                    'out_size':256, 'face_type':face_type, 'face_type_enum':FACE_TYPES[face_type],
                    'alignment_quality':quality, '_manual': bool(manual)}
            cost = (0 if ok else 10) + (discrepancy if discrepancy is not None else 1-score)
            if best is None or cost < best[0]:
                best = cost, face
            if attempt == 0 and (not ok or (discrepancy is not None and discrepancy > .16)):
                margins.extend(x for x in (.05,.15) if abs(x-m) > .001)
            elif ok and (discrepancy is None or discrepancy <= .16):
                break
        except (ValueError, IndexError, cv2.error, TypeError):
            continue
    return best[1] if best else None
