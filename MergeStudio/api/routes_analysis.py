"""Analysis is read-only; applying/undoing a preview is a separate UI action."""
import json
import math
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from typing import Optional

from MergeStudio.core import analysis_jobs as jobs, merge_diagnostics as diag, repair_store

router = APIRouter()


class AnalysisRequest(BaseModel):
    video_path: str
    start: int = Field(default=0, ge=0)
    end: Optional[int] = Field(default=None, ge=0)
    detector: str = 'TinyMog'
    landmarker: str = 'insightface-2d106det'
    identity_threshold: float = Field(default=.5, ge=.3, le=.9)
    scope: str = 'selected'
    face_db: dict = Field(default_factory=dict)
    face_model_map: dict = Field(default_factory=dict)
    default_model: str = ''
    config: dict = Field(default_factory=dict)
    cut_segments: list = Field(default_factory=list)


class RepairPreview(BaseModel):
    operation: str
    start: Optional[int] = Field(default=None, ge=0)
    end: Optional[int] = Field(default=None, ge=0)
    anchor_frame: Optional[int] = Field(default=None, ge=0)
    face_idx: Optional[int] = Field(default=None, ge=0)
    person_id: str = ''
    model_id: str = ''
    landmarker: str = ''


def idle():
    from .routes_export import _job_alive
    if _job_alive():
        raise HTTPException(409,'导出正在运行，请结束后再诊断或应用修复')


def current(video):
    from .routes_preview import _current_video
    if not _current_video or diag.source_identity(video) != diag.source_identity(_current_video):
        raise ValueError('当前源视频已改变，请重新打开诊断')


def error(exc):
    raise HTTPException(409 if isinstance(exc,ValueError) else 404,str(exc)) from exc


@router.post('/analysis/jobs')
def start(req: AnalysisRequest):
    idle()
    try:
        current(req.video_path)
        if req.scope not in ('all','selected'):
            raise ValueError('未知换脸范围')
        if req.cut_segments:
            from MergeStudio.core.edit_segments import normalize_edit_segments
            req.cut_segments = normalize_edit_segments(req.cut_segments)
        return jobs.start(req.video_path,req.model_dump(exclude_none=True))
    except (ValueError,OSError) as exc:
        error(exc)


@router.get('/analysis/jobs/{jid}')
def status(jid: str):
    try:
        return jobs.public_job(diag.read_job(jid))
    except (ValueError,OSError) as exc:
        error(exc)


@router.get('/analysis/jobs/{jid}/intervals')
def intervals(jid: str, reason: str = '', start: Optional[int] = None, end: Optional[int] = None):
    try:
        return {'intervals':diag.intervals(jid,reason or None,start,end)}
    except (ValueError,OSError) as exc:
        error(exc)


def _json_safe(value, path='records'):
    if isinstance(value, float) and not math.isfinite(value):
        print(f'[Analysis] 非有限数值 {path}: {value!r}，响应中替换为 null', flush=True)
        return None
    if isinstance(value, dict):
        return {key: _json_safe(item, f'{path}.{key}') for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item, f'{path}[{index}]') for index, item in enumerate(value)]
    return value


@router.get('/analysis/jobs/{jid}/frames/{frame}')
def frame(jid: str, frame: int):
    try:
        return {'records':_json_safe(diag.records(jid,frame,frame))}
    except (ValueError,OSError) as exc:
        error(exc)


@router.get('/analysis/jobs/{jid}/recall')
def recall(jid: str, threshold: float = 0.5):
    """断裂帧召回的三档结果（只读，不改数据）。"""
    from MergeStudio.core.identity_recall import classify
    try:
        rows = []
        for record in diag.records(jid):
            faces = record.get('faces') or []
            face = faces[0] if faces else {}
            rows.append({'frame': record['frame_idx'],
                         'status': face.get('status') or record.get('status'),
                         'score': face.get('score'),
                         'person_id': face.get('person_id') or ''})
        return classify(rows, threshold=threshold)
    except (ValueError, OSError) as exc:
        error(exc)


@router.post('/analysis/jobs/{jid}/cancel')
def cancel(jid: str):
    try:
        jobs.cancel(jid)
        return {'status':'cancelling'}
    except (ValueError,OSError) as exc:
        error(exc)


@router.post('/analysis/jobs/{jid}/repair-preview')
def preview(jid: str, req: RepairPreview):
    idle()
    try:
        meta = diag.read_job(jid)
        current(meta['identity'][0])
        return jobs.repair_preview(jid,req.model_dump(exclude_none=True))
    except (ValueError,OSError) as exc:
        error(exc)


@router.get('/analysis/jobs/{jid}/plans/{pid}')
def plan(jid: str, pid: str):
    try:
        return jobs.public_plan(json.loads(jobs.plan_path(jid,pid).read_text('utf8')))
    except (ValueError,OSError) as exc:
        error(exc)


@router.post('/repairs/{jid}/{pid}/apply')
def apply(jid: str,pid: str,request: Request):
    from .media_library import trusted
    trusted(request)
    idle()
    try:
        value = json.loads(jobs.plan_path(jid,pid).read_text('utf8'))
        if value['status'] != 'complete' or not value['updates']:
            raise ValueError('没有可应用的修复结果')
        video = value['identity'][0]
        current(video)
        result = repair_store.apply(video,value)
        _invalidate()
        return result
    except (ValueError,OSError) as exc:
        error(exc)


class UndoRequest(BaseModel):
    video_path: str
    operation_id: str
    revision: int


@router.get('/repairs/state')
def repair_state(video_path: str):
    try:
        current(video_path)
        state = repair_store.read(video_path)
        return {'revision':state['revision'], 'operation_id':state['history'][-1]['id'] if state['history'] else ''}
    except (ValueError,OSError) as exc:
        error(exc)


@router.post('/repairs/undo')
def undo(req: UndoRequest,request: Request):
    from .media_library import trusted
    trusted(request)
    idle()
    try:
        current(req.video_path)
        result = repair_store.undo(req.video_path,req.operation_id,req.revision)
        _invalidate()
        return result
    except (ValueError,OSError) as exc:
        error(exc)


def _invalidate():
    """旧预览缓存已随旧流退役；修复应用在项目流经消费期叠加生效。"""
    return None
