import cv2
import numpy as np
from pathlib import Path
from fastapi import APIRouter, HTTPException
from MergeStudio.api.schemas import CutSegment
from MergeStudio.core.detector.pipeline import detect_and_align
from MergeStudio.core.detector.factory import DetectorFactory, LandmarkFactory, get_device_info
from pydantic import BaseModel

router = APIRouter()

_cut_segments = []


class NoFaceScanRequest(BaseModel):
    video_path: str
    fingerprint: str = ''


@router.post('/timeline/no-face-scan')
def start_no_face_scan(req: NoFaceScanRequest):
    from MergeStudio.api.routes_preview import _current_video, _get_cache_dir
    from MergeStudio.core.no_face_scan import scanner, ScanBusy
    try:
        path = Path(req.video_path).resolve()
        if req.fingerprint:
            from MergeStudio.core.project_document import fingerprint
            if fingerprint(path) != req.fingerprint:
                raise HTTPException(409, '素材已改变，请重新链接后扫描')
        elif not _current_video or path != Path(_current_video).resolve():
            raise HTTPException(409, '当前视频已改变，请重新打开后扫描')
        return scanner.start(str(path), _get_cache_dir() / 'no-face-scans')
    except ScanBusy as error:
        raise HTTPException(409, str(error), headers={'Retry-After': '1'}) from error
    except RuntimeError as error:
        raise HTTPException(409, str(error)) from error
    except OSError as error:
        raise HTTPException(400, '源视频不可用') from error


@router.post('/timeline/no-face-scan/forget')
def forget_no_face_scan(req: NoFaceScanRequest):
    from MergeStudio.api.routes_preview import _current_video
    from MergeStudio.core.no_face_scan import scanner, ScanBusy
    from MergeStudio.core.project_document import fingerprint
    from MergeStudio.core.scan_evidence import Evidence, path_for
    from MergeStudio.core.sequence_preview import invalidate_scan_results
    try:
        path = Path(req.video_path).resolve()
        if not req.fingerprint and (not _current_video or path != Path(_current_video).resolve()):
            raise ValueError('当前视频已改变，请重新打开后扫描')
        key = fingerprint(path)
        if req.fingerprint and key != req.fingerprint:
            raise ValueError('素材已改变，请重新链接后扫描')
        with scanner.lock:
            current = scanner.job
            if current and current['status'] == 'running' and current['video_path'] == str(path):
                raise ScanBusy('这段素材正在扫描，请先取消')
            removed = False
            if path_for(key).exists():
                with Evidence(key) as evidence:
                    removed = evidence.clear()
            if removed:
                invalidate_scan_results()
        return {'forgotten': removed}
    except ScanBusy as error:
        raise HTTPException(409, str(error), headers={'Retry-After': '1'}) from error
    except (OSError, ValueError) as error:
        raise HTTPException(409, str(error)) from error


@router.get('/timeline/no-face-scan/{job_id}')
def no_face_scan_status(job_id: str):
    from MergeStudio.core.no_face_scan import scanner
    try:
        return scanner.status(job_id)
    except KeyError as error:
        raise HTTPException(404, str(error)) from error


@router.post('/timeline/no-face-scan/{job_id}/cancel')
def cancel_no_face_scan(job_id: str):
    from MergeStudio.core.no_face_scan import scanner
    try:
        scanner.cancel(job_id)
        return {'status': 'cancelling'}
    except KeyError as error:
        raise HTTPException(404, str(error)) from error


@router.get('/timeline/analysis-progress')
def background_analysis_progress():
    from MergeStudio.core.analysis_jobs import active_progress
    from MergeStudio.core.no_face_scan import scanner
    from MergeStudio.core.project_analysis import scanner as observations
    progress = active_progress()
    if progress is None:
        job = observations.active_status()
        if job:
            progress = dict(label='人物检测', done=job['done'], total=job['total'])
    return dict(analysis=progress, waitingForNoFace=bool(progress and scanner.running()))


@router.get("/timeline/faces")
async def get_faces():
    """Get face distribution data for timeline display.
    Returns data from aligned directory if available, otherwise empty."""
    from MergeStudio.api.routes_preview import _current_video
    if _current_video is None:
        return {"face_data": [], "source": "none"}

    video_path = Path(_current_video)
    aligned_dir = video_path.parent / "data_dst" / "aligned"
    if aligned_dir.exists():
        jpgs = sorted(aligned_dir.glob("*.jpg"))
        if jpgs:
            # Frame numbers from filenames
            face_data = []
            for jpg in jpgs:
                try:
                    # DFL aligned format: framename_faceidx.jpg
                    stem = jpg.stem
                    parts = stem.split('_')
                    frame_num = int(parts[0]) if parts[0].isdigit() else 0
                    face_data.append({"frame": frame_num, "face_count": 1})
                except Exception:
                    pass
            return {"face_data": face_data, "source": "aligned"}
    return {"face_data": [], "source": "none"}


@router.get("/timeline/scan-faces")
def scan_faces():
    """Scan video and return face count per frame (sampled)."""
    from MergeStudio.api.routes_preview import _current_video
    if _current_video is None:
        raise HTTPException(400, "No video loaded")

    # First try aligned data (faster, more accurate)
    video_path = Path(_current_video)
    aligned_dir = video_path.parent / "data_dst" / "aligned"
    if aligned_dir.exists():
        jpgs = sorted(aligned_dir.glob("*.jpg"))
        if jpgs:
            face_data = set()
            for jpg in jpgs:
                try:
                    stem = jpg.stem
                    parts = stem.split('_')
                    frame_num = int(parts[0]) if parts[0].isdigit() else 0
                    face_data.add(frame_num)
                except Exception:
                    pass
            total_frames = 0
            cap = cv2.VideoCapture(str(_current_video))
            if cap.isOpened():
                total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
                cap.release()
            result = []
            for f in range(0, total_frames, max(1, total_frames // 200)):
                result.append({"frame": f, "face_count": 1 if f in face_data else 0})
            return {"face_data": result, "source": "aligned"}

    # Fallback: detect on sampled frames
    cap = cv2.VideoCapture(_current_video)
    if not cap.isOpened():
        raise HTTPException(500, "Cannot open video")

    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    if total <= 0:
        cap.release()
        return {"face_data": [], "source": "detect"}

    try:
        device = get_device_info()
        detector = DetectorFactory.create('TinyMog', device)
        landmarker = LandmarkFactory.create('insightface-2d106det', device)
    except Exception:
        cap.release()
        return {"face_data": [], "source": "detect"}

    step = max(1, total // 200)
    face_data = []
    for idx in range(0, total, step):
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ret, frame = cap.read()
        if not ret:
            continue
        try:
            det_frame = cv2.resize(frame, (640, 480), interpolation=cv2.INTER_AREA)
            faces = detect_and_align(detector, landmarker, det_frame, 'whole_face')
            face_data.append({"frame": idx, "face_count": len(faces)})
        except Exception:
            face_data.append({"frame": idx, "face_count": 0})

    cap.release()
    return {"face_data": face_data, "source": "detect"}


