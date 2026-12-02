"""
ArcFace face embedding. Singleton ONNX session.

特征空间（2026-11 切换，实验依据 work/ceiling-lab/levers/五点对齐+r50重提特征，
已在重扫库 21187 张脸上复现验证）：
- 模型：modelhub/onnx/ArcFace/w600k_r50.onnx（InsightFace 模型库同表，CFP-FP/IJB-C
  都比 w600k_mbf 高 1.2/2.1 个点；RESEARCH.md 第 1 条）。
- 裁剪：ArcFace 五点对齐 112×112（reembed.py norm_crop 原样移植）。
- 旧特征（w600k_mbf + 整脸 128 裁剪）保留为回退：五点估计失败时走整脸裁剪，
  旧模型文件也保留在候选列表里兜底。

换模型或换裁剪都必须让分析层失效：版本由 feature_version() 提供，
identity_signatures.detector_versions 消费它，参考重提缓存用它做缓存键。
"""
import cv2
import numpy as np
import onnxruntime
import threading
from collections import OrderedDict
from hashlib import sha256
from pathlib import Path

# CPU 会话使用四个推理线程，分析线程可以单独选择 CUDA 会话。
INTRA_OP_THREADS = 4

ARCFACE_DST = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
                        [41.5493, 92.3655], [70.7299, 92.2041]], np.float32)

# 裁剪方式版本：变了它，分析签名与参考重提缓存一起失效。
FEATURE_CROP_VERSION = 'arcface-5pt-112-1'

_arcface_lock = threading.Lock()

# 显卡会话收益（重扫库实测）：10.3ms/张 vs CPU 46.6ms/张（bench_r50_session.py）。
# 设备选择在线程内生效。两个会话按需创建并复用，CUDA 不可用时回退到 CPU。
_preference = threading.local()
_cpu_session = None
_cuda_session = None


class AnalysisEmbeddingCache:
    """Bounded, task-local cache for byte-identical analysis crops."""

    def __init__(self, compute, capacity=8192):
        self.compute = compute
        self.capacity = capacity
        self.values = OrderedDict()
        self.hits = 0
        self.misses = 0

    @staticmethod
    def _key(image):
        image = np.ascontiguousarray(image)
        return image.shape, image.dtype.str, sha256(image).digest()

    def remember(self, image):
        vector = self.compute(image)
        key = self._key(image)
        self.values[key] = vector.copy()
        self.values.move_to_end(key)
        if len(self.values) > self.capacity:
            self.values.popitem(last=False)
        return vector

    def lookup(self, image):
        key = self._key(image)
        vector = self.values.get(key)
        if vector is None:
            self.misses += 1
            return self.compute(image)
        self.hits += 1
        self.values.move_to_end(key)
        return vector.copy()


def prefer_cuda(on):
    """为当前线程选择特征会话，其他线程保留各自的选择。"""
    _preference.cuda = bool(on)


def arcface_on_cuda():
    """当前特征会话是否落在 CUDA（用于日志与诊断）。"""
    if getattr(_preference, 'cuda', False) and _cuda_session is not None:
        return _session_on_cuda(_cuda_session)
    return False


def _find_model():
    """Find ArcFace ONNX model, checking multiple possible locations."""
    # Locations to check in priority order. w600k_r50 是当前特征空间的模型；
    # w600k_mbf 只作旧环境兜底（特征空间由 feature_version 一并锁住）。
    candidates = [
        Path(__file__).parent.parent.parent / "modelhub" / "onnx" / "ArcFace" / "w600k_r50.onnx",
        Path(__file__).parent.parent.parent / "modelhub" / "onnx" / "ArcFace" / "w600k_mbf.onnx",
        Path(__file__).parent.parent.parent / "workspace" / "model" / "ArcFace" / "arcface.onnx",
    ]
    for p in candidates:
        if p.exists():
            return str(p)
    raise FileNotFoundError(
        f"ArcFace model not found. Checked: {[str(c) for c in candidates]}"
    )


def feature_version():
    """当前特征空间的版本：模型文件（路径+大小+mtime）+ 裁剪方式。

    identity_signatures.detector_versions 用它锁分析层；reference_vectors 用它做
    参考重提缓存键。两边必须看到同一个值，所以都走本函数。
    """
    from .identity_signatures import file_version
    return {'model': file_version(_find_model()), 'crop': FEATURE_CROP_VERSION}


def _get_arcface_session():
    global _cpu_session, _cuda_session
    use_cuda = getattr(_preference, 'cuda', False)
    session = _cuda_session if use_cuda else _cpu_session
    if session is not None:
        return session, session.get_inputs()[0].name
    with _arcface_lock:
        session = _cuda_session if use_cuda else _cpu_session
        if session is None:
            model_path = _find_model()
            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = INTRA_OP_THREADS
            options.inter_op_num_threads = 1
            providers = ['CPUExecutionProvider']
            if use_cuda:
                try:
                    from .analysis_jobs import _enable_cuda_dlls
                    _enable_cuda_dlls()
                    providers = ['CUDAExecutionProvider', 'CPUExecutionProvider']
                except Exception:
                    providers = ['CPUExecutionProvider']
            try:
                session = onnxruntime.InferenceSession(str(model_path), sess_options=options, providers=providers)
            except Exception:
                if not use_cuda:
                    raise
                session = onnxruntime.InferenceSession(str(model_path), sess_options=options,
                                                       providers=['CPUExecutionProvider'])
            if use_cuda and not _session_on_cuda(session):
                # CUDA provider 静默失败时 onnxruntime 自己回 CPU——显式重开纯 CPU
                # 会话，保证 _arcface_on_cuda 标志与事实一致。
                session = onnxruntime.InferenceSession(str(model_path), sess_options=options,
                                                       providers=['CPUExecutionProvider'])
                providers = ['CPUExecutionProvider']
            print('[Embedder] ArcFace 特征会话：%s' % ('GPU' if _session_on_cuda(session) else 'CPU'), flush=True)
            if use_cuda:
                _cuda_session = session
            else:
                _cpu_session = session
    return session, session.get_inputs()[0].name


def _session_on_cuda(session):
    inner = getattr(session, 'sess', session)
    try:
        return 'CUDAExecutionProvider' in list(inner.get_providers())
    except AttributeError:
        return False


def compute_embedding(face_img: np.ndarray) -> np.ndarray:
    """
    Compute 512-dim embedding from a face image.
    face_img: uint8 BGR, any size (will be resized to 112x112 internally).
    Returns: float32 array of shape (512,), L2-normalized.
    """
    sess, inp_name = _get_arcface_session()
    h, w = face_img.shape[:2]
    if (h, w) != (112, 112):
        face_img = cv2.resize(face_img, (112, 112), interpolation=cv2.INTER_CUBIC)
    # BGR to RGB, normalize to [-1, 1]
    rgb = cv2.cvtColor(face_img, cv2.COLOR_BGR2RGB).astype(np.float32)
    rgb = (rgb - 127.5) / 127.5
    # NHWC → NCHW
    blob = np.transpose(rgb, (2, 0, 1))[None, :, :, :]
    output = sess.run(None, {inp_name: blob})[0]
    embedding = output.squeeze()  # (512,)
    # L2 normalize
    norm = np.linalg.norm(embedding)
    if norm > 0:
        embedding = embedding / norm
    return embedding.astype(np.float32)


def compute_embedding_rgb(face_rgb: np.ndarray) -> np.ndarray:
    """
    Compute 512-dim embedding from an RGB face image.
    face_rgb: uint8 RGB, any size.
    """
    img = cv2.cvtColor(face_rgb, cv2.COLOR_RGB2BGR)
    return compute_embedding(img)


def arcface_crop(frame, landmarks, size=112):
    """insightface 标准五点对齐（reembed.py norm_crop 原样移植）。

    68 点 → 5 点（左眼、右眼、鼻尖、左嘴角、右嘴角）→ 相似变换到 ArcFace 模板，
    直接输出 size×size。关键点形状不合法或相似变换解不出来（共线/退化）时返回 None。
    """
    points = np.asarray(landmarks, dtype=np.float32)
    if points.shape != (68, 2) or not np.isfinite(points).all():
        return None
    kps = np.float32([points[36:42].mean(0), points[42:48].mean(0),
                      points[30], points[48], points[54]])
    matrix, _ = cv2.estimateAffinePartial2D(kps, ARCFACE_DST, method=cv2.LMEDS)
    if matrix is None:
        return None
    return cv2.warpAffine(frame, matrix, (size, size), flags=cv2.INTER_CUBIC)


def identity_crop_whole_face(frame, landmarks):
    """旧特征空间的裁剪：128px WHOLE_FACE 整脸。保留作回退，不再主动使用。

    Match the 128px WHOLE_FACE thumbnails used by the preview reference.
    原 export_pipeline._identity_crop：身份裁剪属于特征提取件，不是导出引擎的
    私有工具（analysis_jobs/identity_plan/project_analysis/预览都在用）。
    export_pipeline 保留同名别名，既有导入不受影响。
    """
    from facelib import FaceType, LandmarksProcessor
    points = np.asarray(landmarks, dtype=np.float32)
    if points.shape != (68, 2) or not np.isfinite(points).all():
        return None
    matrix = LandmarksProcessor.get_transform_mat(points, 128, face_type=FaceType.WHOLE_FACE)
    return cv2.warpAffine(frame, matrix, (128, 128), flags=cv2.INTER_CUBIC)


def identity_crop(frame, landmarks):
    """身份裁剪：五点对齐 112×112（当前特征空间）；五点解不出来时回退整脸 128。

    所有特征消费方（分析、预览、导出、参考重提）都经由本函数，保证同一空间。
    返回 None 表示该脸没有可用的身份裁剪（关键点不合法且整脸也失败）。
    """
    crop = arcface_crop(frame, landmarks)
    if crop is not None:
        return crop
    return identity_crop_whole_face(frame, landmarks)
