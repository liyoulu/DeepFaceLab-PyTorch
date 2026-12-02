"""Consecutive-frame cross-check, with bounded image-based re-estimation.

Flow is a competing hypothesis, never ground truth. Seeking, shot changes and
weak tracks reset it. Recovered frames cannot chain indefinitely.
"""
import threading
import cv2
import numpy as np
from .tracking import track_landmarks
from .alignment import estimate_face, keypoint_error
from .pipeline import box_from_landmarks


def disagreement(a, b):
    iod = max(4.,float(np.linalg.norm(a[36:42].mean(0)-a[42:48].mean(0))))
    return float(np.median(np.linalg.norm(a-b,axis=1))/iod)


def stable_region_error(a, b):
    iod = max(4.,float(np.linalg.norm(a[36:42].mean(0)-a[42:48].mean(0))))
    error = np.linalg.norm(a-b,axis=1)/iod
    return max(float(error[start:end].mean()) for start,end in [(27,36),(36,42),(42,48)])


def landmark_continuity(previous, current):
    """Remove overall pose/scale/translation, then inspect feature trajectories.

    A global median can hide one entire misplaced eye or nose, so stable facial
    regions also have their own residuals. Mouth motion alone is not an error.
    """
    a,b = np.asarray(previous,np.float32),np.asarray(current,np.float32)
    iod = max(4.,float(np.linalg.norm(b[36:42].mean(0)-b[42:48].mean(0))))
    stable = np.arange(27,48)
    transform,_ = cv2.estimateAffinePartial2D(a[stable],b[stable],method=cv2.RANSAC,
        ransacReprojThreshold=max(1.,iod*.06),maxIters=500)
    if transform is None:
        return {'local_jump':True,'reason':'五官点组无法建立连续变换'}
    predicted = cv2.transform(a[None],transform)[0]
    error = np.linalg.norm(predicted-b,axis=1)/iod
    regions = {name:float(error[start:end].mean()) for name,start,end in
               [('left_eye',36,42),('right_eye',42,48),('nose',27,36),('mouth',48,68)]}
    stable_max = max(regions[k] for k in ('left_eye','right_eye','nose'))
    return {'local_jump':bool(stable_max>.18), 'regions':regions,
            'center_step':float(np.linalg.norm(b.mean(0)-a.mean(0))/iod),
            'scale':float(np.linalg.norm(transform[0,:2])),
            'rotation_degrees':float(np.degrees(np.arctan2(transform[1,0],transform[0,0])))}


class TemporalAlignmentGuard:
    def __init__(self):
        self.lock = threading.RLock()
        self.previous = None

    def check(self, idx, image, faces, landmarker, face_type='whole_face', key=None, recovery=None):
        with self.lock:
            h,w = image.shape[:2]
            scale = min(1.,960/w)
            gray = cv2.cvtColor(image,cv2.COLOR_BGR2GRAY)
            if scale < 1:
                gray = cv2.resize(gray,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA)
            result = list(faces)
            prev = self.previous
            compatible = (prev is not None and prev['key']==key and
                          abs(idx-prev['idx'])==1 and gray.shape==prev['gray'].shape)
            if compatible:
                change = np.abs(cv2.resize(gray,(64,36)).astype(float)-
                                cv2.resize(prev['gray'],(64,36))).mean()
                compatible = change <= 50
            used = set()
            if compatible:
                for old in prev['faces']:
                    if old.get('_temporal_age',0) >= 3 or len(old['landmarks'])!=68:
                        continue
                    flow = track_landmarks(prev['gray'],gray,old['landmarks']*scale)
                    if flow is None or flow[1] < .75:
                        continue
                    predicted = flow[0]/scale
                    candidates = [(disagreement(predicted,np.asarray(f['landmarks'])),i)
                                  for i,f in enumerate(result) if i not in used and len(f['landmarks'])==68]
                    error,match = min(candidates) if candidates else (float('inf'),None)
                    if match is not None and result[match].get('_correction'):
                        used.add(match)
                        continue
                    motion = landmark_continuity(old['landmarks'],result[match]['landmarks']) if match is not None else None
                    if motion is not None:
                        result[match].setdefault('alignment_quality',{})['point_continuity'] = motion
                    if (match is not None and error <= .2 and not motion['local_jump'] and
                            result[match].get('alignment_quality',{}).get('ok',True)):
                        used.add(match)
                        result[match].setdefault('alignment_quality',{})['temporal'] = 'consistent'
                        continue
                    # Trust a strong, independent detector-5 match over a stale flow track.
                    if match is not None and error < .75:
                        quality = result[match].get('alignment_quality',{})
                        kp_error = quality.get('keypoint_error')
                        if quality.get('ok') and kp_error is not None and kp_error <= .16 and not motion['local_jump']:
                            quality['temporal'] = 'flow_disagrees_with_detector'
                            used.add(match)
                            continue
                    rect = box_from_landmarks(predicted,expand=.05)
                    fresh = estimate_face(landmarker,image,rect,face_type,margin=.05)
                    trusted = (fresh is not None and fresh['alignment_quality']['ok'] and
                               disagreement(predicted,fresh['landmarks']) <= .18 and
                               stable_region_error(predicted,fresh['landmarks']) <= .18)
                    if trusted and match is not None and error < .75:
                        kp_error = keypoint_error(fresh['landmarks'],result[match].get('detector_keypoints'))
                        trusted = kp_error is None or kp_error <= .28
                    if recovery is not None and (not trusted or match is None or error >= .75):
                        # Confirm missing geometry with an actual detector. Never
                        # replace a neighbouring person merely because it is nearest.
                        existing = [f for j,f in enumerate(result) if j != match or error >= .75]
                        verified = recovery(image, predicted, face_type, existing)
                        if verified is not None:
                            fresh, trusted = verified, True
                        elif match is None or error >= .75:
                            trusted = False
                    if trusted:
                        fresh['_temporal_age'] = old.get('_temporal_age',0)+1
                        fresh['alignment_quality']['temporal'] = 'reestimated'
                        fresh['alignment_quality']['point_continuity_before'] = motion
                        if match is not None and error < .75:
                            result[match] = fresh; used.add(match)
                        else:
                            result.append(fresh);used.add(len(result)-1)
                    elif match is not None and error < .75:
                        q = result[match].setdefault('alignment_quality',{})
                        q.update(ok=False,temporal='unresolved')
                        q['reasons'] = q.get('reasons',[])+['连续帧五官位置不一致，自动重估未通过']
            self.previous = {'key':key,'idx':idx,'gray':gray,
                'faces':[f for f in result if f.get('alignment_quality',{}).get('ok',True)]}
            return result
