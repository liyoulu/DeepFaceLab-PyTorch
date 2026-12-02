"""Bounded detector confirmation for a face missing from an existing track.

This recovers geometry only. Identity matching remains a separate export stage.
Models are lazy, full-frame fallback is shared by all tracks in one frame, and
ambiguous associations are rejected rather than resolved by detection order.
"""
import numpy as np

from .alignment import FACE_TYPES
from .pipeline import box_from_landmarks, detect_and_align


class MissingFaceRecovery:
    def __init__(self, detector, landmarker):
        self.detector = detector
        self.landmarker = landmarker
        self.backup = None
        self.backup_error = ''
        self.begin_frame()

    def begin_frame(self):
        self.full = None
        self.attempts = 0
        self.events = []

    def _backup(self):
        if self.backup is None and not self.backup_error:
            try:
                from .factory import DetectorFactory
                from xlib.onnxruntime import get_cpu_device_info
                device = get_cpu_device_info()
                device._intra_threads = 2
                self.backup = DetectorFactory.create('RetinaFace_10g', device)
            except Exception as error:
                self.backup_error = f'{type(error).__name__}: {error}'
        return self.backup

    @staticmethod
    def _choose(faces, predicted, existing):
        from .temporal import disagreement, stable_region_error
        candidates = []
        for face in faces:
            points = np.asarray(face['landmarks'], np.float32)
            if points.shape != (68, 2) or not np.isfinite(points).all():
                continue
            if not face.get('alignment_quality', {}).get('ok', False):
                continue
            if disagreement(predicted, points) > .18 or stable_region_error(predicted, points) > .18:
                continue
            # Another reliable detection already owns this location.
            if any(len(f['landmarks']) == 68 and f.get('alignment_quality', {}).get('ok', True) and
                   disagreement(points, np.asarray(f['landmarks'])) < .25 for f in existing):
                continue
            candidates.append(face)
        return candidates[0] if len(candidates) == 1 else None

    def __call__(self, image, predicted, face_type, existing):
        if self.attempts >= 2:
            self.events.append({'status': 'unresolved', 'reason': 'frame_retry_budget'})
            return None
        self.attempts += 1
        event = {'status': 'unresolved', 'reason': 'no_verified_detection'}
        self.events.append(event)
        rect = box_from_landmarks(predicted, expand=.65)
        h, w = image.shape[:2]
        x0, y0 = max(0, int(rect[0])), max(0, int(rect[1]))
        x1, y1 = min(w, int(np.ceil(rect[2]))), min(h, int(np.ceil(rect[3])))
        if x1 - x0 < 16 or y1 - y0 < 16:
            event['reason'] = 'outside_image'
            return None
        crop = image[y0:y1, x0:x1]

        def local(detector):
            try:
                faces = detect_and_align(detector, self.landmarker, crop, face_type, pad_fraction=0)
            except Exception as error:
                event.setdefault('local_errors', []).append(f'{type(error).__name__}: {error}')
                return []
            for face in faces:
                face['landmarks'] = np.asarray(face['landmarks']) + [x0, y0]
                face['face_rect'] = (np.asarray(face['face_rect']) + [x0, y0, x0, y0]).tolist()
                if face.get('detector_keypoints') is not None:
                    face['detector_keypoints'] = np.asarray(face['detector_keypoints']) + [x0, y0]
            return faces

        try:
            candidate = self._choose(local(self.detector), predicted, existing)
            source = 'primary_roi'
            if candidate is None:
                backup = self._backup()
                if backup is not None:
                    candidate = self._choose(local(backup), predicted, existing)
                    source = 'backup_roi'
                    if candidate is None:
                        if self.full is None:
                            self.full = []  # A failed full pass also consumes the frame budget.
                            self.full = detect_and_align(backup, self.landmarker, image, face_type, pad_fraction=0)
                        candidate = self._choose(self.full, predicted, existing)
                        source = 'backup_full'
                elif self.backup_error:
                    event['reason'] = 'backup_unavailable'
                    event['error'] = self.backup_error
            if candidate is None:
                return None
            from facelib.LandmarksProcessor import get_transform_mat
            candidate = dict(candidate)
            candidate['alignment_quality'] = dict(candidate['alignment_quality'], recovery=source)
            candidate['transform_mat'] = get_transform_mat(
                candidate['landmarks'], candidate.get('out_size', 256), FACE_TYPES.get(face_type, FACE_TYPES['whole_face']))
            event.update(status='recovered', source=source)
            return candidate
        except Exception as error:
            event.update(reason='retry_failed', error=f'{type(error).__name__}: {error}')
            return None
