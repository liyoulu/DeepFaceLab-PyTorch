"""参考脸的特征空间迁移：把项目文档里的参考重新提进当前特征空间（带缓存）。

人物参考在文档里存的是「创建当时那个特征空间」的特征。分析管线切换特征空间后，
所有构造 face_db 的地方（identity_plan.settings_for 与 project_document.compile_plan）
都必须拿到当前空间的特征——绝不把旧空间特征混进当前空间比较。

每条参考都带来源（frame/rect/assetId），重提=从源素材读帧 → 五点对齐裁剪 → 当前模型
提特征。缓存两层：
- 进程内 dict：同一文档 revision 内的重复调用零成本；
- 磁盘 JSON：按「素材指纹 + 特征版本」一份，compile_plan 重开进程/换 revision 后
  也不再重算。落在 diag.ROOT/reference-vectors/，隔离根目录（测试/e2e）自动隔离。

重提失败（素材读不了、帧上找不到脸等）一律抛 ValueError，报错让用户重新选参考，
绝不回退用文档里的旧空间特征。
"""
import json
import threading
from pathlib import Path

import numpy as np

_LOCK = threading.Lock()
_MEMORY = {}          # 缓存文件路径 → {key: [512 floats]}


def _feature_tag():
    from .face_embedder import feature_version
    from .identity_signatures import digest
    return digest(feature_version())[:20]


def _cache_path(asset_path):
    from . import merge_diagnostics as diag, project_document as projects
    return diag.ROOT / 'reference-vectors' / ('%s-%s.json' % (projects.fingerprint(asset_path), _feature_tag()))


def _load_cache(path):
    with _LOCK:
        cached = _MEMORY.get(str(path))
        if cached is not None:
            return cached
        try:
            cached = json.loads(Path(path).read_text('utf-8')).get('references', {})
        except (OSError, ValueError):
            cached = {}
        _MEMORY[str(path)] = cached
        return cached


def _save_cache(path, cached):
    with _LOCK:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(dict(feature=_feature_tag(), references=cached),
                                         ensure_ascii=False), 'utf-8')


def reembed_reference(video_path, frame, rect, landmarker='insightface-2d106det', face_type='whole_face'):
    """从源素材读参考帧，重定位参考脸并按当前特征空间提特征（512 维单位向量）。

    与参考创建时的路径同族（project_analysis.scan_video：align_from_rect 默认 margin
    的方框重定位），只是裁剪/模型换成当前特征空间。任何一步失败都抛 ValueError。
    """
    import cv2
    from .detector.factory import LandmarkFactory
    from .detector.pipeline import align_from_rect
    from .face_embedder import identity_crop, compute_embedding
    from xlib.onnxruntime import get_cpu_device_info
    try:
        capture = cv2.VideoCapture(str(video_path))
        if not capture.isOpened():
            raise ValueError('素材打不开（%s）' % video_path)
        try:
            capture.set(cv2.CAP_PROP_POS_FRAMES, int(frame))
            ok, image = capture.read()
        finally:
            capture.release()
        if not ok or image is None:
            raise ValueError('无法从素材读取第 %d 帧' % frame)
        faces = align_from_rect(LandmarkFactory.create(landmarker, get_cpu_device_info()),
                                image, np.asarray(rect, np.float32), face_type)
        if not faces:
            raise ValueError('在参考帧上找不到参考脸（请核对 frame/rect）')
        crop = identity_crop(image, np.asarray(faces[0]['landmarks'], np.float32))
        if crop is None:
            raise ValueError('参考脸关键点无法对齐')
        vector = compute_embedding(crop)
        if not np.isfinite(vector).all() or float(np.linalg.norm(vector)) <= 0:
            raise ValueError('参考脸特征计算失败')
        return vector / float(np.linalg.norm(vector))
    except ValueError:
        raise
    except Exception as error:
        raise ValueError('参考重提失败：%s' % error) from error


def document_reference_vectors(document):
    """文档全部有效参考在当前特征空间的特征。

    返回 {key: np.float32 单位向量}，key 与 face_db 的键一致（personId:序号）。
    有一处重提不了就整体失败：判定要么全在当前空间，要么明确报错，绝不混空间。
    """
    assets = {a['id']: a for a in document.get('assets') or []}
    wanted = []
    for person in document.get('people') or []:
        for index, reference in enumerate(person.get('references') or []):
            if not reference.get('embedding'):
                continue
            key = str(person['id']) + ':' + str(index)
            asset = assets.get(reference.get('assetId'))
            frame, rect = reference.get('frame'), reference.get('rect')
            if asset is None or not isinstance(frame, int) or isinstance(frame, bool) \
                    or not isinstance(rect, (list, tuple)) or len(rect) != 4:
                raise ValueError('人物「%s」的第 %d 条参考缺少来源帧信息，无法换算到当前特征空间，'
                                 '请在人物卡重新选择参考' % (person.get('name') or person['id'], index))
            wanted.append((key, asset['path'], frame, rect, person))
    if not wanted:
        return {}
    out = {}
    for path in dict.fromkeys(entry[1] for entry in wanted):
        try:
            cache = _load_cache(_cache_path(path))
        except OSError as error:
            raise ValueError('参考所在素材不可读（%s），请在人物卡重新选择参考' % path) from error
        for key, asset_path, frame, rect, person in wanted:
            if asset_path != path:
                continue
            vector = cache.get(key)
            if vector is None:
                vector = [float(v) for v in reembed_reference(asset_path, frame, rect,
                                                              (document.get('landmarker') or 'insightface-2d106det'),
                                                              (document.get('config') or {}).get('face_type', 'whole_face'))]
                cache[key] = vector
                _save_cache(_cache_path(asset_path), cache)
            out[key] = np.asarray(vector, np.float32)
    return out
