"""Source-bound observations and appearance tracks; never edits the sequence."""
import math
import threading
import uuid
import cv2
import numpy as np
from .no_face_scan import NoFaceScanner, ScanCancelled, wait_for_no_face_scan

VERSION = 'sequence-people-3-observations'


def track_id(video, frame, rect):
    # Re-analysis of unchanged media retains human assignments. Version changes
    # deliberately invalidate the association instead of guessing an identity.
    from .project_document import fingerprint
    key = fingerprint(video)+':'+VERSION+':'+str(frame)+':'+','.join(str(round(v, 2)) for v in rect)
    return uuid.uuid5(uuid.NAMESPACE_URL, key).hex


def overlap(a, b):
    left, top = max(a[0],b[0]), max(a[1],b[1])
    right, bottom = min(a[2],b[2]), min(a[3],b[3])
    intersection = max(0,right-left)*max(0,bottom-top)
    return intersection / max(1,(a[2]-a[0])*(a[3]-a[1])+(b[2]-b[0])*(b[3]-b[1])-intersection)


def scan_video(video, stop, progress, known_faces=None):
    from .detector.factory import DetectorFactory, LandmarkFactory
    from .detector.pipeline import align_from_rect
    from .face_embedder import compute_embedding, identity_crop as _identity_crop
    from .no_face_scan import iter_frames
    from xlib.onnxruntime import get_cpu_device_info
    def checkpoint():
        wait_for_no_face_scan(stop)
        if stop.is_set():
            raise ScanCancelled()
    checkpoint()
    device = get_cpu_device_info()
    device._intra_threads = 2
    detector = DetectorFactory.create('TinyMog', device)
    landmarker = LandmarkFactory.create('insightface-2d106det', device)
    tracks, active, ranges, shots = [], [], [], []
    last_small = None
    sample_interval = None
    total = fps = 0
    for frame, image, fps, total in iter_frames(video, stop, progress, checkpoint=checkpoint):
        if sample_interval is None:
            sample_interval = max(1,round(fps*.5))
        if image is None:
            ranges.append(dict(start=frame,end=total-1,status='decode_failed',count=None,trackIds=[]))
            break
        scale = min(1.,720/max(image.shape[:2]))
        working = cv2.resize(image,None,fx=scale,fy=scale) if scale<1 else image
        small = cv2.resize(working,(32,32)).astype(np.float32)/255
        # A conservative cut proposal resets motion matching; it does not establish identity.
        if last_small is not None and float(np.mean(np.abs(small-last_small)))>.28:
            active=[]
            shots.append(frame)
        last_small=small
        status, count, raw_count, current_ids = 'not_detected',0,None,[]
        try:
            boxes=detector.extract(working,threshold=.4,min_face_size=12)[0]
            raw_count=len(boxes)
            used=set()
            count=0
            for box in boxes:
                rect=list(map(float,box[:4]))
                options=sorted(((overlap(rect,t['_box']),t['id'],t) for t in active
                                if t['id'] not in used and frame-t['_last']<=round(fps*.8)),key=lambda x:x[0],reverse=True)
                track=options[0][2] if options and options[0][0]>.25 else None
                need_sample=track is None or frame-track.get('_sample',-sample_interval)>=sample_interval
                faces=[]
                if len(boxes)>1 or need_sample:
                    faces=align_from_rect(landmarker,working,rect)
                    if len(faces)!=1 or not faces[0].get('alignment_quality',{}).get('ok',True):
                        continue
                if track is None:
                    track=dict(id=track_id(video,frame,rect),start=frame,end=frame,references=[],samples=[],observations=[],_box=rect,_last=frame,_sample=-sample_interval)
                    tracks.append(track)
                    active.append(track)
                track.update(end=frame,_box=rect,_last=frame)
                used.add(track['id'])
                current_ids.append(track['id'])
                count+=1
                if need_sample and faces:
                    track['_sample']=frame
                    try:
                        vector=compute_embedding(_identity_crop(working,faces[0]['landmarks']))
                        if not np.isfinite(vector).all() or np.linalg.norm(vector)<=0:
                            raise ValueError('Invalid identity embedding')
                        vector=vector/np.linalg.norm(vector)
                        refs=track['references']
                        score=max((float(vector@np.asarray(r['embedding'])) for r in refs),default=None)
                        if score is not None and score<.35:
                            # A motion link must not silently absorb a conflicting appearance
                            # into a user's future reference set. Keep both reviewable.
                            track['end']=frame-1
                            active=[item for item in active if item is not track]
                            used.discard(track['id'])
                            track=dict(id=track_id(video,frame,rect),start=frame,end=frame,references=[],samples=[],observations=[],_box=rect,_last=frame,_sample=frame)
                            tracks.append(track)
                            active.append(track)
                            current_ids[-1]=track['id']
                            used.add(track['id'])
                            refs,score=track['references'],None
                        track['samples'].append(dict(frame=frame,score=score))
                        if len(refs)<5 and (not refs or max(float(vector@np.asarray(r['embedding'])) for r in refs)<.9):
                            refs.append(dict(frame=frame,rect=[v/scale for v in rect],embedding=vector.tolist()))
                    except Exception:
                        track['samples'].append(dict(frame=frame,score=None))
                track['observations'].append(dict(frame=frame,rect=[v/scale for v in rect]))
            status='simultaneous_faces' if count>1 else 'identity_pending' if count==1 else 'alignment_failed' if boxes else 'not_detected'
        except Exception:
            status,count='processing_failed',None
        # These are observations, never user clip boundaries.
        key=(status,count,raw_count,tuple(current_ids))
        if ranges and ranges[-1]['_key']==key and ranges[-1]['end']==frame-1:
            ranges[-1]['end']=frame
        else:
            ranges.append(dict(start=frame,end=frame,status=status,count=count,rawCount=raw_count,trackIds=current_ids,_key=key))
        active=[t for t in active if frame-t['_last']<=round(fps*.8)]
    for row in ranges:
        row.pop('_key',None)
    for track in tracks:
        for key in list(track):
            if key.startswith('_'):
                track.pop(key)
        track['suggestions']=[]
        if track['references']:
            v=np.asarray(track['references'][0]['embedding'])
            for other in tracks:
                if other is track or not other['references'] or not (other['end']<track['start'] or other['start']>track['end']):
                    continue
                score=max(float(v@np.asarray(r['embedding'])) for r in other['references'])
                if score>=.5:
                    track['suggestions'].append(dict(trackId=other['id'],score=score))
            track['suggestions']=sorted(track['suggestions'],key=lambda x:x['score'],reverse=True)[:3]
    return dict(total=total,fps=fps,ranges=ranges,tracks=tracks,shots=shots,scan_version=VERSION,
                detector='TinyMog + 106 landmarks + ArcFace CPU',unknown=sum(r['end']-r['start']+1 for r in ranges if r['status']!='simultaneous_faces'))


scanner=NoFaceScanner(scan_video,version=VERSION)
