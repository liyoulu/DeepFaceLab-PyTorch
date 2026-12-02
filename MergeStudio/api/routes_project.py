from pathlib import Path
import cv2
from fastapi import APIRouter, HTTPException
from MergeStudio.api.schemas import OpenProjectRequest, OpenProjectResponse, ModelLoadRequest
from MergeStudio.api.routes_preview import set_current_video, set_current_model

router = APIRouter()

# Store current workspace path for model loading
_current_workspace_path = None


def _get_workspace():
    """Get the resolved workspace path."""
    if _current_workspace_path:
        return Path(_current_workspace_path).resolve()
    return Path(".").resolve()


@router.post("/project/open", response_model=OpenProjectResponse)
def open_project(req: OpenProjectRequest):
    workspace = Path(req.path)
    if not workspace.exists():
        return OpenProjectResponse(status="error", message="Path not found: " + req.path)

    # Scan for video files
    video_path = None
    for ext in ['.mp4', '.avi', '.mov', '.mkv']:
        candidates = list(workspace.glob('*' + ext))
        if candidates:
            video_path = str(candidates[0])
            break

    total_frames = 0
    fps = 0.0
    width = 0
    height = 0
    if video_path:
        cap = cv2.VideoCapture(video_path)
        if cap.isOpened():
            total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            fps = cap.get(cv2.CAP_PROP_FPS)
            width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            cap.release()

    # Scan for models - group by prefix
    models = []
    model_dir = workspace / "model"
    if model_dir.exists():
        # Collect all model files by prefix
        model_groups = {}
        for f in model_dir.glob("*"):
            if f.suffix.lower() not in ('.dfm', '.pth', '.npy', '.dat'):
                continue
            # Extract prefix (name before _model, _data, _opt, etc.)
            name = f.stem
            prefix = name.split('_')[0] if '_' in name else name
            if prefix not in model_groups:
                model_groups[prefix] = {'has_dfm': False, 'files': []}
            model_groups[prefix]['files'].append(f.name)
            if f.suffix.lower() == '.dfm':
                model_groups[prefix]['has_dfm'] = True

        for prefix, info in model_groups.items():
            models.append({
                "name": prefix,
                "files": info['files'],
                "format": "dfm" if info['has_dfm'] else "dfl",
                "size_mb": 0,  # Grouped, no single size
            })

    # Scan aligned directory
    aligned_dir = workspace / "data_dst" / "aligned"
    aligned_count = 0
    has_aligned = aligned_dir.exists()
    if has_aligned:
        aligned_count = len(list(aligned_dir.glob("*.jpg")))

    # List video files
    videos = []
    for ext in ['.mp4', '.avi', '.mov', '.mkv']:
        for f in workspace.glob('*' + ext):
            videos.append(f.name)

    # Build DFL map for all videos
    video_dfl_map = {}
    for ext in ['.mp4', '.avi', '.mov', '.mkv']:
        for f in workspace.glob('*' + ext):
            from MergeStudio.api.routes_preview import _check_dfl
            dfl = _check_dfl(str(f))
            video_dfl_map[f.name] = dfl["is_dfl"]

    # Set current video for preview
    if video_path:
        set_current_video(video_path, total_frames, fps)

    # Save workspace path for model loading
    global _current_workspace_path
    _current_workspace_path = str(workspace.resolve())

    return OpenProjectResponse(
        status="ok",
        video_path=video_path,
        total_frames=total_frames,
        fps=fps,
        width=width,
        height=height,
        models=models,
        videos=videos,
        has_aligned=has_aligned,
        aligned_count=aligned_count,
        video_dfl_map=video_dfl_map,
    )


@router.get("/status")
async def get_status(lists: int = 0):
    """Lightweight status for page auto-sync & external verification.
    Polled by the frontend -- must stay cheap (no aligned-glob, no _check_dfl)."""
    from MergeStudio.api.routes_preview import (
        _current_video, _current_model_path, _current_predictor,
        _current_fps, _current_total_frames, AUTOLOAD_STATE,
    )
    resp = {
        "workspace": _current_workspace_path,
        "autoload": dict(AUTOLOAD_STATE),
        "preview_source": {"kind": "original"} if _current_video else None,
        "video": None,
        "model": None,
    }
    if _current_video:
        _p = Path(_current_video)
        resp["video"] = {
            "path": _current_video,
            "name": _p.name,
            "total_frames": _current_total_frames,
            "fps": _current_fps,
            # cheap DFL hint: same-name aligned dir exists (no file counting)
            "has_aligned_dir": (_p.parent / _p.stem / "aligned").is_dir(),
        }
    if _current_model_path:
        resp["model"] = {
            "path": _current_model_path,
            "name": Path(_current_model_path).stem,
            "file": Path(_current_model_path).name,
            "loaded": _current_predictor is not None,
        }
    if lists and _current_workspace_path:
        _ws = Path(_current_workspace_path)
        models = []
        model_dir = _ws / "model"
        if model_dir.exists():
            _groups = {}
            for f in model_dir.glob("*"):
                if f.suffix.lower() not in ('.dfm', '.pth', '.npy', '.dat'):
                    continue
                prefix = f.stem.split('_')[0] if '_' in f.stem else f.stem
                if prefix not in _groups:
                    _groups[prefix] = {'has_dfm': False, 'files': []}
                _groups[prefix]['files'].append(f.name)
                if f.suffix.lower() == '.dfm':
                    _groups[prefix]['has_dfm'] = True
            for prefix, info in _groups.items():
                models.append({"name": prefix, "files": info['files'],
                               "format": "dfm" if info['has_dfm'] else "dfl", "size_mb": 0})
        videos = [f.name for ext in ('.mp4', '.avi', '.mov', '.mkv')
                  for f in _ws.glob('*' + ext)]
        resp["models"] = models
        resp["videos"] = videos
    return resp


@router.get("/models")
async def list_models():
    return {"models": []}


@router.post("/models/load")
def load_model(req: ModelLoadRequest):
    from MergeStudio.api.media_library import resolve_model
    selected = resolve_model(req.name)
    name = req.name.lower()
    ws = _get_workspace()

    # Search for .dfm file matching the model name
    search_dirs = [ws / "model", ws, Path("model"), Path(".")]
    candidates = [selected] if selected else []
    for base in ([] if selected else search_dirs):
        if not base.exists():
            continue
        for f in base.iterdir():
            if f.suffix == '.dfm' and f.is_file():
                stem = f.stem.replace('_model', '').lower()
                if name in stem or name == stem or name in f.stem.lower():
                    candidates.append(f)

    if not candidates:
        raise HTTPException(404, "No .dfm model found for: " + req.name)

    # Pick the best match: exact stem match first, then any match
    target = None
    for c in candidates:
        if c.stem.replace('_model', '').lower() == name:
            target = c
            break
    if target is None:
        target = candidates[0]
    model_path = str(target.resolve())
    print(f"[MergeStudio] Loading model: {model_path}")
    set_current_model(model_path)
    # Verify predictor was set
    from MergeStudio.api.routes_preview import _current_predictor as _cp
    if _cp is None:
        print(f"[MergeStudio] WARNING: Model loaded but predictor is None - merge will not work")
        return {"status": "loaded", "name": str(target.name), "format": "dfm", "predictor_ready": False}
    print(f"[MergeStudio] Model loaded successfully, predictor ready")
    return {"status": "loading", "name": str(target.name), "format": "dfm", "predictor_ready": True}


@router.post("/models/export-to-dfm")
async def export_to_dfm(req: ModelLoadRequest):
    """Convert a .pth checkpoint to .dfm in a background subprocess job."""
    model_path = Path(req.name)
    if not model_path.exists():
        raise HTTPException(404, "Model not found: " + req.name)
    suffix = model_path.suffix.lower()
    if suffix != '.pth':
        raise HTTPException(400, "仅支持 .pth 转换（收到 " + suffix + "）；.npy 老模型请用项目根目录的 export_dfm.py")
    output = model_path.with_suffix('.dfm')
    if output.exists():
        raise HTTPException(400, "已存在转换结果：" + str(output))
    import threading
    import uuid
    job = uuid.uuid4().hex
    _conversion_jobs[job] = {"status": "converting", "source": str(model_path),
                             "output": str(output), "error": "", "stage": "load"}
    threading.Thread(target=_run_pth_conversion, args=(job, model_path, output), daemon=True).start()
    return {"status": "converting", "job": job, "source": str(model_path), "output": str(output)}


# 转换是分钟级操作：跑在子进程里（崩溃不连累服务），状态存这里供轮询。
_conversion_jobs = {}


def _run_pth_conversion(job, source, output):
    import subprocess
    import sys
    import threading
    from collections import deque
    root = Path(__file__).resolve().parents[2]
    lines = deque(maxlen=100)
    try:
        proc = subprocess.Popen(
            [sys.executable, "-m", "MergeStudio.core.model_converter", str(source), str(output)],
            cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, errors='replace', bufsize=1)

        def read_output():
            for line in proc.stdout:
                if line.startswith('[dfm-stage] '):
                    stage = line.strip().split(' ', 1)[1]
                    if stage in ('load', 'export', 'write'):
                        _conversion_jobs[job]['stage'] = stage
                else:
                    lines.append(line[-2000:])

        reader = threading.Thread(target=read_output, daemon=True)
        reader.start()
        try:
            proc.wait(timeout=1800)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            reader.join(timeout=5)
            raise TimeoutError('模型转换超过 30 分钟，已停止')
        reader.join(timeout=5)
        ok = proc.returncode == 0 and output.exists()
        _conversion_jobs[job].update(
            status="complete" if ok else "error",
            error="" if ok else ''.join(lines)[-2000:] or '转换进程失败或没有生成输出文件')
    except Exception as error:
        _conversion_jobs[job].update(status="error", error=str(error))


@router.get("/models/export-to-dfm/{job}")
async def export_to_dfm_status(job: str):
    state = _conversion_jobs.get(job)
    if state is None:
        raise HTTPException(404, "转换任务不存在或已过期")
    return dict(state)
