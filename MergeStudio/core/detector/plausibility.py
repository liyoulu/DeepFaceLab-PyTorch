"""检测框进关键点/特征之前的门槛：把纹理误检框挡在标点之前，真脸放行。

为什么需要：TinyMog 这类召回优先的检测器会把渔网袜、网纹等周期性纹理也检成
脸框（真实案例：32501 帧基准素材上 alignment_failed 从 YOLOv8 的 10 帧爆到
6484 帧）。这些框一路走进 2d106 标点、三种 margin 重试、特征提取，全都救不
回来，还把「有一张好脸 + 一个垃圾框」的帧在 frame_status 里毒化成
alignment_failed（1978 帧）。在框进标点器之前用几何合理性挡一道：
- 双眼间距 / 框宽 必须在人脸量级（IOD_REL_MIN..MAX）——纹理框的五点要么挤在
  一角要么散到框外，比例立刻露馅；
- 五点摆布要像脸：眼在嘴上方、左右眼不颠倒、鼻尖夹在中间、嘴宽与眼距同量级。

门槛只作用于「带检测五点」的候选（TinyMog 单角度路径恒有五点）；多角度/无五点
路径只有框本身的合法性检查，不受影响。检测分数与最小边过滤仍由检测器自己的
threshold / min_face_size 负责，这里不重复也不收紧——真实脸召回优先。

实测（32501 帧素材 460 帧分层抽样重放，2026-11-29）：
- 对齐失败帧 200 抽样：55.5% 离开 alignment_failed（43.5% → not_detected，
  12% 毒化解除回到已认出）；已认出/找回帧抽样零丢失（300 张 ≥0.25 真脸全部放行）。
- ≥0.25 的垃圾框 53% 被挡（不再进标点器）。
"""
from __future__ import annotations

import numpy as np

# 双眼间距 / 检测框宽 的合理区间。实测 300 张已对齐真脸全部落在 [0.20, 0.65)，
# 误检框要么 <0.2（五点挤成一小撮）要么 >0.65（五点散在框外）。
IOD_REL_MIN = 0.20
IOD_REL_MAX = 0.65

# 嘴宽 / 眼距 的合理倍数区间（人脸约 0.8~1.2，宽松取值只抓明显异常）。
MOUTH_W_MIN = 0.35
MOUTH_W_MAX = 2.5


def anatomy_ok(kps) -> bool:
    """检测五点在自身朝向下是否摆成一张脸（纯几何，无模型调用）。

    kps 顺序按 SCRFD 约定：[左眼(图左), 右眼(图右), 鼻尖, 左嘴角, 右嘴角]。
    以双眼连线为横轴建立局部坐标系（与 quality.check 对 68 点的做法一致），
    允许任意倾角；倒脸/镜像、五官错位都会被抓住。kps 不足五个或有非有限值
    视为不像脸。
    """
    p = np.asarray(kps, np.float32)
    if p.ndim != 2 or p.shape[0] < 5 or p.shape[1] < 2 or not np.isfinite(p[:5]).all():
        return False
    iod = float(np.linalg.norm(p[1] - p[0]))
    if iod < 1e-3:
        return False
    right = (p[1] - p[0]) / iod
    down = np.array([-right[1], right[0]])
    local = (p[:5] - p[:2].mean(0)) @ np.stack([right, down], axis=1)
    eye_l, eye_r, nose, mouth_l, mouth_r = local
    if not max(eye_l[1], eye_r[1]) < min(mouth_l[1], mouth_r[1]):   # 眼在嘴上方
        return False
    if not eye_r[0] > eye_l[0]:                                     # 左右眼不颠倒
        return False
    eyes_y, mouth_y = (eye_l[1] + eye_r[1]) / 2, (mouth_l[1] + mouth_r[1]) / 2
    if not eyes_y - 0.1 * iod < nose[1] < mouth_y + 0.1 * iod:      # 鼻尖夹在眼嘴之间
        return False
    mouth_w = abs(mouth_r[0] - mouth_l[0])
    if not MOUTH_W_MIN * iod < mouth_w < MOUTH_W_MAX * iod:         # 嘴宽与眼距同量级
        return False
    return True


def plausible(box, kps) -> bool:
    """单个检测候选的几何合理性。box=(l,t,r,b)，kps=五点或 None。

    没有五点的候选（多角度检测等）只做框本身的合法性检查。
    """
    l, t, r, b = (float(v) for v in box[:4])
    if not (np.isfinite([l, t, r, b]).all() and r > l and b > t):
        return False
    if kps is None:
        return True
    p = np.asarray(kps, np.float32)
    if p.ndim != 2 or p.shape[0] < 5:
        return True                     # 五点缺失无法判断，交给标点后的 quality 门
    if not anatomy_ok(p):
        return False
    iod = float(np.linalg.norm(p[1] - p[0]))
    ratio = iod / max(1.0, r - l)
    return IOD_REL_MIN <= ratio <= IOD_REL_MAX


def filter_faces(faces):
    """过滤检测器输出。faces: [(box, kps_or_None), ...] -> 同构列表。"""
    return [entry for entry in faces if plausible(entry[0], entry[1])]


def filter_boxes(boxes):
    """过滤纯框列表（detector.extract 的返回形态）。"""
    return [b for b in boxes if plausible(b, None)]


class GatedDetector:
    """给检测器套上几何门槛；标点之前把误检框挡掉。

    只拦截 extract / extract_with_kps 的输出，其余属性全部透传
    （DetectorEvidence 的计数因此只统计过门槛后的候选：候选全被挡的帧
    顺理成章记 not_detected，而不是 alignment_failed）。
    """

    def __init__(self, detector):
        self._detector = detector

    def __getattr__(self, name):
        # extract_with_kps 的能力跟随被包装的检测器：它没有时包装器也必须
        # "没有"（hasattr 为 False）。此前无条件定义该方法，pipeline.detect_and_align
        # 用 hasattr 探测能力被误判，YoloV8Face（只有 extract）整片崩成
        # processing_failed——能力探测必须走 __getattr__ 让缺失自然抛 AttributeError。
        if name == 'extract_with_kps':
            inner = getattr(self._detector, name)
            return lambda img, *args, **kwargs: filter_faces(inner(img, *args, **kwargs))
        return getattr(self._detector, name)

    def extract(self, img, *args, **kwargs):
        result = self._detector.extract(img, *args, **kwargs)
        if result and isinstance(result[0], list):
            return [filter_boxes(result[0])] + list(result[1:])
        return filter_boxes(result or [])
