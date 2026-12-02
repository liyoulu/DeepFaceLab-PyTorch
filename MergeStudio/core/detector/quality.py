"""五官对齐质量判定：贴边/遮挡导致 106 点跑偏时，先自动发现再决定怎么救。

为什么需要：检测器漏检好办（没有框），但"有框、点却错位"更危险 ——
它会一路带到 align 矩阵，合出来的脸是歪的，而界面上看不出异常。

判据只用几何关系（不依赖模型，快）：
- 眼睛在嘴上方、左眼在右眼左边（正立人脸）；
- 鼻尖夹在眼睛与嘴之间；
- 双眼间距 / 脸宽在合理区间（太小=点聚成一团，太大=点散开）；
- 点云跨度不能退化成一条线；
- 点云外接框与检测框不能差太多（差太多说明点跑到脖子/头发上了）。
"""
from __future__ import annotations

import numpy as np

# 68 点标准分区
EYE_LEFT = slice(36, 42)
EYE_RIGHT = slice(42, 48)
MOUTH = slice(48, 68)
NOSE_TIP = 30

# 合理区间（按人脸比例，宽松取值，只抓明显错误）
IOCR_MIN, IOCR_MAX = 0.12, 0.62      # 双眼间距 / 脸宽
MAX_BOX_RATIO = 2.6                  # 点云框面积 / 检测框面积 上限
MIN_SPAN_RATIO = 0.18                # 点云跨度 / 检测框边长 下限


def to_68(landmarks):
    """把标记点统一成 68 点（106 点先降采样）。"""
    pts = np.asarray(landmarks, dtype=np.float32)
    if pts.ndim != 2 or pts.shape[0] < 5:
        return None
    if pts.shape[0] == 106:
        from MergeStudio.core.detector.landmarks import landmark106to68
        return np.asarray(landmark106to68(pts), dtype=np.float32)
    return pts


def check(landmarks, face_rect=None):
    """返回 (ok, reasons, score)。score 越大越好，便于排序/打日志。"""
    pts = to_68(landmarks)
    if pts is None or pts.shape[0] != 68 or pts.shape[1] < 2 or not np.isfinite(pts).all():
        return False, ['点数不足（%d）' % (0 if pts is None else pts.shape[0])], 0.0

    reasons = []
    score = 1.0

    eye_l = pts[EYE_LEFT].mean(axis=0)
    eye_r = pts[EYE_RIGHT].mean(axis=0)
    mouth = pts[MOUTH].mean(axis=0)
    nose = pts[NOSE_TIP]

    # Evaluate anatomy in the face's own orientation, including 90/180-degree faces.
    eye_axis = eye_r - eye_l
    iod = float(np.linalg.norm(eye_axis))
    if iod < 1e-3:
        return False, ['双眼点退化'], 0.0
    right = eye_axis / iod
    down = np.array([-right[1], right[0]])
    local = (pts - (eye_l+eye_r)/2) @ np.stack([right,down],axis=1)
    eye_l_local = local[EYE_LEFT].mean(0)
    eye_r_local = local[EYE_RIGHT].mean(0)
    mouth_local = local[MOUTH].mean(0)
    nose_local = local[NOSE_TIP]

    # 1) 眼睛必须在嘴上方（允许一点倾斜，用容差而不是硬判）
    tolerance = max(.01*iod, .1)
    if not (eye_l_local[1] < mouth_local[1] - tolerance and eye_r_local[1] < mouth_local[1] - tolerance):
        reasons.append('眼睛不在嘴上方')
        score -= 0.5

    # 2) 左眼在右眼左侧
    if eye_r_local[0] - eye_l_local[0] <= 0:
        reasons.append('双眼左右颠倒（脸转反/点错位）')
        score -= 0.5

    # 3) 鼻尖在眼睛与嘴之间（纵向）
    if not (eye_l_local[1] - .1*iod < nose_local[1] < mouth_local[1] + .1*iod):
        reasons.append('鼻尖不在眼睛与嘴之间')
        score -= 0.3

    x0, y0 = pts[:, 0].min(), pts[:, 1].min()
    x1, y1 = pts[:, 0].max(), pts[:, 1].max()
    width, height = max(1.0, x1 - x0), max(1.0, y1 - y0)

    # 4) 双眼间距 / 脸宽
    local_width, local_height = np.ptp(local,axis=0)
    ratio = iod / max(1.0,float(local_width))
    if ratio < IOCR_MIN:
        reasons.append('双眼间距过小（点聚成一团）')
        score -= 0.4
    elif ratio > IOCR_MAX:
        reasons.append('双眼间距过大（点散到脸外）')
        score -= 0.4

    # 5) 点云不能退化
    if min(local_width, local_height) / max(1.,local_width, local_height) < 0.25:
        reasons.append('点云退化成一条线')
        score -= 0.5

    # 6) 与检测框的相容性
    if face_rect is not None and len(face_rect) >= 4:
        bl, bt, br, bb = [float(v) for v in face_rect[:4]]
        box_w = max(1.0, br - bl)
        box_h = max(1.0, bb - bt)
        if min(width, height) < MIN_SPAN_RATIO * min(box_w, box_h):
            reasons.append('点云相对检测框过小')
            score -= 0.3
        if width * height > MAX_BOX_RATIO * box_w * box_h:
            reasons.append('点云远超检测框（跑到脖子/头发）')
            score -= 0.4
        # 点云应基本落在框内（允许 15% 溢出）
        margin_x, margin_y = box_w * 0.15, box_h * 0.15
        outside = ((pts[:, 0] < bl - margin_x) | (pts[:, 0] > br + margin_x) |
                   (pts[:, 1] < bt - margin_y) | (pts[:, 1] > bb + margin_y))
        if outside.mean() > 0.25:
            reasons.append('超过 1/4 的点落在检测框外')
            score -= 0.4

    ok = not reasons
    return ok, reasons, max(0.0, round(score, 3))
