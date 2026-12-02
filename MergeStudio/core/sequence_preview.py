"""Explicit asset/clip previews, without changing the legacy user's open video.

预览跟手的三层缓存（拖时间轴时每一帧都不该重算不必要的东西）：
- 计划缓存：compile_plan 的结果按文档摘要缓存，拖动不重展开时间线；
- 连接/句柄复用：VideoCapture 池 + 线程本地只读 sqlite 连接；
- 成品帧 LRU：同一帧反复请求（拖动往返、复核回看）直接命中。
"""
import base64
import hashlib
import json
import sqlite3
import threading
import time
import cv2
import numpy as np
from fractions import Fraction
from urllib.parse import quote
from .project_document import compile_plan

_lock=threading.Lock()
_activity=[0,0.0]        # frames being composed, time of the last request
_activity_lock=threading.Lock()
_detectors={}
_landmarkers={}
_predictors={}
_plan_cache={}
_frame_cache={}
_captures={}
_ro_conns_all=set()
_local=threading.local()
_MAX_PLANS = 4
_MAX_FRAMES = 16
_MAX_CAPTURES = 8
_MAX_PREDICTORS = 8


def invalidate_scan_results():
    """Scan evidence can change a compiled project without an edit revision."""
    with _lock:
        _plan_cache.clear()
        _frame_cache.clear()


def preview_cache_usage(*, clear=False):
    with _lock:
        count = len(_frame_cache)
        size = sum(len(image) + len(info.get('detectionImage') or '') for image, info in _frame_cache.values())
        if clear:
            _frame_cache.clear()
    return count, size


def _document_digest(document):
    return hashlib.sha1(json.dumps(document,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()


def _cached_plan(document):
    key=_document_digest(document)
    with _lock:
        plan=_plan_cache.get(key)
        if plan is not None:
            _plan_cache.pop(key, None)
            _plan_cache[key]=plan
            return key,plan
    plan=compile_plan(document)
    with _lock:
        while len(_plan_cache)>=_MAX_PLANS:
            _plan_cache.pop(next(iter(_plan_cache)))
        _plan_cache[key]=plan
    return key,plan


def _readonly_conn(job_id):
    """线程本地只读连接：预览逐帧调 faces_at，不再每次开/关 sqlite。"""
    from . import merge_diagnostics as diag
    conns=getattr(_local,'ro_conns',None)
    if conns is None:
        conns=_local.ro_conns={}
    key=(diag.job_path(job_id)/'analysis.sqlite').as_posix()
    conn=conns.get(key)
    healthy = False
    if conn is not None:
        try:
            healthy = conn.execute('SELECT 1').fetchone() is not None
        except Exception:
            healthy = False
    if not healthy:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
            _ro_conns_all.discard(conn)
        conn=sqlite3.connect('file:'+quote(key)+'?mode=ro',uri=True,check_same_thread=False)
        conns[key]=conn
        _ro_conns_all.add(conn)
    return conn


def _read_frame(video_path,source_frame):
    cap=_captures.get(video_path)
    if cap is None:
        while len(_captures)>=_MAX_CAPTURES:
            _, old_cap = _captures.popitem()
            try: old_cap.release()
            except Exception: pass
        cap=_captures[video_path]=cv2.VideoCapture(video_path)
    cap.set(cv2.CAP_PROP_POS_FRAMES,source_frame)
    ok,image=cap.read()
    if not ok:
        # 句柄可能失效：重开一次再试。
        try: cap.release()
        except Exception: pass
        cap=_captures[video_path]=cv2.VideoCapture(video_path)
        cap.set(cv2.CAP_PROP_POS_FRAMES,source_frame)
        ok,image=cap.read()
        if not ok:
            _captures.pop(video_path,None)
    return ok,image


def reset_caches():
    """清空预览缓存并释放视频句柄与只读连接（导出开始、测试收尾时调用）。

    Windows 上打开的 VideoCapture 会锁住视频文件，不清掉就无法删除/移动素材。
    """
    with _lock:
        _plan_cache.clear()
        _frame_cache.clear()
        for cap in _captures.values():
            try: cap.release()
            except Exception: pass
        _captures.clear()
        for conn in list(_ro_conns_all):
            try: conn.close()
            except Exception: pass
        _ro_conns_all.clear()
    conns=getattr(_local,'ro_conns',None)
    if conns:
        conns.clear()


def predictor_for(model):
    from MergeStudio.api.media_library import resolve_model
    from .model_loader import model_loader
    from .identity_policy import model_id
    from pathlib import Path
    path=resolve_model(model)
    if not path:
        candidates=[p for p in model_loader.snapshot_paths() if model_id(p)==model or Path(p).stem==model]
        if len(candidates)!=1:
            raise ValueError('找不到所选模型，请重新选择')
        path=Path(candidates[0])
    key=str(path)
    if key in _predictors:
        return _predictors[key]
    session=model_loader.load_model(str(path))
    inp=session.get_inputs()[0]
    nchw=inp.shape[1] in (1,3)
    size=inp.shape[2] if nchw else inp.shape[1]
    if not isinstance(size,int):
        raise ValueError('模型输入尺寸未知')
    def predict(image):
        image=cv2.resize(image,(size,size),interpolation=cv2.INTER_LANCZOS4).astype(np.float32)
        tensor=np.transpose(image,(2,0,1))[None] if nchw else image[None]
        outputs=session.run(None,{inp.name:tensor})
        images=[]
        masks=[]
        for output in outputs:
            value=np.asarray(output)[0]
            if value.ndim==3 and value.shape[0] in (1,3) and value.shape[-1] not in (1,3):
                value=np.transpose(value,(1,2,0))
            if value.ndim==3 and value.shape[-1]==3:
                images.append(value)
            else:
                masks.append(np.squeeze(value))
        if not images:
            raise ValueError('模型没有三通道人脸输出')
        return images[0],masks[0] if masks else None,masks[1] if len(masks)>1 else None
    while len(_predictors)>=_MAX_PREDICTORS:
        _predictors.pop(next(iter(_predictors)))
    _predictors[key]=(predict,size)
    return predict,size


def render_frame(document,frame_idx,inspect_faces=False,source_geometry=False,on_faces=None,repair=None):
    with _activity_lock:
        _activity[0]+=1
        _activity[1]=time.monotonic()
    try:
        return _render_frame(document,frame_idx,inspect_faces,source_geometry,on_faces,repair)
    finally:
        with _activity_lock:
            _activity[0]-=1
            _activity[1]=time.monotonic()


def preview_busy():
    """A preview frame is being composed, or was asked for a moment ago.

    Background work that shares the graphics card (the face coverage scan) waits for
    this instead of slowing the preview down.
    """
    with _activity_lock:
        return _activity[0]>0 or time.monotonic()-_activity[1]<.35


def _merge_target_rects(faces):
    rects = []
    for face in faces:
        if face.get('identity', {}).get('status') != 'matched':
            continue
        x, y, right, bottom = map(int, face.get('face_rect', face.get('rect')))
        if right > x and bottom > y:
            rects.append([x, y, right, bottom])
    return sorted(rects, key=lambda rect: (rect[2]-rect[0])*(rect[3]-rect[1]), reverse=True)


def _render_frame(document,frame_idx,inspect_faces=False,source_geometry=False,on_faces=None,repair=None):
    from .detector.factory import DetectorFactory,LandmarkFactory
    from .merge_diagnostics import detect_evidence
    from .preview_identity import prepare
    from .config import MergerConfigMasked
    from . import merger
    from types import SimpleNamespace
    from xlib.onnxruntime import get_cpu_device_info
    doc_digest,plan=_cached_plan(document)
    if not 0<=frame_idx<plan['totalFrames']:
        raise ValueError('播放头超出成片范围')
    row=next(r for r in plan['rows'] if r['sequenceIn']<=frame_idx<r['sequenceIn']+r['durationFrames'])
    source_frame=min(row['sourceOut']-1,row['sourceIn']+int(Fraction(row.get('sourcePhase','0'))+Fraction(frame_idx-row['sequenceIn'])*Fraction(row['sourceFps'])/Fraction(plan['settings']['fps'])))
    repair_state = None
    if repair:
        from .analysis_jobs import preview_state
        repair_state = preview_state(repair[0], repair[1], row['video_path'], source_frame)
    # Repairs are scoped to the source under the playhead, including repeated or mixed clips.
    from . import repair_store
    if repair_state is not None:
        repair_revision = repair_state['revision']
    else:
        try: repair_revision = repair_store.read(row['video_path'])['revision']
        except Exception: repair_revision = 0
    cache_key=(doc_digest,frame_idx,bool(inspect_faces),repair_revision,bool(source_geometry),tuple(repair) if repair else None)
    with _lock:
        hit=_frame_cache.get(cache_key)
    if hit is not None:
        if on_faces is not None:
            on_faces(_merge_target_rects(hit[1]['faces']) if row['mode']=='swap' else [])
        return hit
    with _lock:
        ok,image=_read_frame(row['video_path'],source_frame)
        if not ok:
            raise ValueError('无法读取源帧')
        detection_image=image.copy()
        info=dict(clipId=row['clipId'],sourceFrame=source_frame,sequenceFrame=frame_idx,faces=[])
        if row['mode']=='swap' or inspect_faces:
            from MergeStudio.api.routes_preview import _config_from_dict, get_xseg_extractor
            cfg=_config_from_dict(row['config'])
            if row.get('identity_plan'):
                from .identity_plan import faces_at
                faces=faces_at(row['identity_plan'],source_frame,row['face_model_map'],
                               row.get('identity_decisions'),row.get('identity_policy'),
                               conn=_readonly_conn(row['identity_plan']['jobId']))
                from .merge_diagnostics import records
                info['frameStatus']=records(row['identity_plan']['jobId'],source_frame,source_frame)[0]['status']
                req=SimpleNamespace(face_model_map={i:f['identity']['model'] for i,f in enumerate(faces) if f['identity'].get('model')})
            else:
                device=get_cpu_device_info()
                device._intra_threads=2
                detector=_detectors.setdefault(plan['detector'],None)
                if detector is None:
                    detector=_detectors[plan['detector']]=DetectorFactory.create(plan['detector'],device)
                landmarker=_landmarkers.setdefault(plan['landmarker'],None)
                if landmarker is None:
                    landmarker=_landmarkers[plan['landmarker']]=LandmarkFactory.create(plan['landmarker'],device)
                from MergeStudio.api.routes_preview import _config_from_dict, get_xseg_extractor
                cfg=_config_from_dict(row['config'])
                # Same detector input geometry as the export worker. Preview-only
                # scaling changed landmark acceptance around quality thresholds.
                scale=min(1.,720/image.shape[0])
                working=cv2.resize(image,None,fx=scale,fy=scale) if scale<1 else image
                angles=next((r.get('angles',[0]) for r in row.get('angle_segments',[]) if r['start']<=source_frame<=r['end']),[0])
                faces,evidence=detect_evidence(detector,landmarker,working,face_type_str=cfg.face_type,
                                              margin=row['config'].get('face_margin',.4),detection_angles=angles)
                if evidence.get('error'):
                    raise RuntimeError(evidence['error'])
                for face in faces:
                    if scale<1:
                        face['face_rect']=tuple(int(v/scale) for v in face['face_rect'])
                        face['landmarks']=face['landmarks']/scale
                # Explicit references, shared identity policy: an uncertain face stays original.
                from .export_pipeline import threshold_for_frame
                req=SimpleNamespace(person_mode=row.get('person_mode'),identity_scope=row.get('identity_scope', 'selected'),identity_references=row['face_db'],
                                    identity_models=row['face_model_map'],identity_threshold=threshold_for_frame(source_frame,plan['identityThreshold'],row.get('identity_threshold_ranges')),selected_faces=[])
                if row['mode']=='original':
                    req.person_mode='unknown';req.identity_scope='selected';req.identity_models={k:'' for k in row['face_model_map']}
                elif req.identity_scope=='selected' and not row['face_db']: req.person_mode='unknown'
                faces=prepare(row['video_path'],source_frame,image,faces,req,evidence,repair_state=repair_state)
            from .sequence_identity import excluded
            for face in faces:
                if excluded(source_frame,face['face_rect'],row.get('identity_exclusions',{})):
                    face['identity']=dict(status='manual_ignored',assignment_source='sequence_ignore')
            if on_faces is not None:
                on_faces(_merge_target_rects(faces) if row['mode']=='swap' else [])
            original=image.copy()
            canvas=image.astype(np.float32)/255
            coverage=np.zeros(image.shape[:2],np.float32)
            for index,face in enumerate(faces):
                if face.get('embedding') is None and face.get('alignment_quality',{}).get('ok',True):
                    from .export_pipeline import _identity_crop
                    from .face_embedder import compute_embedding
                    try: face['embedding']=compute_embedding(_identity_crop(original,face['landmarks'])).tolist()
                    except Exception: pass
                identity=face.get('identity',{})
                from urllib.parse import urlencode
                rect=list(face['face_rect'])
                info['faces'].append(dict(rect=rect,landmarks=np.asarray(face['landmarks']).tolist(),identity=identity,face_idx=face.get('face_idx',index),embedding=face.get('embedding'),alignment_quality=face.get('alignment_quality',{}),
                    thumb_url='/api/sequence/face?'+urlencode(dict(path=row['video_path'],frame=source_frame,rect=','.join(map(str,rect))))))
                if face.get('geometry_source'):
                    info['faces'][-1]['geometry_source'] = face['geometry_source']
                x,y,right,bottom=map(int,rect)
                cv2.rectangle(detection_image,(x,y),(right,bottom),(220,220,220),1)
                if identity['status'] != 'matched':
                    continue
                model = req.face_model_map.get(index) or row.get('default_model', '')
                if not model:
                    raise ValueError('已匹配的人物缺少合成模型')
                predict,size=predictor_for(model)
                result,mask=merger.MergeMaskedFace(original.copy(),face['landmarks'],cfg,predict,
                                                   xseg_256_extract_func=get_xseg_extractor(row['config'].get('seg_mode','model')),
                                                   input_size=size)
                alpha=mask.astype(np.float32)/255
                if alpha.ndim==3:
                    alpha=alpha[:,:,0]
                alpha=alpha*(1-coverage)
                if np.any(alpha):
                    info['faces'][-1]['applied_model'] = model
                canvas=canvas*(1-alpha[:,:,None])+(result.astype(np.float32)/255)*alpha[:,:,None]
                coverage=np.maximum(coverage,alpha)
            changed = coverage > 0
            image[changed] = np.clip(canvas[changed]*255,0,255).astype(np.uint8)
        if source_geometry:
            height, width = image.shape[:2]
            info['sourceGeometry'] = True
        else:
            width, height = plan['settings']['width'], plan['settings']['height']
        ratio = 1 if source_geometry else min(1280 / width, 720 / height, 1.)
        width, height = max(2, round(width * ratio)), max(2, round(height * ratio))
        if source_geometry:
            image_width, image_height = width, height
        else:
            scale = min(width / image.shape[1], height / image.shape[0])
            image_width = max(1, round(image.shape[1] * scale))
            image_height = max(1, round(image.shape[0] * scale))
        resized = cv2.resize(image, (image_width, image_height))
        top, left = (height - image_height) // 2, (width - image_width) // 2
        fitted = np.zeros((height, width, 3), np.uint8)
        fitted[top:top + image_height, left:left + image_width] = resized
        if row.get('identity_plan'):
            shown = np.zeros_like(fitted)
            shown[top:top + image_height, left:left + image_width] = cv2.resize(detection_image, (image_width, image_height))
            _,det_jpeg=cv2.imencode('.jpg',shown,[cv2.IMWRITE_JPEG_QUALITY,88])
            info['detectionImage']='data:image/jpeg;base64,'+base64.b64encode(det_jpeg).decode()
        ok,jpeg=cv2.imencode('.jpg',fitted,[cv2.IMWRITE_JPEG_QUALITY,85 if source_geometry else 88])
        if not ok:
            raise ValueError('预览编码失败')
        rendered=('data:image/jpeg;base64,'+base64.b64encode(jpeg).decode(),info)
        while len(_frame_cache)>=_MAX_FRAMES:
            _frame_cache.pop(next(iter(_frame_cache)))
        _frame_cache[cache_key]=rendered
        return rendered
