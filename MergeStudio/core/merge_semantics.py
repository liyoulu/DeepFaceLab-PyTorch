"""合成参数语义的唯一出处（预览 merger 与导出 merge worker 共用）。

2026-11-07 收敛：此前 mask_mode 组合、erode/blur、色彩迁移分发在两边各写一份，
已漂移（mode 1 两边不同义、CT 遮罩一边二值一边软、CT 键一边 int 一边混收）。
本模块按 DFL 原版 MergeMasked.py 的语义统一定义；调用方各自准备"脸空间"的
遮罩来源（文件读出或现算），组合规则只在这里存在一份。
"""
import cv2
import numpy as np


def resolve_mask(mask_mode, like, prd=None, dst=None, hull=None, xseg_prd=None, xseg_dst=None):
    """mask_mode 0-9 的组合语义（DFL 原版口径）。

    - 0 full：全 1；1 dst：**地标 hull**（DFL 原义；不是模型 learned dst——那是 3）
    - 2/3：learned prd / learned dst；4：prd×dst；5：prd+dst（clip）
    - 6/7/8/9：XSeg prd/dst 及其与 learned 的组合（9=全部相乘）
    - 缺来源时按 DFL 原版退化为全 1；未知 mode 一律全 1。
    各来源应为同尺寸 float32（0-1）；不齐时由调用方 resize。
    """
    ones = np.ones_like(like)
    def g(x):
        # 注意：数组不能用 `or`（truth 值歧义会直接 ValueError）——
        # 2026-11-22 A/B 对拍时踩到：mask_mode=6 且 xseg 图存在必炸。
        # 显式 None 判断代替 `g(x) or ones`。
        if x is None:
            return None
        return np.asarray(x, np.float32)
    if mask_mode == 1:
        _v = g(hull)
        return _v if _v is not None else ones
    if mask_mode == 2:
        _v = g(prd)
        return _v if _v is not None else ones
    if mask_mode == 3:
        _v = g(dst)
        return _v if _v is not None else ones
    if mask_mode == 4:
        return (g(prd) * g(dst)) if (prd is not None and dst is not None) else ones
    if mask_mode == 5:
        mask = np.zeros_like(like)
        if prd is not None: mask += g(prd)
        if dst is not None: mask += g(dst)
        return np.clip(mask, 0, 1)
    if mask_mode == 6:
        _v = g(xseg_prd)
        return _v if _v is not None else ones
    if mask_mode == 7:
        _v = g(xseg_dst)
        return _v if _v is not None else ones
    if mask_mode == 8:
        return (g(xseg_prd) * g(xseg_dst)) if (xseg_prd is not None and xseg_dst is not None) else ones
    if mask_mode == 9:
        mask = ones.copy()
        for source in (prd, dst, xseg_prd, xseg_dst):
            if source is not None: mask *= g(source)
        return mask
    return ones


def apply_erode_blur(mask, erode, blur):
    """erode>0 腐蚀 / <0 膨胀；blur>0 高斯。与预览 merger.py 对齐
    （上游 41d43f1+ad4d1ed，用户拍板采纳 2026-11-28）：
      ① pad 前先把 < 1/255 的软边尾巴清 0（预览 merger.py:255 同款）；
      ② pad 按真实核半径算 max(16, 半径+4)——数学上 pad>核半径与预览的整画布
         np.pad(...,input_size) 等价，临时数组小两个数量级；旧写法 pad=32 在
         腐蚀/膨胀接近 ±100 或 blur>64 时不够，pad 区会顶出硬边、四角方框感；
      ③ blur 前把外圈 pad 带清 0（画布外没有脸，blur 不再把边缘往外晕）。
    注意：这会改变导出像素（羽化边缘一圈），预览不变——对齐后所见即所得。
    """
    if erode == 0 and blur == 0:
        return mask
    # np.array 强制拷贝：软边清 0 是原地操作，不能污染调用方的遮罩数组
    m = np.array(mask, dtype=np.float32)
    m[m < (1.0 / 255.0)] = 0.0
    _rad = max(int(erode) // 2, int(blur) // 2, 0)
    pad = max(16, _rad + 4)
    msk = np.pad(m, ((pad, pad), (pad, pad)))
    if erode > 0:
        msk = cv2.erode(msk, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (erode, erode)), iterations=1)
    elif erode < 0:
        msk = cv2.dilate(msk, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (-erode, -erode)), iterations=1)
    msk[:pad, :] = 0
    msk[-pad:, :] = 0
    msk[:, :pad] = 0
    msk[:, -pad:] = 0
    if blur > 0:
        b = blur + (1 - blur % 2)
        msk = cv2.GaussianBlur(msk, (b, b), 0)
    return msk[pad:-pad, pad:-pad]


# 2026-11-07 结论：色彩迁移 / hist-match / seamless 的导出侧实现是 shenbian 项目
# 有意为之的变体（软遮罩加权、字符串键、boundingRect 贴回），**尊重原实现，不收敛**。
# 因此本模块只承载两边已验证等价的语义：mask_mode 组合与 erode/blur。
# 若未来两边再出现语义分歧，以这里为裁决表。


def hist_match(prd_face_bgr, dst_face_bgr, threshold=255, mask=None, masked=False):
    """hist-match 统一入口（上游 fc32486 的崩溃修复部分）。

    export_pipeline 生效合成循环（1167）调用 merge_semantics.hist_match，但本
    函数此前不存在——用户一选 hist-match 模式直接 AttributeError，该脸合成失败。
    语义按上方 2026-11-07 裁决表：**导出侧是 shenbian 有意变体，不向预览收敛**——
      · 默认（masked=False）= 整脸统计（与第一份实现 color_hist_match 直调同款）；
      · 显式 masked=True + mask = 遮罩区统计、遮罩外填白场（预览 merger.py
        334-343 同款），供调用方自己选择。
    阈值默认保持导出侧原值 255，不改预览的 238。
    """
    from core.imagelib import color_hist_match
    prd = np.asarray(prd_face_bgr, dtype=np.float32)
    dst = np.asarray(dst_face_bgr, dtype=np.float32)
    if masked and mask is not None:
        hist_mask = np.asarray(mask, dtype=np.float32).reshape(prd.shape[:2] + (1,))
    else:
        hist_mask = np.ones(prd.shape[:2] + (1,), dtype=np.float32)
    white = (1.0 - hist_mask) * np.ones(prd.shape[:2] + (1,), dtype=np.float32)
    hm1 = prd * hist_mask + white
    hm2 = dst * hist_mask + white
    return color_hist_match(hm1, hm2, int(threshold)).astype(np.float32)
