"""三层缓存钥匙：分析 / 判定 / 合成。

一份"决定"只应该因为**它真正依赖的东西**变了才过期：

- **分析层 analysis**：源文件（路径+大小+mtime）、检测器与标记器的实现和权重、ArcFace、
  几何参数（face_margin/face_type/detect_mode）、检测角度、DFL aligned 目录版本。
  变了只能重跑逐帧检测与特征（L3，分钟级）。
- **判定层 policy**：人物参考与特征、人物绑定的模型、全局与局部身份阈值、忽略框、人工确认。
  变了只需要拿库里已存的特征重算判定（L1，纯 numpy，秒级）；
  若参考本身变了、需要重建短断恢复的分组，再跑一次恢复（L2，要解码帧做光流，十秒级）。
- **合成层 composition**：DFM 文件版本、XSeg/遮罩模式与其余合成参数。
  变了只影响合成，身份结论可以原样复用。

历史包袱（本次拆分要修的两处）：
1. 旧版把 **DFM 文件版本**塞进了身份签名，于是"换一个 DFM"会让整片身份结论作废；
2. 旧版把 **手工修复的版本号** 也塞了进去，于是"确认一处人物"立刻要求重新分析整片。

拆开之后：换 DFM 只动 composition；确认人物只动 policy；只有换检测器/标记器/对齐/源文件
才动 analysis。判定层与合成层的变化在**消费期**生效，不再作废分析结果。

本模块只做"算签名"，不做任何推理，也不读写磁盘上的计划文件。
"""
import hashlib
import json
from pathlib import Path

VERSION = 1

# 属于分析层（几何/对齐）的 config 键；其余 config 键归合成层。
ANALYSIS_CONFIG_KEYS = ('face_margin', 'face_type', 'detect_mode')


def digest(value):
    """稳定摘要：键排序、禁用 NaN，保证同一输入永远同一串。"""
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    ).hexdigest()


def file_version(path):
    """文件的"版本"= 真实路径 + 大小 + 纳秒 mtime；路径为空时返回 None。"""
    if not path:
        return None
    path = Path(path)
    stat = path.stat()
    return [str(path.resolve()), stat.st_size, stat.st_mtime_ns]


def _config(document):
    return document.get('config') or {}


def analysis(document, asset, versions=None, extra_models=()):
    """分析层签名：决定"要不要重新检测 + 重新算特征"。

    versions 由调用方传入（identity_plan.model_versions），保持它可被测试打桩；
    未传时退回本模块自带的实现。
    """
    from . import merge_diagnostics as diag

    config = _config(document)
    geometry = {key: config[key] for key in ANALYSIS_CONFIG_KEYS if key in config}
    angles = asset.get('angleSegments')
    if angles is None and len(document.get('assets') or []) == 1:
        angles = document.get('angleSegments', [])
    if versions is None:
        versions = detector_versions(document, extra_models)

    aligned = []
    if config.get('detect_mode') == 'skip_dfl':
        # DFL 源素材的 landmarks 直接读 aligned/*.jpg；换一张就得重读。
        folder = Path(asset['path']).parent / Path(asset['path']).stem / 'aligned'
        aligned = [file_version(path) for path in sorted(folder.glob('*.jpg'))]

    return digest(dict(
        version=VERSION,
        layer='analysis',
        # 素材全长（0..totalFrames-1）且按内容指纹（大小+头中尾哈希）绑定：
        # 改路径、移动/复制文件、修剪/重排/改名或改项目级跳过区间都不触发重分析；
        # 局部修复（repair_store / alignment_corrections）在消费期叠加，不再作废整片分析。
        source=diag.source_content_identity(asset['path']),
        detector=document.get('detector', 'YOLOv8'),
        landmarker=document.get('landmarker', 'insightface-2d106det'),
        models=versions,
        geometry=geometry,
        angles=angles or [],
        aligned=digest(aligned),
    ))


def policy(document, asset=None):
    """判定层签名：决定"要不要重算哪些脸属于谁"（L1，必要时 L2）。

    只收人物参考/绑定/阈值/人工决定；不收检测器，也不收 DFM。
    参考的键用"人物 id + 序号"，所以改名、重排人物卡不会改变判定层。
    """
    people = document.get('people') or []
    references, mapping = {}, {}
    for person in people:
        for index, reference in enumerate(person.get('references') or []):
            embedding = reference.get('embedding')
            if not embedding:
                continue
            references[str(person.get('id')) + ':' + str(index)] = [
                person.get('id'),
                [round(float(value), 6) for value in embedding],
            ]
        mapping[str(person.get('id'))] = person.get('model') or ''
    assets = document.get('assets') or []
    single = dict(asset or {})
    if not single and len(assets) == 1:
        single = assets[0]
    from .identity_neighbours import TRIAL_ENABLED, TRIAL_POLICY
    trial = {'neighbour_policy': TRIAL_POLICY} if TRIAL_ENABLED else {}
    return digest(dict(
        version=VERSION,
        layer='policy',
        **trial,
        references=references,
        models=mapping,
        threshold=float(document.get('identityThreshold', .5)),
        threshold_ranges=single.get('identityThresholdRanges')
            or (document.get('identityThresholdRanges', []) if len(assets) == 1 else []),
        ignored=single.get('identityIgnored') or [],
        confirms=single.get('identityConfirms') or [],
        original_ranges=single.get('originalRanges') or [],
    ))


def composition(document, asset=None, dfm_versions=None, extra_models=()):
    """合成层签名：换 DFM / 换遮罩 / 改合成参数只让这一层失效。"""
    if dfm_versions is None:
        dfm_versions = _default_dfm_versions(document, extra_models)
    config = _config(document)
    rest = {key: config[key] for key in config if key not in ANALYSIS_CONFIG_KEYS}
    return digest(dict(
        version=VERSION,
        layer='composition',
        dfm=dfm_versions,
        config=rest,
    ))


def reference_policy(document, asset):
    """Temporal anchors depend on references, not consumer-only manual labels."""
    clean = dict(asset, identityIgnored=[], identityConfirms=[])
    return policy(document, clean)


def reference_policy_from_settings(settings):
    """Recover the same basis for completed plans written before this field existed."""
    people = {}
    refs = settings.get('face_db', {})
    def order(key):
        prefix, _, suffix = key.rpartition(':')
        return (prefix or key, int(suffix) if suffix.isdigit() else 0)
    for key in sorted(refs, key=order):
        ref = refs[key]
        pid = ref['person_id']
        person = people.setdefault(pid, dict(id=pid, model=settings.get('face_model_map', {}).get(key, ''), references=[]))
        person['references'].append(dict(embedding=ref['embedding']))
    asset = dict(identityThresholdRanges=settings.get('identity_threshold_ranges', []))
    return reference_policy(dict(people=list(people.values()), assets=[asset],
                                 identityThreshold=settings.get('identity_threshold', .5)), asset)


def detector_versions(document, extra_models=()):
    """检测器/标记器/ArcFace 的版本。实现与权重都算，换权重即失效。

    ArcFace 一项同时锁模型文件与裁剪方式（face_embedder.FEATURE_CROP_VERSION）：
    换特征模型或换裁剪（如五点对齐替换整脸 128）都必须让分析层失效、整片重扫。
    """
    import inspect
    from . import face_embedder
    from .detector.factory import DetectorFactory, LandmarkFactory

    result = {'arcface': {'model': file_version(face_embedder._find_model()),
                          'crop': face_embedder.FEATURE_CROP_VERSION}}
    for factory, name in ((DetectorFactory, document.get('detector', 'YOLOv8')),
                          (LandmarkFactory, document.get('landmarker', 'insightface-2d106det'))):
        implementation = Path(inspect.getfile(factory._load(name)))
        weights = sorted(p for p in implementation.parent.iterdir()
                         if p.suffix.lower() in {'.onnx', '.task', '.tflite'})
        # 相邻变体一起算：换了同族权重也必须让已完成的分析失效。
        result[name] = {'implementation': file_version(implementation),
                        'weights': [file_version(path) for path in weights]}
    return result


def dfm_versions(document, extra_models=()):
    """只收 DFM：它们的版本属于合成层，不再污染分析层。"""
    from MergeStudio.api.media_library import resolve_model

    names = {person.get('model') for person in document.get('people') or []} | set(extra_models)
    result = {}
    for name in sorted(names - {'', None}):
        try:
            result[name] = file_version(resolve_model(name))
        except (OSError, ValueError):
            # 模型暂时找不到时保留一个标记，避免"缺失"与"未配置"混为一谈。
            result[name] = ['missing', name]
    return result


def _default_dfm_versions(document, extra_models=()):
    try:
        return dfm_versions(document, extra_models)
    except Exception:  # 目录不可读不该让整份计划算不出签名
        return {'error': 'unreadable'}


def stale_layers(token, document, asset, versions=None, dfms=None):
    """对比令牌与当前文档，返回哪几层过期（供 UI 与预览提示用）。

    token 里没有的层（旧版计划）按 analysis 处理，保持向后兼容。
    """
    token = token or {}
    out = []
    if token.get('analysisSignature') != analysis(document, asset, versions):
        out.append('analysis')
    if token.get('policySignature') != policy(document, asset):
        out.append('policy')
    if token.get('compositionSignature') != composition(document, asset, dfms):
        out.append('composition')
    return out
