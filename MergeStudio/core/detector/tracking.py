"""检测失败时的兜底：用上一帧的 106 点做光流跟踪，推出这一帧的框。

背景（2026-10-22 实测）：
- 脸被画面切掉约 1/3 以上时，任何检测器都会漏检（切 180px 起 100% 漏）；
- 逐帧手动画框不现实（一个镜头几百帧）。

做法：检测不到脸时，拿"上一次成功检出"的点位，用 LK 光流跟踪到当前帧：
- 点跟着脸走 → 框和 landmarks 一起更新；
- 跟踪质量用前后向一致性（forward-backward error）把关，超阈值就判"跟丢"，
  宁可不出结果，也不给错的脸（错框比没框更糟，会直接毁掉合成结果）。
"""
from __future__ import annotations

import numpy as np

# 前后向一致性阈值（像素）。超过说明这一点跟丢了。
FB_ERROR = 2.0
# 至少这么多比例的点必须是"好点"，否则整张脸判跟丢
MIN_GOOD_RATIO = 0.55
LK_PARAMS = dict(winSize=(21, 21), maxLevel=3,
                 criteria=(3, 20, 0.03))   # cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT


def track_landmarks(prev_gray, gray, prev_points):
    """把上一帧的点跟到当前帧。返回 (points, ok_ratio, mean_err) 或 None。

    points 形状 (N, 2)，与输入同序；跟丢时为 None。
    """
    import cv2

    pts = np.asarray(prev_points, dtype=np.float32).reshape(-1, 1, 2)
    if pts.size == 0 or not np.isfinite(pts).all() or prev_gray.shape != gray.shape:
        return None

    nxt, status, _ = cv2.calcOpticalFlowPyrLK(prev_gray, gray, pts, None, **LK_PARAMS)
    if nxt is None or status is None:
        return None
    # 反向再跟一次，做前后向一致性校验（跟错的点会明显偏离）
    back, status_back, _ = cv2.calcOpticalFlowPyrLK(gray, prev_gray, nxt, None, **LK_PARAMS)
    if back is None or status_back is None:
        return None

    forward = pts.reshape(-1, 2)
    tracked = nxt.reshape(-1, 2)
    returned = back.reshape(-1, 2)
    good = (status.reshape(-1) == 1) & (status_back.reshape(-1) == 1)
    error = np.linalg.norm(forward - returned, axis=1)
    good &= (error <= FB_ERROR) & np.isfinite(tracked).all(axis=1)
    h, w = gray.shape[:2]
    good &= ((tracked[:,0] >= 0) & (tracked[:,0] < w) &
             (tracked[:,1] >= 0) & (tracked[:,1] < h))

    ratio = float(good.mean()) if good.size else 0.0
    if ratio < MIN_GOOD_RATIO:
        return None

    # A similarity transform also carries rotation/scale for hidden points.
    # A global good-point ratio alone can accept eyes lost while the neck tracks.
    if len(pts) == 68:
        if sum(good[a:b].mean() >= .4 for a,b in [(17,27),(27,36),(36,42),(42,48),(48,68)]) < 3:
            return None
    transform, inliers = cv2.estimateAffinePartial2D(forward[good], tracked[good],
        method=cv2.RANSAC, ransacReprojThreshold=FB_ERROR, maxIters=500)
    if transform is None or inliers is None or inliers.mean() < .65:
        return None
    scale = np.linalg.norm(transform[0,:2])
    if not (.8 <= scale <= 1.25):
        return None
    estimate = cv2.transform(forward[None], transform)[0]
    fixed = tracked.copy()
    fixed[~good] = estimate[~good]
    return fixed, ratio, float(error[good].mean())


def box_from_points(points, expand: float = 0.12):
    """和 pipeline.box_from_landmarks 同口径：点云范围 + 余量。"""
    pts = np.asarray(points, dtype=np.float32)
    if pts.ndim != 2 or pts.shape[0] < 3:
        return None
    x0, y0 = float(pts[:, 0].min()), float(pts[:, 1].min())
    x1, y1 = float(pts[:, 0].max()), float(pts[:, 1].max())
    w, h = max(1.0, x1 - x0), max(1.0, y1 - y0)
    return (x0 - w * expand, y0 - h * expand, x1 + w * expand, y1 + h * expand)
