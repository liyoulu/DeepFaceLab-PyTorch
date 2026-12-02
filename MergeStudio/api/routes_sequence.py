"""Project editor APIs. No dependency on the legacy current-video singleton."""
import json
import math
import subprocess
import tempfile
from pathlib import Path
from typing import Literal
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel
from MergeStudio.core import project_document as projects
from MergeStudio.core import project_index, project_media

router=APIRouter()


class DocumentRequest(BaseModel):
    document: dict
    baseRevision: int = 0


class PathRequest(BaseModel):
    path: str
    document: dict | None = None
    survey: bool = False
    full_survey: bool = False
    analysis_mode: str = 'full'


@router.get('/projects')
def list_projects():
    rows=[]
    if projects.STORE.exists():
        for path in projects.STORE.glob('*.merge.json'):
            try:
                doc=json.loads(path.read_text('utf-8'))
                rows.append(dict(id=doc['id'],name=doc['name'],revision=doc['revision'],updated=path.stat().st_mtime,
                                 **project_index.summary(doc)))
            except (OSError,ValueError,KeyError,TypeError,ZeroDivisionError):
                continue
    return dict(projects=sorted(rows,key=lambda r:r['updated'],reverse=True))


class FolderRequest(BaseModel):
    name: str


class ProjectLocationRequest(BaseModel):
    folderId: str | None


class LibraryVideoRequest(BaseModel):
    path: str
    folderId: str | None = None
    name: str | None = None
    mode: Literal['reference', 'move'] = 'reference'
    projectId: str | None = None


class FavoriteRequest(BaseModel):
    path: str
    sourceIn: int | None = None
    sourceOut: int | None = None
    favorite: bool


class HiddenRequest(BaseModel):
    path: str
    sourceIn: int | None = None
    sourceOut: int | None = None
    hidden: bool


class RestoreVideoRequest(BaseModel):
    undo: dict


@router.get('/project-index')
def load_project_index():
    return project_index.snapshot()


@router.post('/project-index/folders')
def create_project_folder(req: FolderRequest, request: Request):
    from .media_library import trusted
    trusted(request)
    try:
        return project_index.snapshot(project_index.add_folder(req.name))
    except (ValueError, OSError) as error:
        raise HTTPException(400, str(error)) from error


@router.put('/project-index/projects/{project_id}')
def move_project_in_index(project_id: str, req: ProjectLocationRequest, request: Request):
    from .media_library import trusted
    trusted(request)
    try:
        return project_index.snapshot(project_index.move(project_id, req.folderId))
    except FileNotFoundError as error:
        raise HTTPException(404, str(error)) from error
    except (ValueError, OSError) as error:
        raise HTTPException(400, str(error)) from error


@router.post('/project-index/videos')
def add_library_video(req: LibraryVideoRequest, request: Request):
    from .media_library import normalize_path, trusted
    trusted(request)
    try:
        target = normalize_path(req.path)
        if req.mode == 'move':
            target = project_media.move_to_workspace(target, project_id=req.projectId, folder_id=req.folderId)
        key, index = project_index.add_video(target, req.folderId, req.name)
        return {'videoId': key, 'path': str(target), **project_index.snapshot(index)}
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
        raise HTTPException(400, str(error)) from error


@router.put('/project-index/favorites')
def mark_favorite(req: FavoriteRequest, request: Request):
    from .media_library import normalize_path, trusted
    trusted(request)
    try:
        result = project_index.favorite(normalize_path(req.path), req.sourceIn, req.sourceOut, req.favorite)
        return project_index.snapshot(result)
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
        raise HTTPException(400, str(error)) from error


@router.put('/project-index/hidden')
def mark_hidden(req: HiddenRequest, request: Request):
    from .media_library import normalize_path, trusted
    trusted(request)
    try:
        result = project_index.set_hidden(normalize_path(req.path), req.sourceIn, req.sourceOut, req.hidden)
        return project_index.snapshot(result)
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
        raise HTTPException(400, str(error)) from error


@router.post('/project-index/videos/restore')
def restore_library_video(req: RestoreVideoRequest, request: Request):
    from .media_library import trusted
    trusted(request)
    try:
        return project_index.snapshot(project_index.restore_video(req.undo))
    except FileNotFoundError as error:
        raise HTTPException(404, str(error)) from error
    except (ValueError, OSError) as error:
        raise HTTPException(400, str(error)) from error


@router.delete('/project-index/videos/{video_id}')
def delete_library_video(video_id: str, request: Request):
    from .media_library import trusted
    trusted(request)
    try:
        index, undo = project_index.recycle_video(video_id)
        return {**project_index.snapshot(index), 'undo': undo}
    except FileNotFoundError as error:
        raise HTTPException(404, str(error)) from error
    except (ValueError, OSError) as error:
        raise HTTPException(400, str(error)) from error


@router.get('/project-index/videos/{key}/cover')
def library_video_cover(key: str, frame: int = 0):
    try:
        return Response(project_index.video_cover(key, frame), media_type='image/jpeg',
                        headers={'Cache-Control': 'private, max-age=3600'})
    except (OSError, ValueError) as error:
        raise HTTPException(404, '无可用视频缩略图') from error


@router.get('/projects/{project_id}/cover')
def project_cover(project_id: str):
    try:
        doc = json.loads(projects.project_path(project_id).read_text('utf-8'))
        return Response(project_index.cover(doc), media_type='image/jpeg', headers={'Cache-Control': 'no-cache'})
    except FileNotFoundError as error:
        raise HTTPException(404, '无可用封面') from error
    except (ValueError, OSError, KeyError, TypeError) as error:
        raise HTTPException(400, '读取封面失败') from error


@router.post('/projects/validate')
def validate_project(req:DocumentRequest):
    try:
        doc=projects.validate(req.document)
        changed=[]
        for asset in doc['assets']:
            try: same=projects.fingerprint(asset['path'])==asset.get('fingerprint')
            except OSError: same=False
            if not same: changed.append(asset['id'])
        return dict(document=doc,changedAssets=changed)
    except (ValueError,KeyError,TypeError) as error:
        raise HTTPException(400,str(error)) from error


@router.get('/projects/{project_id}')
def load_project(project_id:str):
    try:
        doc=projects.validate(json.loads(projects.project_path(project_id).read_text('utf-8')))
        missing=[a['id'] for a in doc['assets'] if not Path(a['path']).is_file() or projects.fingerprint(a['path'])!=a['fingerprint']]
        return dict(document=doc,changedAssets=missing)
    except FileNotFoundError:
        raise HTTPException(404,'项目不存在')
    except (ValueError,KeyError) as error:
        raise HTTPException(400,str(error))


@router.put('/projects/{project_id}')
def save_project(project_id:str,req:DocumentRequest):
    if req.document.get('id')!=project_id:
        raise HTTPException(400,'项目 ID 不一致')
    try:
        return dict(document=projects.save(req.document,req.baseRevision))
    except projects.RevisionConflict as error:
        raise HTTPException(409,str(error))
    except (ValueError,KeyError,OSError) as error:
        raise HTTPException(400,str(error))


@router.delete('/projects/{project_id}')
def delete_project(project_id: str):
    try:
        projects.delete(project_id, project_index.preserve_project_videos)
        return {'deleted': True}
    except FileNotFoundError as error:
        raise HTTPException(404, '项目不存在') from error
    except projects.RevisionConflict as error:
        raise HTTPException(409, str(error)) from error
    except (ValueError, OSError) as error:
        raise HTTPException(400, str(error)) from error


class AssetRequest(BaseModel):
    path: str
    projectId: str | None = None
    mode: Literal['reference', 'copy', 'move'] = 'reference'


class MoveRequest(BaseModel):
    source: str
    sourceFingerprint: str
    destination: str
    ticket: str


@router.post('/projects/{project_id}/finish-media-move')
def finish_media_move(project_id: str, req: MoveRequest, request: Request):
    from .media_library import trusted
    trusted(request)
    try:
        project_media.finish_move(project_id, req.source, req.sourceFingerprint, req.destination, req.ticket)
        return {'moved': True}
    except (ValueError, OSError) as error:
        raise HTTPException(400, str(error)) from error


@router.post('/sequence/assets')
def import_asset(req: AssetRequest, request: Request):
    from .media_library import normalize_path, trusted
    if req.mode != 'reference':
        trusted(request)
        if not req.projectId:
            raise HTTPException(400, '请选择目标项目')
    try:
        return project_media.import_path(normalize_path(req.path), req.projectId, req.mode)
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as error:
        raise HTTPException(400,str(error))


@router.post('/sequence/assets/verify')
def verify_asset(req:PathRequest):
    """轻量核对：只比指纹（stat），不跑 ffprobe。

    导出预检只需要确认"素材没变"，而 ffprobe 在网络盘上可能长时间无响应——
    这正是导出卡在"正在核对原视频帧数与剪辑范围…"的原因。
    """
    from .media_library import normalize_path
    try:
        path = normalize_path(req.path)
        return dict(path=str(path), fingerprint=projects.fingerprint(path),
                    size=Path(path).stat().st_size)
    except (OSError,ValueError,RuntimeError) as error:
        raise HTTPException(400,str(error))


@router.get('/sequence/media')
def source_media(path:str):
    from .media_library import validate_video_path
    source = validate_video_path(path)
    return FileResponse(str(source))


@router.get('/sequence/face')
def face_thumbnail(path:str,frame:int,rect:str):
    import cv2
    from .media_library import validate_video_path
    source = validate_video_path(path)
    try:
        bounds=[float(v) for v in rect.split(',')]
        if len(bounds)!=4 or not all(math.isfinite(v) for v in bounds) or frame<0:
            raise ValueError('人脸范围无效')
        cap=cv2.VideoCapture(str(source))
        try:
            cap.set(cv2.CAP_PROP_POS_FRAMES,frame)
            ok,image=cap.read()
        finally:
            cap.release()
        if not ok:
            raise ValueError('无法读取参考帧')
        left,top,right,bottom=map(round,bounds)
        crop=image[max(0,top):min(image.shape[0],bottom),max(0,left):min(image.shape[1],right)]
        if not crop.size:
            raise ValueError('人脸范围超出画面')
        _,jpeg=cv2.imencode('.jpg',cv2.resize(crop,(128,128)))
        return Response(jpeg.tobytes(),media_type='image/jpeg',headers={'Cache-Control':'private, max-age=300'})
    except (ValueError,OSError) as error:
        raise HTTPException(400,str(error))


@router.get('/sequence/strip')
def thumbnail_strip(video: str, cells: int = 12, height: int = 54, start: int = 0,
                    end: int | None = None, samples: int | None = None, offset: int = 0,
                    cell_width: int | None = None, fingerprint: str = ''):
    from MergeStudio.core import thumbnails
    from .media_library import validate_video_path
    source = validate_video_path(video)
    try:
        if fingerprint and projects.fingerprint(source) != fingerprint:
            raise HTTPException(409, '素材已改变，请重新链接')
        body, media = thumbnails.strip(str(source), cells, height, start=start, end=end,
                                        samples=samples, offset=offset, cell_width=cell_width)
        return Response(body, media_type=media, headers={
            'Cache-Control': 'max-age=600' if fingerprint else 'no-cache',
        })
    except (ValueError, OSError, RuntimeError) as error:
        raise HTTPException(400, str(error)) from error


_waveform_cache: dict[tuple[str, int, int], dict] = {}


@router.get('/sequence/waveform')
def waveform(path:str):
    from MergeStudio.core import export_pipeline as ep
    from .media_library import validate_video_path
    import numpy as np
    source = validate_video_path(path)
    stat = source.stat()
    cache_key = (str(source), stat.st_mtime_ns, stat.st_size)
    cached = _waveform_cache.get(cache_key)
    if cached is not None:
        return JSONResponse(cached, headers={'Cache-Control': 'private, max-age=300'})
    # 8 kHz mono preserves 0–4 kHz speech/music envelope while cutting temp PCM size 6x vs 48 kHz.
    with tempfile.TemporaryFile() as pcm:
        result=subprocess.run([ep._FFMPEG,'-v','error','-i',str(source),'-map','0:a:0','-ac','1','-ar','8000','-f','f32le','pipe:1'],stdout=pcm,stderr=subprocess.PIPE,timeout=120)
        if result.returncode:
            payload = dict(peaks=[],hasAudio=False)
        else:
            pcm.seek(0,2)
            samples=pcm.tell()//4
            bucket=max(1,math.ceil(samples/1800))
            pcm.seek(0)
            peaks=[]
            while True:
                data=pcm.read(bucket*4)
                if not data:
                    break
                peaks.append(round(float(np.max(np.abs(np.frombuffer(data,dtype='<f4')))),4))
            payload = dict(peaks=peaks,hasAudio=True)
    while len(_waveform_cache) >= 16:
        _waveform_cache.pop(next(iter(_waveform_cache)))
    _waveform_cache[cache_key] = payload
    return JSONResponse(payload, headers={'Cache-Control': 'private, max-age=300'})


@router.post('/sequence/analysis')
def start_analysis(req:PathRequest):
    from MergeStudio.core.project_analysis import scanner
    try:
        if req.document is not None:
            from MergeStudio.core.identity_plan import start
            return start(req.document,req.path,survey=req.survey,full_survey=req.full_survey,
                         analysis_mode=req.analysis_mode)
        return scanner.start(req.path,projects.STORE.parent/'sequence-analysis')
    except (RuntimeError,OSError,ValueError) as error:
        raise HTTPException(409,str(error))


@router.get('/sequence/analysis/{job_id}')
def analysis_status(job_id:str, summary:bool=False):
    from MergeStudio.core.project_analysis import scanner
    try:
        return scanner.status(job_id)
    except KeyError:
        from MergeStudio.core.identity_plan import result
        try: return result(job_id,summary_only=summary)
        except (ValueError,KeyError,OSError) as error: raise HTTPException(404,'分析任务已失效') from error


@router.post('/sequence/analysis/{job_id}/cancel')
def cancel_analysis(job_id:str):
    from MergeStudio.core.project_analysis import scanner
    try:
        scanner.cancel(job_id)
        return dict(status='cancelling')
    except KeyError:
        from MergeStudio.core import analysis_jobs
        try: analysis_jobs.cancel(job_id);return dict(status='cancelling')
        except (ValueError,OSError) as error: raise HTTPException(404,'分析任务已失效') from error


from collections import OrderedDict
from threading import Lock
from uuid import UUID

_preview_progress = OrderedDict()
_preview_progress_lock = Lock()


def _publish_preview_faces(progress_id, faces):
    with _preview_progress_lock:
        _preview_progress[progress_id] = faces
        _preview_progress.move_to_end(progress_id)
        if len(_preview_progress) > 64:
            _preview_progress.popitem(last=False)


@router.get("/sequence/preview-progress/{progress_id}")
async def preview_progress(progress_id: UUID):
    with _preview_progress_lock:
        return {"rects": _preview_progress.get(progress_id)}


class PreviewRequest(BaseModel):
    document:dict
    frame:int
    inspectFaces:bool=False
    sourceGeometry:bool=False
    progressId:UUID | None=None
    repairJob:str=""
    repairPlan:str=""


class ReviewRequest(BaseModel):
    document:dict
    assetId:str
    frame:int|None=None
    includeEvents:bool=True


class ReviewItemsRequest(BaseModel):
    document:dict
    assetId:str|None=None


@router.post('/sequence/review/items')
def review_items(req:ReviewItemsRequest):
    """The review list and what blocks export. Unfinished work is reported, never an error,
    so the review page can be opened on a project that is still being scanned or analysed."""
    import sqlite3
    from MergeStudio.core.review_items import items
    try:
        return items(projects.validate(req.document),req.assetId)
    except (ValueError,KeyError,TypeError,OSError,RuntimeError,sqlite3.Error) as error:
        raise HTTPException(400,str(error)) from error


@router.post('/sequence/review')
def review_identity(req:ReviewRequest):
    from MergeStudio.core.identity_review import review
    try:
        return review(req.document,req.assetId,req.frame,req.includeEvents)
    except (ValueError,OSError,RuntimeError,KeyError) as error:
        raise HTTPException(400,str(error)) from error


@router.post('/sequence/preview')
def preview(req:PreviewRequest):
    from MergeStudio.core.sequence_preview import render_frame
    from .routes_export import _job_alive
    if _job_alive():
        raise HTTPException(409,'导出正在使用合成引擎，请先查看原片或等待导出完成')
    try:
        if bool(req.repairJob) != bool(req.repairPlan):
            raise ValueError('修复预案参数不完整')
        options = {}
        if req.repairJob:
            options['repair'] = (req.repairJob, req.repairPlan)
        if req.sourceGeometry:
            options['source_geometry'] = True
        if req.progressId:
            options['on_faces'] = lambda faces: _publish_preview_faces(req.progressId, faces)
        image,info=render_frame(req.document,req.frame,inspect_faces=req.inspectFaces,**options)
        return dict(image=image,**info)
    except (ValueError,OSError,RuntimeError,KeyError) as error:
        raise HTTPException(400,str(error))
