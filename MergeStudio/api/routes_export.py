"""
Export pipeline API endpoints.
"""
import os
import threading
import re
import time
import uuid
import subprocess
from pathlib import Path
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from typing import Optional, List

router = APIRouter()

_export_stop = threading.Event()  # set to signal cancellation
_export_thread = None             # 当前导出任务的工作线程（None = 从未启动/已复位）
_inspected_source = {}  # last inspected source metadata, for reloadable task details
_export_start_guard = threading.Lock()


def _job_alive():
    """导出工作线程是否真的还活着。"""
    return _export_thread is not None and _export_thread.is_alive()


def _reset_export_state(why: str = ""):
    """请求停止并回收本次导出的 Python worker、Manager 和 FFmpeg。

    场景：取消/异常之后工作线程已死，但 running 还挂在 True —— 此时任何新的
    /export/start 都会被 400 'Export already running' 挡掉，表现为“取消一次后再也
    不能导出”（2026-09-30 实测踩到）。此函数即该死局的唯一出口。
    """
    global _export_job, _export_thread
    _export_stop.set()
    killed = []
    try:
        from MergeStudio.core import export_pipeline as _ep
        killed = _ep.kill_children()
    except Exception as _e:
        print(f"[Export] reset: kill_children failed: {_e}", flush=True)
        raise HTTPException(409, f'导出进程尚未回收: {_e}') from _e
    alive = _job_alive()
    if not alive:
        _export_thread = None
    _export_job.update({"running": alive, "stage": 0, "stage_name": "",
                        "progress": 0.0, "message": "Cancelling..." if alive else "Reset"})
    print(f"[Export] state reset ({why}) killed_children={killed}", flush=True)
    return killed


class ExportStartRequest(BaseModel):
    video_path: str
    sequence_document: Optional[dict] = None
    output_path: str = ""
    image_format: str = "jpg"
    encoder: str = "h264_nvenc"
    config: dict = {}
    face_db: dict = {}
    face_model_map: dict = {}
    default_model: str = ''
    identity_threshold: float = Field(default=.5, ge=.3, le=.9)
    # 局部放松：[{'start','end','threshold'}]，只对这些帧用低阈值
    identity_threshold_ranges: list = []
    cut_segments: Optional[list] = None
    angle_segments: list = []
    detector: str = "TinyMog"
    landmarker: str = "insightface-2d106det"
    res_scale: float = 0.5
    hwaccel: str = ''
    num_workers: int = 0
    export_mode: str = 'full'  # 'full' | 'chunked'
    buffer_dir: str = ''       # chunked: 帧缓冲盘（默认输出同盘）
    free_frac: float = 0.25    # chunked: 缓冲盘空余空间使用比例
    max_chunk_gb: float = 20.0 # chunked: 单片帧图上限 GB


class ExportStatusResponse(BaseModel):
    job_id: str = ''
    project_id: str = ''
    project_revision: int = 0
    encoder: str = ''
    media: dict = {}
    phase: str = 'processing'
    scope: str = ''
    scope_kind: str = 'swap'
    progress_known: bool = True
    started_at: float = 0
    updated_at: float = 0
    progress_units: str = 'stage'
    running: bool = False
    stage: int = 0
    stage_name: str = ""
    progress: float = 0.0
    message: str = ""
    output_path: str = ""
    tick: int = 0
    analysis_job_id: str = ''
    trips: Optional[List[dict]] = None   # 多人档趟指示器：[{name, faces}]；单模型/缺省 None → 前端隐藏
    trip: int = -1                       # 当前趟 index（0-based；len(trips) = 全部完成）


_export_job = {
    "running": False,
    "stage": 0,
    "stage_name": "",
    "progress": 0.0,
    "message": "",
    "output_path": "",
}


def _prune_export_diagnostics(keep=5):
    """导出诊断只留最近 N 个：成功/取消的已即时删，这里兜底清历史滞留（含卡死的 running）。"""
    from MergeStudio.core import merge_diagnostics as _diag
    import json as _json
    import shutil as _shutil
    try:
        rows = []
        for meta_path in _diag.ROOT.glob('*/job.json'):
            try:
                meta = _json.loads(meta_path.read_text(encoding='utf8'))
                if isinstance(meta.get('settings'), dict) and meta['settings'].get('kind') == 'export':
                    rows.append((meta_path.stat().st_mtime, meta_path.parent))
            except (OSError, ValueError):
                continue
        for _, folder in sorted(rows)[:-keep] if len(rows) > keep else []:
            _shutil.rmtree(str(folder), ignore_errors=True)
    except OSError:
        pass


def _update_progress(stage: int, stage_name: str, progress: float, message: str):
    global _export_job
    if _export_stop.is_set():
        # Pipeline is checking in — cancellation requested
        raise StopRequested("Export cancelled by user")
    scope_match = re.search(r'(片段|分片)\s+(\d+)/(\d+)', message)
    scope = scope_match.group(0) if scope_match else _export_job.get('scope', '')
    finalizing = stage == 6 and (progress >= 1 or any(word in message for word in ('拼接', '验证完成', '编码完成', 'Export complete', 'Complete')))
    if finalizing and not scope_match:
        scope = ''
    kind = _export_job.get('scope_kind', 'swap') if scope == _export_job.get('scope') else 'swap'
    if '保留原画（跳过换脸）' in message:
        kind = 'original'
        message = message.replace('保留原画（跳过换脸）', '跳过换脸')
    known = kind != 'original' and _export_job.get('export_mode') != 'chunked' and not bool(re.fullmatch(r'片段 \d+/\d+', message))
    _export_job.update({
        'scope': scope, 'scope_kind': kind, 'progress_known': known,
        'phase': 'finalizing' if finalizing else 'processing', 'updated_at': time.time(),
        "stage": stage, "stage_name": stage_name,
        "progress": progress, "message": message,
        "tick": _export_job.get("tick", 0) + 1,
    })


class StopRequested(Exception):
    """Raised inside the pipeline when the user cancels."""
    pass


def _update_trips(trips, current):
    """多人档趟指示器：Stage4 分趟循环上报 [{name, faces}] + 当前趟 index。

    之前 UI 只有全局计数「450/1200」，多模型分趟时看不出在给谁换、第几趟。
    """
    global _export_job
    _export_job.update({"trips": trips, "trip": current})


@router.get('/export/features')
async def export_features():
    return {'original_segments': True, 'edit_version': 3, 'sequence_documents': True, 'project_schema': 3, 'people_policy': 2, 'identity_plan': 1, 'identity_review': 1, 'workspace_project': 1, 'repair_preview': 1}


class ExportInspectRequest(BaseModel):
    video_path: str


@router.post('/export/inspect')
async def inspect_export(req: ExportInspectRequest):
    from starlette.concurrency import run_in_threadpool
    from MergeStudio.core.export_pipeline import verified_frame_count
    try:
        total = await run_in_threadpool(verified_frame_count, req.video_path)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise HTTPException(400, str(error)) from error
    from MergeStudio.api import routes_preview as preview
    if preview._current_video and Path(preview._current_video).resolve() == Path(req.video_path).resolve():
        preview._total_frames_for_cache = total
    # Stream metadata is cheap compared with the verified frame count above.
    from MergeStudio.core.segment_export import video_info
    try:
        info = await run_in_threadpool(video_info, req.video_path)
    except (OSError, RuntimeError, subprocess.SubprocessError):
        info = {}
    _inspected_source.clear()
    _inspected_source.update(path=os.path.abspath(req.video_path), width=info.get('width'), height=info.get('height'))
    return {'total_frames': total, 'video_path': os.path.abspath(req.video_path),
            'width': info.get('width'), 'height': info.get('height')}


async def _ensure_required_models(req: ExportStartRequest):
    """Make direct API exports as robust as the UI after an idle restart.

    A restart clears the in-memory predictor. The request still names the model
    that should be used, so load it before accepting the job instead of failing
    minutes later in Stage 4 with "model not loaded".
    """
    if req.cut_segments is not None and all(row.get('mode') == 'original' for row in req.cut_segments):
        return
    from MergeStudio.core.model_loader import model_loader
    if not model_loader.snapshot_paths() and not req.default_model and not req.face_model_map:
        raise HTTPException(400, '尚未加载换脸模型，请先选择模型')

    names = []
    for value in list((req.face_model_map or {}).values()) + ([req.default_model] if req.default_model else []):
        if isinstance(value, str) and value and value not in names:
            names.append(value)
    from MergeStudio.core.repair_store import read as read_repairs
    for rows in (read_repairs(req.video_path)['frames'] if Path(req.video_path).is_file() else {}).values():
        for repair in rows:
            if repair.get('model_id') and repair['model_id'] not in names: names.append(repair['model_id'])
    if not names:
        return

    from MergeStudio.api.routes_project import load_model as load_model_endpoint
    from MergeStudio.api.schemas import ModelLoadRequest

    def _loaded_names():
        found = set()
        for path in model_loader.snapshot_paths():
            stem = Path(path).stem
            found.add(stem)
            found.add(stem.removesuffix('_model'))
        return found

    for name in names:
        if _export_stop.is_set():
            raise HTTPException(400, '导出已在启动阶段取消')
        if name in _loaded_names():
            continue
        # The UI remembers the display name, while the workspace can be empty
        # after an idle restart. Resolve a unique catalogue entry before loading.
        from MergeStudio.api.media_library import catalogue
        matches = [row for row in catalogue() if row['name'].casefold() == name.casefold()]
        if len(matches) > 1:
            raise HTTPException(400, f'模型 {name} 名称不唯一，请重新选择模型')
        load_key = matches[0]['id'] if matches else name
        result = await load_model_endpoint(ModelLoadRequest(name=load_key))
        if _export_stop.is_set():
            # 刚加载完的这个 session 已进缓存（无害），不再加载下一个——立即停。
            raise HTTPException(400, '导出已在启动阶段取消')
        if not result.get('predictor_ready'):
            raise HTTPException(400, f'模型 {name} 尚未加载完成，请重新选择模型')
    if not model_loader.snapshot_paths():
        raise HTTPException(400, '尚未加载换脸模型，请先选择模型')

@router.post("/export/start")
async def export_start(req: ExportStartRequest):
    if not _export_start_guard.acquire(blocking=False):
        raise HTTPException(409, '导出正在检查或复位，请稍候')
    try:
        return await _start_export(req)
    finally:
        _export_start_guard.release()


async def _start_export(req: ExportStartRequest):
    global _export_job, _export_thread
    if _job_alive():
        raise HTTPException(400, "Export already running or stopping")
    if _export_job["running"]:
        if _job_alive():
            raise HTTPException(400, "Export already running")
        print("[Export] stale running flag: worker thread is dead -> auto-reset", flush=True)
        from starlette.concurrency import run_in_threadpool
        await run_in_threadpool(_reset_export_state, "start: stale job")

    video = Path(req.video_path)
    if not video.exists():
        raise HTTPException(400, f"Video not found: {req.video_path}")

    sequence_plan = None
    if req.sequence_document is not None:
        from MergeStudio.core.project_document import compile_plan
        from starlette.concurrency import run_in_threadpool
        try:
            sequence_plan = await run_in_threadpool(compile_plan, req.sequence_document)
        except (ValueError, KeyError, OSError) as error:
            raise HTTPException(400, str(error)) from error
        all_original = all(row['mode']=='original' for row in sequence_plan['rows'])
        if not all_original:
            from MergeStudio.core import review_items
            try:
                review = await run_in_threadpool(review_items.items, req.sequence_document)
            except (ValueError, KeyError, TypeError, OSError, RuntimeError) as error:
                raise HTTPException(400, str(error)) from error
            if not review['gate']['ok']:
                raise HTTPException(409, detail={'message': '还有需要审阅的事项，请先在审阅页处理',
                                                 'blockers': review['gate']['blockers']})
        # Existing preload/cancellation/progress infrastructure is shared by both editors.
        from MergeStudio.core.project_document import preload_bindings
        req.face_db, req.face_model_map = preload_bindings(sequence_plan)
        req.default_model = ''
        req.cut_segments = [{'start': 0, 'end': 0, 'mode': 'original'}] if all_original else None
    from MergeStudio.core.edit_segments import normalize_edit_segments
    try:
        req.cut_segments = normalize_edit_segments(req.cut_segments)
        from MergeStudio.core.segment_people import validate_export
        validate_export(req.cut_segments, req.face_db, req.face_model_map, req.default_model)
        if req.cut_segments is not None:
            from starlette.concurrency import run_in_threadpool
            from MergeStudio.core.export_pipeline import verified_frame_count
            total = await run_in_threadpool(verified_frame_count, req.video_path)
            if any(row['end'] >= total for row in req.cut_segments):
                raise ValueError(f'视频实际共有 {total} 帧（0–{total-1}），剪辑范围超出；请重新打开导出设置核对视频')
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise HTTPException(400, str(error)) from error

    output = req.output_path
    if not output:
        output = str(video.parent / f"{video.stem}_result.mp4")
    if Path(output).resolve() == video.resolve():
        raise HTTPException(400, '导出路径不能覆盖原视频')
    if sequence_plan and any(Path(output).resolve() == Path(row['video_path']).resolve() for row in sequence_plan['rows']):
        raise HTTPException(400, '导出路径不能覆盖任何原素材')

    from MergeStudio.core.identity_policy import profiles
    try:
        profiles(req.face_db,req.face_model_map,req.video_path)
    except ValueError as error:
        raise HTTPException(400,str(error)) from error
    # 启动段（核帧 + 逐个加载模型，NAS 上可达几十秒）先把 running 置起来——
    # 否则这个窗口点「取消准备」，cancel 端点拿到 not_running，用户只能干等加载完
    # （上游 5515f36「加载阶段点停止不再干等」同款）。置位后 cancel 能打到
    # _export_stop，下面的模型加载循环每加载完一个就检查一次。
    _export_stop.clear()
    _export_job.update({"running": True, "progress": 0.0,
                        "message": "正在加载模型…", "output_path": output})
    await _ensure_required_models(req)
    if _export_stop.is_set():
        raise HTTPException(400, '导出已在启动阶段取消')

    # Preflight can await disk/model work; another request may have started meanwhile.
    if _job_alive():
        raise HTTPException(400, "Export already running or stopping")
    from starlette.concurrency import run_in_threadpool
    from MergeStudio.core.export_pipeline import kill_children
    try:
        await run_in_threadpool(kill_children)
    except RuntimeError as error:
        raise HTTPException(409, str(error)) from error
    if _export_stop.is_set():
        raise HTTPException(400, '导出已在启动阶段取消')
    if _job_alive():
        raise HTTPException(400, "Export already running or stopping")

    from MergeStudio.core.export_pipeline import run_export_pipeline

    _export_job.update({
        "job_id": uuid.uuid4().hex, "encoder": req.encoder, "media": {key: _inspected_source.get(key) for key in ("width", "height")} if _inspected_source.get("path") == os.path.abspath(req.video_path) else {},
        "project_id": sequence_plan['projectId'] if sequence_plan else '',
        "project_revision": sequence_plan['revision'] if sequence_plan else 0,
        "phase": "processing", "scope": "", "scope_kind": "swap", "progress_known": False,
        "export_mode": req.export_mode, "started_at": time.time(), "updated_at": time.time(), "tick": 0,
        "running": True, "stage": 0, "stage_name": "Initializing",
        "progress": 0.0, "message": "Starting export...", "output_path": output, "analysis_job_id": '',
        "trips": None, "trip": -1,   # 清上一单的趟指示器残留
    })
    if sequence_plan:
        _export_job['media']=dict(sequence_plan['settings'])

    def _run():
        global _export_job
        import traceback
        from MergeStudio.core import merge_diagnostics as diag
        diagnostic = None
        outcome = {'stage': 6, 'progress': 1.0, 'message': 'Complete'}
        try:
            _prune_export_diagnostics(keep=5)
            diagnostic = diag.create_job(req.video_path,dict(req.model_dump(),kind='export'))
            _export_job['analysis_job_id'] = diagnostic['id']
            import multiprocessing
            nw = req.num_workers if req.num_workers > 0 else max(1, multiprocessing.cpu_count() // 2)
            # 2026-10-09: 6 workers (torch+onnxruntime dual CUDA ctx per proc) deadlocked the
            # driver at swap 75% on 12G VRAM (sess.run never returned, GPU fake-busy 5h).
            # Cap at 4 workers; override with MERGESTUDIO_EXPORT_WORKERS.
            _env_nw = os.environ.get("MERGESTUDIO_EXPORT_WORKERS", "").strip()
            _cap = int(_env_nw) if _env_nw.isdigit() and int(_env_nw) > 0 else 4
            nw = min(nw, _cap)
            print(f"[Export] Starting pipeline with cut_segments={req.cut_segments}", flush=True)
            print(f"[Export] detector={req.detector} landmarker={req.landmarker}", flush=True)
            from MergeStudio.core.export_pipeline import _sanitize_config
            if sequence_plan is not None:
                from MergeStudio.core.sequence_export import run_sequence_export
                run_sequence_export(sequence_plan, output, encoder=req.encoder,
                    progress_callback=_update_progress, stop_event=_export_stop,
                    num_workers=nw, image_format=req.image_format, export_mode=req.export_mode,
                    buffer_dir=req.buffer_dir, free_frac=req.free_frac, max_chunk_gb=req.max_chunk_gb,
                    diagnostic_job_id=diagnostic['id'])
            elif getattr(req, 'export_mode', 'full') == 'chunked':
                from MergeStudio.core.chunked_runner import run_chunked_export
                print(f"[Export] mode=chunked buffer={req.buffer_dir or '(default)'} "
                      f"free_frac={req.free_frac} max_gb={req.max_chunk_gb}", flush=True)
                run_chunked_export(
                    video_path=req.video_path,
                    output_path=output,
                    encoder=req.encoder,
                    config=_sanitize_config(req.config),
                    face_db=req.face_db,
                    face_model_map=req.face_model_map,
                    default_model=req.default_model, identity_threshold=req.identity_threshold,
            identity_threshold_ranges=req.identity_threshold_ranges, diagnostic_job_id=diagnostic['id'],
                    cut_segments=req.cut_segments,
                    buffer_dir=req.buffer_dir,
                    free_frac=req.free_frac,
                    max_chunk_gb=req.max_chunk_gb,
                    hwaccel=req.hwaccel,
                    progress_callback=_update_progress,
                    stop_event=_export_stop,
                    num_workers=nw,
                )
            else:
                run_export_pipeline(
                    video_path=req.video_path,
                    output_path=output,
                    image_format=req.image_format,
                    encoder=req.encoder,
                    config=_sanitize_config(req.config),
                    face_db=req.face_db,
                    face_model_map=req.face_model_map,
                    trips_callback=_update_trips,
                    default_model=req.default_model, identity_threshold=req.identity_threshold,
            identity_threshold_ranges=req.identity_threshold_ranges, diagnostic_job_id=diagnostic['id'],
                    cut_segments=req.cut_segments,
                    angle_segments=req.angle_segments,
                    detector=req.detector,
                    landmarker=req.landmarker,
                    res_scale=req.res_scale,
                    hwaccel=req.hwaccel,
                    progress_callback=_update_progress,
                    stop_event=_export_stop,
                    num_workers=nw,
                )
            if _export_stop.is_set():
                raise StopRequested('Export cancelled')
            # Encoding can report 100% before audio assembly and validation.
            # Only a successful return from the entire pipeline means finished.
        except StopRequested:
            print("[Export] Cancelled by user", flush=True)
            outcome = {"message": "Cancelled"}
        except Exception as e:
            print(f"[Export] FAILED: {traceback.format_exc()}", flush=True)
            if _export_stop.is_set():
                # 取消时 StopRequested 常被 worker 包成别的异常，这里统一记成 Cancelled
                outcome = {"message": "Cancelled"}
            else:
                outcome = {"message": f"Failed: {e}"}
        finally:
            try:
                from MergeStudio.core.export_pipeline import kill_children
                kill_children()
            except Exception as error:
                print(f"[Export] cleanup failed: {error}", flush=True)
                outcome = {"message": f"Failed: {outcome['message']}; cleanup: {error}"}
            try:
                if diagnostic:
                    from collections import Counter
                    records = diag.records(diagnostic['id'])
                    complete = outcome['message']=='Complete'
                    diag.update_job(diagnostic['id'],status='complete' if complete else 'error',
                                    error='' if complete else outcome['message'],
                                    summary=dict(Counter(r['status'] for r in records)),done=len(records),total=len(records),
                                    start=min((r['frame_idx'] for r in records),default=0),
                                    end=max((r['frame_idx'] for r in records),default=0))
                    # 成功/取消的导出诊断即时回收；失败的保留作排查证据（另有 keep=5 兜底）。
                    if complete or outcome['message']=='Cancelled':
                        import shutil as _shutil
                        _shutil.rmtree(str(diag.job_path(diagnostic['id'])),ignore_errors=True)
            except Exception as error:
                outcome = {'message': f"Failed: {outcome['message']}; diagnostic: {error}"}
            _export_job.update({**outcome, "running": False, "phase": "complete" if outcome["message"] == "Complete" else "failed", "updated_at": time.time()})

    t = threading.Thread(target=_run, daemon=True)
    _export_thread = t
    t.start()
    return {"status": "started", "output_path": output, "job_id": _export_job["job_id"]}


@router.get("/export/progress/{job_id}")
async def export_progress(job_id: str = "default"):
    global _export_job
    if job_id != 'default' and job_id != _export_job.get('job_id'):
        raise HTTPException(404, '该导出任务已不存在，服务可能已重启或已开始新任务')
    return ExportStatusResponse(**_export_job)


def completed_output(job_id='default'):
    if job_id != 'default' and job_id != _export_job.get('job_id'):
        raise HTTPException(404, '找不到该导出结果')
    if _export_job.get('running') or _export_job.get('message') != 'Complete':
        raise HTTPException(409, '导出文件尚未就绪')
    path = Path(_export_job.get('output_path', ''))
    if not path.is_file():
        raise HTTPException(404, '导出文件已被移动或删除')
    return path.resolve()


@router.get('/export/download/{job_id}')
async def export_download(job_id: str, request: Request):
    from WebUI.service_launcher import _trusted
    from fastapi.responses import FileResponse
    if not _trusted(request.headers):
        raise HTTPException(403, '仅允许本机同源下载')
    path = completed_output(job_id)
    return FileResponse(path, filename=path.name, media_type='application/octet-stream')


@router.post("/export/cancel/{job_id}")
async def export_cancel(job_id: str = "default"):
    global _export_job
    if job_id != 'default' and job_id != _export_job.get('job_id'):
        raise HTTPException(409, '当前任务已改变，请刷新导出状态')
    if not _export_job["running"]:
        return {"status": "not_running"}
    _export_stop.set()
    _export_job.update({"message": "Cancelling..."})
    if not _job_alive():
        _reset_export_state("cancel: worker thread not alive")
        return {"status": "cancelled"}
    return {"status": "cancelling"}


@router.post("/export/reset")
async def export_reset():
    """强制复位导出状态（死局出口，空闲时调用也无害）。"""
    from starlette.concurrency import run_in_threadpool
    if not _export_start_guard.acquire(blocking=False):
        raise HTTPException(409, '导出正在检查或复位，请稍候')
    try:
        killed = await run_in_threadpool(_reset_export_state, "manual /export/reset")
        return {"status": "cancelling" if _job_alive() else "reset", "killed_children": killed}
    finally:
        _export_start_guard.release()


class ComputeEmbeddingsRequest(BaseModel):
    video_path: str = ""
    face_database: dict = {}  # {key: {thumb_url, label, ...}}


@router.post("/face/compute-embeddings")
def compute_embeddings(req: ComputeEmbeddingsRequest):
    """Compute ArcFace embeddings for all faces in the database and cluster them."""
    from MergeStudio.core.face_embedder import compute_embedding
    from MergeStudio.core.face_cluster import cluster_embeddings_dbscan
    import cv2
    import numpy as np
    from pathlib import Path

    try:
        from MergeStudio.api.routes_preview import _get_cache_dir
        cache_dir = _get_cache_dir()
    except Exception:
        cache_dir = Path(__file__).parent.parent / "workspace" / "preview_cache"

    face_db = req.face_database or {}
    if not face_db:
        return {"embeddings": {}, "clusters": {}, "embedding_count": 0, "failed": len(face_db)}

    embeddings = {}
    failed = 0

    for key, info in face_db.items():
        if isinstance(info, dict):
            # A saved project reference owns its source/crop. Never reuse the
            # current video's frame/face cache for a reference from another asset.
            face_img=None
            if info.get('landmarks') and req.video_path:
                cap=cv2.VideoCapture(req.video_path)
                try:
                    cap.set(cv2.CAP_PROP_POS_FRAMES,int(info.get('frame',key.split('_')[0])))
                    ok,image=cap.read()
                finally: cap.release()
                if ok:
                    from MergeStudio.core.export_pipeline import _identity_crop
                    face_img=_identity_crop(image,np.asarray(info['landmarks'],np.float32))
            elif str(info.get('thumb_url','')).startswith('data:image/'):
                import base64
                try: face_img=cv2.imdecode(np.frombuffer(base64.b64decode(info['thumb_url'].split(',',1)[1]),np.uint8),cv2.IMREAD_COLOR)
                except (ValueError,IndexError): pass
            if face_img is not None and face_img.size:
                try:
                    embeddings[key]=compute_embedding(face_img).tolist()
                    continue
                except Exception: pass
            from MergeStudio.api.routes_preview import _current_video
            if req.video_path and os.path.normcase(os.path.abspath(req.video_path))!=os.path.normcase(os.path.abspath(_current_video or '')):
                failed+=1
                continue
            parts = key.split('_')
            if len(parts) < 2:
                failed += 1
                continue
            fidx, fi = parts[0], parts[1]
            thumb_path = cache_dir / f"face_{fidx}_{fi}.jpg"
            if not thumb_path.exists():
                thumb_path = cache_dir / f"{key}.jpg"
            if thumb_path.exists():
                face_img = cv2.imread(str(thumb_path))
                if face_img is not None and face_img.size > 0:
                    try:
                        emb = compute_embedding(face_img)
                        embeddings[key] = emb.tolist()
                        continue
                    except Exception:
                        pass
        failed += 1

    if not embeddings:
        return {"embeddings": {}, "clusters": {}, "embedding_count": 0, "failed": failed}

    emb_dict = {k: np.array(v, dtype=np.float32) for k, v in embeddings.items()}
    clusters = cluster_embeddings_dbscan(emb_dict, eps=0.3, min_samples=1)

    return {
        "embeddings": embeddings,
        "clusters": clusters,
        "embedding_count": len(embeddings),
        "failed": failed,
    }
