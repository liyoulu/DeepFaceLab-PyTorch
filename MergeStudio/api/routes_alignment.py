"""Edit a trusted keyframe; propagate with independent per-frame verification."""
import asyncio
import os
import cv2
import numpy as np
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from MergeStudio.core import alignment_corrections as store

router = APIRouter()


class CorrectionRequest(BaseModel):
    frame_idx: int = Field(ge=0)
    face_idx: int = Field(default=0, ge=0, le=15)
    landmarks: list
    radius: int = Field(default=15, ge=0, le=90)
    detector: str = 'RetinaFace_10g'
    landmarker: str = 'insightface-2d106det'
    face_type: str = 'whole_face'
    video_path: str = ''


def propagate(video, req):
    from MergeStudio.core.detector.tracking import track_landmarks
    from MergeStudio.core.detector.pipeline import detect_and_align
    from MergeStudio.core.detector.factory import DetectorFactory, LandmarkFactory, get_device_info
    from MergeStudio.core.detector.quality import check
    anchor = np.asarray(req.landmarks,np.float32)
    store.face_from_points(anchor,req.face_type)
    cap = cv2.VideoCapture(video)
    if not cap.isOpened(): raise ValueError('无法读取原视频')
    count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    if req.frame_idx >= count:
        cap.release(); raise ValueError('关键帧超过视频长度')
    start, end = max(0,req.frame_idx-req.radius), min(count-1,req.frame_idx+req.radius)
    cap.set(cv2.CAP_PROP_POS_FRAMES,start)
    frames = {}; scale = 1.
    try:
        for idx in range(start,end+1):
            ok, frame = cap.read()
            if not ok: break
            scale = min(1.,960/frame.shape[1])
            frames[idx] = cv2.resize(frame,None,fx=scale,fy=scale) if scale < 1 else frame
    finally:
        cap.release()
    if req.frame_idx not in frames: raise ValueError('无法读取关键帧')
    updates = {req.frame_idx:[{'face_idx':req.face_idx,'landmarks':anchor.tolist(),
                             'source':'manual','anchor':req.frame_idx}]}
    stopped = {}
    if req.radius:
        device = get_device_info()
        det = DetectorFactory.create(req.detector,device)
        lm = LandmarkFactory.create(req.landmarker,device)
        for direction in (-1,1):
            prev_idx = req.frame_idx; pts = anchor*scale; misses = 0
            for step in range(1,req.radius+1):
                idx = req.frame_idx+direction*step
                if idx not in frames: break
                a = cv2.cvtColor(frames[prev_idx],cv2.COLOR_BGR2GRAY)
                b = cv2.cvtColor(frames[idx],cv2.COLOR_BGR2GRAY)
                change = np.abs(cv2.resize(a,(64,36)).astype(float)-cv2.resize(b,(64,36))).mean()
                if change > 50:
                    stopped[str(direction)] = {'frame':idx,'reason':'镜头或画面发生明显变化'}; break
                result = track_landmarks(a,b,pts)
                if result is None:
                    stopped[str(direction)] = {'frame':idx,'reason':'可靠跟踪点不足'}; break
                tracked, ratio, fb = result
                if ratio < .7 or not check(tracked)[0]:
                    stopped[str(direction)] = {'frame':idx,'reason':'五官跟踪质量不足'}; break
                fresh = [f for f in detect_and_align(det,lm,frames[idx],req.face_type)
                         if f.get('alignment_quality',{}).get('ok',False)]
                iod = max(4.,float(np.linalg.norm(tracked[36:42].mean(0)-tracked[42:48].mean(0))))
                if fresh:
                    candidate = min(fresh,key=lambda f:np.linalg.norm(f['landmarks'].mean(0)-tracked.mean(0)))
                    error = np.median(np.linalg.norm(candidate['landmarks']-tracked,axis=1))/iod
                    if error > .2:
                        stopped[str(direction)] = {'frame':idx,'reason':'跟踪与独立五官重估不一致'}; break
                    reference = np.asarray(candidate['landmarks']).copy()
                    tracked = .7*tracked + .3*candidate['landmarks']
                    misses = 0
                else:
                    reference = tracked.copy()
                    misses += 1
                    if misses > 3:
                        stopped[str(direction)] = {'frame':idx,'reason':'连续帧无法独立验证五官'}; break
                updates[idx] = [{'face_idx':req.face_idx,'landmarks':(tracked/scale).tolist(),
                                 'reference_landmarks':(reference/scale).tolist(),
                                 'source':'propagated','anchor':req.frame_idx}]
                pts = tracked; prev_idx = idx
    existing = store.read(video)
    accepted = {}
    for idx, rows in updates.items():
        old = existing.get(str(idx),[])
        if idx == req.frame_idx:
            accepted[idx] = [r for r in old if r.get('face_idx',0)!=req.face_idx]+rows
        else:
            target, safe = store.propagated_target(rows[0], old)
            if not safe or (target is not None and old[target].get('source') == 'manual'):
                continue
            row = dict(rows[0])
            if target is None:
                row['face_idx'] = max((r.get('face_idx',0) for r in old),default=-1)+1
                accepted[idx] = old+[row]
            else:
                row['face_idx'] = old[target].get('face_idx',0)
                accepted[idx] = [row if i==target else r for i,r in enumerate(old)]
    store.save(video,accepted)
    return {'saved_frames':len(accepted),'frames':sorted(accepted),'stopped':stopped}


@router.post('/alignment/correct')
async def correct(req: CorrectionRequest):
    from . import routes_preview as rp
    video = rp._current_video
    if video is None: raise HTTPException(400,'请先打开视频')
    if req.video_path and os.path.normcase(os.path.abspath(req.video_path)) != os.path.normcase(os.path.abspath(video)):
        raise HTTPException(409,'视频已切换，请重新打开校正面板')
    try:
        result = await asyncio.get_running_loop().run_in_executor(None,propagate,video,req)
    except ValueError as exc:
        raise HTTPException(400,str(exc))
    # 旧预览缓存已随旧流退役；对齐校正在项目流经消费期叠加生效。
    return dict(result,status='ok',video=video)


@router.delete('/alignment/correct/{frame_idx}')
async def remove(frame_idx: int, face_idx: int = 0):
    from . import routes_preview as rp
    if rp._current_video is None: raise HTTPException(400,'请先打开视频')
    frames = store.read(rp._current_video)
    updates = {idx:[r for r in rows if not (r.get('anchor') == frame_idx and r.get('face_idx',0) == face_idx)]
               for idx,rows in frames.items()}
    store.save(rp._current_video,updates)
    return {'status':'ok'}
