"""Shared video/model state + the few endpoints the project flow still uses.

旧单视频流（/preview/analyze|remerge|recomposite|frame|debug|... 及 heat 预取）
已于 2026-11-07 退役：新项目流走 /sequence/*，会话由项目文档承载。
本模块现在只保留：当前视频/模型状态、/select-video、/preview/video-stream、
XSeg 会话、DFL 探测与合成参数构造（sequence_preview 共用）。
"""
import os
import cv2
import numpy as np
import onnxruntime
from pathlib import Path
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from MergeStudio.core.model_loader import model_loader
from MergeStudio.core.config import MergerConfigMasked

router = APIRouter()


class SelectVideoRequest(BaseModel):
    path: str

_current_video = None
_current_model_path = None
_current_predictor = None
_predictors = {}  # model_name -> predictor function (for multi-model)
_predictor_sizes = {}  # model_name -> input_size
# ── 会话 LRU 收缩 ──────────────────────────────────────────────────────
# onnxruntime session（GPU provider 下）加载后常驻显存。预览页反复换模型时
# 旧 predictor（闭包持有 session）+ session 从不清理，换 5 个模型就吃 5 份显存。
# 这里按最近使用收缩到上限：多人档（≤3 模型）+ 预览实验余量，正常流程碰不到。
_predictor_order = []  # model_key，最旧在前
_predictor_model_paths = {}  # model_key -> resolved path（收缩时卸 session 用）
_PREDICTOR_KEEP = 8
_current_fps = 0.0
_current_total_frames = 0
# ── Auto-load status (kept for GET /api/status shape; autoload itself retired) ──
AUTOLOAD_STATE = {"configured": False, "stage": "idle", "detail": ""}
_cache_dir = None

def _same_file(a, b):
    if not a or not b:
        return False
    try:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
    except Exception:
        return False


# AV1/10-bit sources software-decode at ~6 fps; the sibling H.264 proxy made by
# tools/make_proxy.ps1 (same resolution, 1:1 frame indexing) decodes ~7x faster,
# so interactive previews read frames from it whenever it is frame-compatible.
_preview_source = None
_preview_source_video = None



def _get_cache_dir():
    global _cache_dir
    if _cache_dir is None:
        _cache_dir = Path(__file__).parent.parent / "workspace" / "preview_cache"
        _cache_dir.mkdir(parents=True, exist_ok=True)
        # Clear old cache contents on startup without deleting the dir itself
        for old_file in _cache_dir.iterdir():
            try:
                if old_file.is_file():
                    old_file.unlink()
            except Exception:
                pass
    return _cache_dir


# ── DFL aligned index: one listing per aligned dir (mtime-invalidated) ──
# Frames are keyed by their *integer* frame number and face index, so zero-padding
# variations and gaps (filtered aligned sets keep their original face indices)
# are handled without any per-probe directory scans.
_aligned_index = {}



def _check_dfl(video_path: str) -> dict:
    """Check if video has a standard DFL project structure (video + same-name dir + aligned/)."""
    p = Path(video_path)
    video_stem = p.stem
    aligned_dir = p.parent / video_stem / "aligned"
    count = 0
    if aligned_dir.exists():
        count = len(list(aligned_dir.glob("*.jpg")))
    return {"is_dfl": count > 0, "aligned_dir": str(aligned_dir) if aligned_dir.exists() else "", "aligned_count": count}



@router.get("/preview/video-stream")
def video_stream():
    """Serve the source video file directly for native browser playback.
    Browser's <video> element uses GPU decoding (DXVA/VAAPI/VideoToolbox)
    through the platform's native media framework."""
    import mimetypes
    if _current_video is None:
        raise HTTPException(400, "No video loaded")
    video_path = Path(_current_video)
    if not video_path.exists():
        raise HTTPException(404, "Video file not found")
    media_type = mimetypes.guess_type(str(video_path))[0] or "application/octet-stream"
    return FileResponse(str(video_path), media_type=media_type)



def _config_from_dict(d: dict) -> MergerConfigMasked:
    valid_keys = [k for k in MergerConfigMasked.__init__.__code__.co_varnames
                  if k != 'self' and k != 'kwargs']
    kwargs = {k: v for k, v in d.items() if k in valid_keys}
    # Frontend sends color_transfer_mode as string ("rct", "lct", etc.) - convert to int
    if 'color_transfer_mode' in kwargs:
        if isinstance(kwargs['color_transfer_mode'], str):
            from MergeStudio.core.config import ctm_str_dict
            _raw = kwargs['color_transfer_mode']
            # 支持大小写不敏感匹配（前端 "none" → 后端 "None"）
            kwargs['color_transfer_mode'] = ctm_str_dict.get(_raw) or \
                                            ctm_str_dict.get(_raw.lower()) or \
                                            ctm_str_dict.get(_raw.capitalize(), 1)
        else:
            kwargs['color_transfer_mode'] = int(kwargs['color_transfer_mode'])
    # Ensure mask_mode is int
    if 'mask_mode' in kwargs:
        kwargs['mask_mode'] = int(kwargs['mask_mode'])
    return MergerConfigMasked(**kwargs)



@router.post("/select-video")
def select_video(req: SelectVideoRequest):
    path = req.path
    cap = cv2.VideoCapture(path)
    try:
        if not cap.isOpened():
            raise HTTPException(400, "Cannot open video: " + path)
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        fps = cap.get(cv2.CAP_PROP_FPS)
    finally:
        cap.release()
    set_current_video(path, total, fps)
    dfl_info = _check_dfl(path)
    return {"status": "ok", "total_frames": total, "fps": fps, "is_dfl": dfl_info["is_dfl"], "aligned_count": dfl_info["aligned_count"]}


def set_current_video(video_path: str, total_frames: int = 0, fps: float = 0.0):
    global _current_video, _current_fps, _current_total_frames
    global _preview_source, _preview_source_video
    if video_path and not os.path.isabs(video_path):
        # listings may hand out workspace-relative paths; pin them to the server's
        # real workspace so nothing depends on the process working directory
        _base = Path(__file__).resolve().parent.parent
        _roots = [os.getcwd(), str(_base / "workspace"), str(_base)]
        _abs = None
        for _r in _roots:
            _c = os.path.join(_r, video_path)
            if os.path.exists(_c):
                _abs = os.path.abspath(_c)
                break
        video_path = _abs or os.path.abspath(os.path.join(os.getcwd(), video_path))
    _current_video = video_path
    _current_fps = float(fps or 0.0)
    _current_total_frames = int(total_frames or 0)
    _preview_source, _preview_source_video = None, None  # re-resolve (sibling proxy?)


# Load XSeg models for mask extraction

def _xseg_model_path(kind):
    """统一库优先（XSeg/XSegLite 只存一处），旧身份夹布局兜底（2026-10-22）。"""
    try:
        from core import model_store
        p = model_store.resolve(kind)
        if p is not None:
            return p
    except Exception:
        pass
    sub, fname = ("XSeg", "XSeg.onnx") if kind == "XSeg" else ("XSegLite", "xseglite.onnx")
    return Path(__file__).parent.parent.parent / "workspace" / "model" / sub / fname


def _xseg_mask_output(sess):
    """挑真正是遮罩的那个输出名。

    XSegLite 有两个输出：'logits'（未过 sigmoid 的原始分数，mean≈-9）在前、
    'pred'（0-1 遮罩）在后。旧代码取 outputs[0] 拿到 logits，clip 到 0-1 后
    整幅归零 → 合成 alpha 全 0 → 看起来「选了 XSeg 反而不换脸」。
    """
    outs = sess.get_outputs()
    for o in outs:
        if 'pred' in o.name.lower():
            return o.name
    return outs[0].name


try:
    _xseg_model_file = _xseg_model_path("XSeg")
    _xseg_session = onnxruntime.InferenceSession(
        str(_xseg_model_file),
        providers=['CPUExecutionProvider'])
    _xseg_input = _xseg_session.get_inputs()[0].name
    _xseg_output = _xseg_mask_output(_xseg_session)
    print(f"[MergeStudio] XSeg model loaded ({Path(_xseg_model_file).name}, output={_xseg_output})")
except Exception as e:
    _xseg_session = None
    print(f"[MergeStudio] XSeg not available: {e}")

try:
    _xseglite_model_file = _xseg_model_path("XSegLite")
    _xseglite_session = onnxruntime.InferenceSession(
        str(_xseglite_model_file),
        providers=['CPUExecutionProvider'])
    _xseglite_input = _xseglite_session.get_inputs()[0].name
    _xseglite_output = _xseg_mask_output(_xseglite_session)
    print(f"[MergeStudio] XSegLite model loaded ({Path(_xseglite_model_file).name}, output={_xseglite_output})")
except Exception as e:
    _xseglite_session = None
    print(f"[MergeStudio] XSegLite not available: {e}")


def get_xseg_extractor(seg_mode: str):
    """Create XSeg mask extraction function based on seg_mode."""
    if seg_mode == 'xseg' and _xseg_session is not None:
        sess = _xseg_session
        inp_name = _xseg_input
        out_name = _xseg_output
        _shape = sess.get_inputs()[0].shape
        is_nchw = len(_shape) == 4 and _shape[1] in (1, 3)  # auto-detect NCHW
        size = 256
    elif seg_mode == 'xseglite' and _xseglite_session is not None:
        sess = _xseglite_session
        inp_name = _xseglite_input
        out_name = _xseglite_output
        _shape = sess.get_inputs()[0].shape
        is_nchw = len(_shape) == 4 and _shape[1] in (1, 3)
        size = 256
    else:
        return None

    def extractor(face_img_in):
        """Extract XSeg mask from face image, resize to model size, then resize back."""
        orig_h, orig_w = face_img_in.shape[:2]
        # Resize to XSeg model input size
        if orig_h != size or orig_w != size:
            face_resized = cv2.resize(face_img_in, (size, size),
                                      interpolation=cv2.INTER_CUBIC)
        else:
            face_resized = face_img_in
        # Always clip to 0-1 for float input (warp can produce out-of-range values)
        if face_resized.max() < 2.0:
            face_clip = np.clip(face_resized, 0, 1)
        else:
            face_clip = face_resized  # uint8 0-255, don't clip
        # Convert BGR→RGB (XSeg models trained on RGB)
        face_rgb = cv2.cvtColor(face_clip, cv2.COLOR_BGR2RGB)
        # Normalize (input is 0-1 float or 0-255 uint8)
        inp = face_rgb.astype(np.float32)
        if inp.max() > 1.0:
            inp /= 255.0
        if is_nchw:
            inp = np.transpose(inp, (2, 0, 1))[None, :, :, :]
        else:
            inp = inp[None, :, :, :]
        # Run XSeg（按名字取遮罩输出，别拿 outputs[0]——XSegLite 的 0 号是 logits）
        out = sess.run([out_name], {inp_name: inp})[0]
        # Squeeze to 2D mask
        out = np.squeeze(out)
        if out.ndim == 3:
            out = out[:, :, 0]
        # Clip to valid 0-1 range
        out = np.clip(out, 0, 1)
        # Resize back to original face size
        if out.shape[0] != orig_h or out.shape[1] != orig_w:
            out = cv2.resize(out, (orig_w, orig_h),
                             interpolation=cv2.INTER_CUBIC)
        return out.astype(np.float32)

    return extractor


def set_current_model(model_path: str):
    global _current_model_path, _current_predictor, _predictors
    _current_model_path = model_path
    try:
        session = model_loader.load_model(model_path)
        inp = session.get_inputs()[0]
        input_name = inp.name
        input_shape = inp.shape  # e.g. [1, 3, 256, 256] (NCHW) or [1, 416, 416, 3] (NHWC)
        print(f"[MergeStudio] Model input shape: {input_shape}")

        # Detect format: NCHW if channel dim (1) is 1/3, NHWC if last dim is 1/3
        is_nchw = len(input_shape) == 4 and input_shape[1] in (1, 3)
        if not is_nchw and len(input_shape) == 4:
            # Check last dim for NHWC (e.g. DFM has ['batch', 416, 416, 3])
            if isinstance(input_shape[3], (int, float)) and input_shape[3] in (1, 3):
                is_nchw = False  # NHWC
            elif all(not isinstance(d, (int, float)) for d in input_shape):
                is_nchw = True  # all strings, default NCHW
        # Get required input size
        if is_nchw:
            req_size = input_shape[2]  # NCHW: [N, C, H, W]
        else:
            req_size = input_shape[1]  # NHWC: [N, H, W, C]

        # Store model info for MergeMaskedFace
        from MergeStudio.core import merger as _merger_mod2
        _merger_mod2._model_input_size = req_size

        def predictor(face_img):
            # Resize to model's required size
            h, w = face_img.shape[:2]
            if h != req_size or w != req_size:
                face_img = cv2.resize(face_img, (req_size, req_size),
                                      interpolation=cv2.INTER_LANCZOS4)
            img = face_img.astype(np.float32)
            if is_nchw:
                input_tensor = np.transpose(img, (2, 0, 1))[None, :, :, :]
            else:
                input_tensor = img[None, :, :, :]  # NHWC
            outputs = session.run(None, {input_name: input_tensor})
            # Model outputs: [0]=face_mask(1ch), [1]=celeb_face(3ch), [2]=celeb_mask(1ch)
            # Find the 3-channel output (the actual swapped face)
            face_output = None
            for out in outputs:
                if out.ndim == 4 and out.shape[-1] == 3:
                    face_output = out
                    break
            if face_output is None:
                face_output = outputs[0]
                if face_output.shape[-1] == 1:
                    face_output = np.repeat(face_output, 3, axis=-1)

            # Extract masks from model outputs (0-1 range)
            pm, dm = None, None
            if len(outputs) >= 3:
                print(f"[MergeStudio] Model masks: pred range=[{outputs[0].min():.3f},{outputs[0].max():.3f}] mean={outputs[0].mean():.3f}, "
                      f"dst range=[{outputs[2].min():.3f},{outputs[2].max():.3f}] mean={outputs[2].mean():.3f}")
                m0 = np.squeeze(outputs[0])
                if m0.ndim == 3: m0 = m0[:, :, 0]
                pm = cv2.resize(m0.astype(np.float32), (req_size, req_size)) if m0.shape[:2] != (req_size, req_size) else m0.astype(np.float32)
                m2 = np.squeeze(outputs[2])
                if m2.ndim == 3: m2 = m2[:, :, 0]
                dm = cv2.resize(m2.astype(np.float32), (req_size, req_size)) if m2.shape[:2] != (req_size, req_size) else m2.astype(np.float32)

            # Keep in 0-1 range (merger works in 0-1)
            while face_output.ndim >= 5: face_output = face_output[0]
            if face_output.ndim == 4:
                face_output = face_output[0] if not is_nchw else np.transpose(face_output[0], (1, 2, 0))
            if face_output.ndim == 2:
                face_output = np.stack([face_output]*3, axis=-1)
            if face_output.shape[-1] > 3: face_output = face_output[:, :, :3]
            elif face_output.shape[-1] == 1: face_output = np.repeat(face_output, 3, axis=-1)
            if face_output.shape[:2] != (req_size, req_size):
                face_output = cv2.resize(face_output, (req_size, req_size), interpolation=cv2.INTER_LANCZOS4)

            # Return (face, pred_mask, dst_mask) tuple
            return (face_output, pm, dm)

        _current_predictor = predictor
        # Also store in multi-model dict keyed by model prefix
        from MergeStudio.core.identity_policy import model_id
        model_key = model_id(model_path)
        _predictors[model_key] = predictor
        from MergeStudio.core.identity_policy import model_id
        model_key = model_id(model_path)
        _predictor_sizes[model_key] = req_size
        # LRU 记账：当前 key 挪到最新位；超过上限就把最旧的一批
        # predictor + session 一起卸掉（换模型不再无限累积显存）。
        if model_key in _predictor_order:
            _predictor_order.remove(model_key)
        _predictor_order.append(model_key)
        _predictor_model_paths[model_key] = str(Path(model_path).resolve())
        if len(_predictor_order) > _PREDICTOR_KEEP:
            stale = _predictor_order[:-_PREDICTOR_KEEP]
            del _predictor_order[:-_PREDICTOR_KEEP]
            from MergeStudio.core.model_loader import model_loader as _ml
            for _k in stale:
                _predictors.pop(_k, None)
                _predictor_sizes.pop(_k, None)
                _p = _predictor_model_paths.pop(_k, None)
                if _p:
                    _ml.unload_model(_p)
            if stale:
                print(f"[MergeStudio] LRU 收缩：已卸载 {len(stale)} 个不活跃模型会话"
                      f"（上限 {_PREDICTOR_KEEP}，保多人档余量）")
        print(f"[MergeStudio] Predictor ready: {req_size}x{req_size}, {'NCHW' if is_nchw else 'NHWC'} (_predictors keys: {list(_predictors.keys())})")
    except Exception as e:
        import traceback
        traceback.print_exc()
        print("Failed to load model:", e)
        _current_predictor = None


def _set_model_input_size(pred_fn):
    """Set global _model_input_size to match the predictor's model."""
    from MergeStudio.core import merger as _merger_mod
    for name, p in _predictors.items():
        if p == pred_fn:
            sz = _predictor_sizes.get(name, _merger_mod._model_input_size)
            _merger_mod._model_input_size = sz
            return


_CONFIG_PATH = None

def _get_config_path():
    global _CONFIG_PATH
    if _CONFIG_PATH is None:
        _CONFIG_PATH = Path(__file__).parent.parent / "workspace" / "last_config.json"
    return _CONFIG_PATH

def _save_user_config(config_dict: dict):
    """Persist config so it survives server restarts."""
    import json
    try:
        _get_config_path().write_text(json.dumps(config_dict, ensure_ascii=False, indent=2))
    except Exception as e:
        print(f"[MergeStudio] Failed to save config: {e}")

@router.get("/preview/log")
async def preview_log(msg: str = ""):
    print(f"[Frontend] {msg}", flush=True)
    return {"status": "ok"}



class AlignFrameRequest(BaseModel):
    path: str
    frame_idx: int
    manual_rect: list | None = None
    detector: str | None = None
    landmarker: str | None = None
    config: dict = {}


@router.get("/preview/frame/{idx}")
def get_frame(idx: int, path: str | None = None, q: int = 85):
    """原帧读取（五官校正的画布底图；项目流预览走 /sequence/preview）。"""
    from .media_library import validate_video_path
    video = path or _current_video
    if not video:
        raise HTTPException(400, "No video loaded")
    source = validate_video_path(video)
    cap = cv2.VideoCapture(str(source))
    try:
        if not cap.isOpened():
            raise HTTPException(500, "Cannot open video: " + video)
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, frame = cap.read()
    finally:
        cap.release()
    if not ok:
        raise HTTPException(404, "Frame not found")
    _, jpeg = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, q])
    return Response(jpeg.tobytes(), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=60"})


@router.post("/preview/align-frame")
def align_frame(req: AlignFrameRequest):
    """五官校正专用：检测+对齐一帧，返回 68 点（不做身份判定与合成）。"""
    import numpy as np
    from MergeStudio.core.detector.factory import DetectorFactory, LandmarkFactory
    from MergeStudio.core.detector.pipeline import align_from_rect
    from MergeStudio.core.merge_diagnostics import detect_evidence
    from xlib.onnxruntime import get_cpu_device_info
    device = get_cpu_device_info()
    device._intra_threads = 2
    cap = cv2.VideoCapture(req.path)
    try:
        if not cap.isOpened():
            raise HTTPException(500, "Cannot open video: " + req.path)
        cap.set(cv2.CAP_PROP_POS_FRAMES, req.frame_idx)
        ok, image = cap.read()
    finally:
        cap.release()
    if not ok:
        raise HTTPException(404, "Frame not found")
    scale = min(1., 720 / image.shape[0])
    working = cv2.resize(image, None, fx=scale, fy=scale) if scale < 1 else image
    detector = DetectorFactory.create(req.detector or 'RetinaFace_10g', device)
    landmarker = LandmarkFactory.create(req.landmarker or 'insightface-2d106det', device)
    cfg = req.config or {}
    if req.manual_rect:
        faces = align_from_rect(landmarker, working, [float(v) for v in req.manual_rect])
    else:
        faces, _evidence = detect_evidence(detector, landmarker, working,
            face_type_str=cfg.get('face_type', 'whole_face'),
            margin=cfg.get('face_margin', .4), detection_angles=[0])
    if scale < 1:
        for f in faces:
            f['face_rect'] = [v / scale for v in f['face_rect']]
            f['landmarks'] = f['landmarks'] / scale
    return {'faces': [dict(face_rect=list(map(float, f['face_rect'])),
                           landmarks=np.asarray(f['landmarks']).tolist(),
                           alignment_quality=f.get('alignment_quality', {})) for f in faces]}
