# -*- coding: utf-8 -*-
"""合成搬 GPU（基元层移植自上游 4.1 backend_merge/compose_gpu.py，语义按**本项目**复刻）。

只复刻本仓库自己的合成语义，不套上游的：
  · match_tone_np（ct=mt）是本项目版本 —— **全图软加权**统计（Σ(x·m)/Σm），
    不是上游 compose.py 那个 bbox 限制版（merge_semantics.py:67 的裁决：
    CT/hist-match/seamless 是 shenbian 有意变体，尊重不收敛）。
  · 遮罩来自磁盘预存图 + merge_semantics.resolve_mask（CPU 组合，小图便宜），
    erode==0 时 blur 用 GPU 复刻（erode≠0 的椭圆形态学回退 CPU）。
  · hist-match（本项目版带 mask/masked 参数）第一版**整帧回退 CPU**。
  · seamless 保留 CPU（cv2.seamlessClone；上游实测 GPU seamless 与 detect 抢卡会倒退）。

范围（GPU 快路径）：overlay 模式 + ct ∈ {none, mt} + erode==0。
其它 ct（rct/lct/mkl/idt/sot/mix/lut）**逐脸拉回 CPU 算再推上去**（上游同策略），
hist-match / seamless 模式整帧走原 CPU 路径 —— 收益减少但不损正确性。

保真基元（全部对着 cv2 量出来，不是猜的，注释沿用上游实测数据）：
  warp   cv2.warpAffine(WARP_INVERSE_MAP|INTER_CUBIC) —— grid_sample(bicubic) 或
         逐 tap 直算（DFL_MERGE_GPU_WARP=gather），坐标 float64、权重 float32
  resize cv2.resize(INTER_CUBIC)（taps 按 (n_in,n_out) 缓存）
  blur   cv2.GaussianBlur —— 核直接问 cv2 要（sigma=0 时 OpenCV 用硬编码小核表，
         自己按公式推在 k=5 上会差 2.7e-1）
"""
from __future__ import annotations

import os
import threading

import numpy as np

# ============================================================
# 开关与设备上下文（懒加载 + 复用）
# ============================================================
_ENV = "MERGE_GPU"
_WARP = {"impl": ""}
_TAPS = {}
_GAUSS = {}
_AXES = {}

_CTX = {"obj": None, "err": "", "lock": threading.RLock()}


def env_on() -> bool:
    """MERGE_GPU 开关（默认关；1/on/true/yes 才开）。"""
    v = str(os.environ.get(_ENV) or "").strip().lower()
    return v not in ("", "0", "off", "false", "no", "none")


def warp_impl() -> str:
    """DFL_MERGE_GPU_WARP=grid|gather，默认 gather。

    gather（16 次 index_select + reflect pad）逐位复刻 cv2.warpAffine 的默认
    REFLECT_101 边界 + float64 坐标 —— 对拍 max=0。grid（grid_sample）更快但
    只能 zeros 边界，与本项目 CPU（未传 borderMode → REFLECT_101）在边界带
    max 差 1.9e-2、39% 像素 >1LSB，故仅显式指定时可用。
    """
    v = _WARP.get("impl")
    if v:
        return v
    raw = str(os.environ.get("DFL_MERGE_GPU_WARP") or "").strip().lower()
    v = raw if raw in ("grid", "gather") else "gather"
    _WARP["impl"] = v
    return v


def ctx(device=None):
    """拿（或建）本进程的 GPU 上下文；起不来就抛，调用方负责回退 CPU。"""
    with _CTX["lock"]:
        obj = _CTX["obj"]
        if obj is None:
            import torch
            import torch.nn.functional as F
            obj = _CtxTorch(torch, F, device)
            _CTX["obj"] = obj
        return obj


class _CtxTorch:
    def __init__(self, torch, F, device=None):
        self.torch = torch
        self.F = F
        if device is None:
            device = "cuda" if torch.cuda.is_available() else "cpu"
        self.dev = torch.device(device)
        self.cuda = self.dev.type == "cuda"
        self.stats = {"frames": 0, "faces": 0, "fallback_ct": 0, "fallback_mask": 0}

    def axis(self, ow, oh):
        """1-D 目标坐标（float64，按 (w,h) 缓存）。"""
        key = (int(ow), int(oh))
        v = _AXES.get(key)
        if v is None:
            v = (self.torch.arange(int(ow), dtype=self.torch.float64, device=self.dev),
                 self.torch.arange(int(oh), dtype=self.torch.float64, device=self.dev))
            _AXES[key] = v
        return v


def available() -> bool:
    try:
        return bool(ctx().cuda)
    except Exception as e:                                     # noqa: BLE001
        _CTX["err"] = "%s: %s" % (type(e).__name__, str(e)[:160])
        return False


def ready() -> bool:
    """能不能**真的跑起来**：8x8 微型 warp + synchronize。

    「torch 装了、cuda.is_available() 也是 True」不代表这条路上每个 kernel 都能跑
    （驱动版本/显存/编译缓存都可能在这里第一次炸）。流水线开跑前试出来，
    比跑到第 300 帧才崩好。
    """
    try:
        c = ctx()
        if not c.cuda:
            _CTX["err"] = "torch.cuda 不可用（%s）" % c.dev
            return False
        src = c.torch.zeros((3, 8, 8), dtype=c.torch.float32, device=c.dev)
        out = warp_cubic(c, src, np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]), 8, 8)
        c.torch.cuda.synchronize()
        if tuple(out.shape) != (3, 8, 8):
            _CTX["err"] = "试算形状不对：%r" % (tuple(out.shape),)
            return False
        return True
    except Exception as e:                                     # noqa: BLE001
        _CTX["err"] = "%s: %s" % (type(e).__name__, str(e)[:200])
        return False


def last_error() -> str:
    return _CTX["err"]


def merge_pool_cap(default_cap: int) -> int:
    """MERGE_GPU 开启时合并池的 worker 上限。

    每个 spawn 子进程一份 CUDA context（~300-500MB）+ 合成张量；合成阶段 GPU
    上没有推理占用（swap/mask 池已结束），上限 2 在 8GB 卡上安全。
    """
    return 2 if env_on() else default_cap


# ============================================================
# 基元 ①：warpAffine(INTER_CUBIC) 的 torch 版
# ============================================================
def _cubic_w(f):
    """OpenCV interpolateCubic（A=-0.75）：邻居 ix-1..ix+2 的权重。"""
    A = -0.75
    g = 1.0 - f
    c0 = ((A * (f + 1) - 5 * A) * (f + 1) + 8 * A) * (f + 1) - 4 * A
    c1 = ((A + 2) * f - (A + 3)) * f * f + 1
    c2 = ((A + 2) * g - (A + 3)) * g * g + 1
    c3 = 1.0 - c0 - c1 - c2
    return c0, c1, c2, c3


def _sample_coords(c, m, out_w, out_h):
    """dst 像素中心 -> src 坐标（float64）。m 是**采样矩阵**（dst->src）2x3。

    cv2 内部就是 double，最后一步才降到 float32 交给 grid_sample。
    """
    xs, ys = c.axis(out_w, out_h)
    m = np.asarray(m, np.float64)
    m0, m1, m2, m3, m4, m5 = (float(v) for v in m.reshape(-1)[:6])
    sx = xs[None, :] * m0 + ys[:, None] * m1 + m2
    sy = xs[None, :] * m3 + ys[:, None] * m4 + m5
    return sx, sy


def warp_cubic(c, src, m, out_w, out_h):
    """src:(C,H,W) float32 张量 · m: dst->src 2x3（cv2 WARP_INVERSE_MAP 语义）。

    grid_sample(bicubic) 用的就是 A=-0.75 三次卷积；align_corners=True 时像素中心
    落在整数坐标上；padding_mode='zeros' 界外按 0 计入且**不重新归一化** ——
    与 cv2 的 remapBicubic(BORDER_CONSTANT, 0) 同一套定义。
    """
    F = c.F
    _, h, w = src.shape
    sx, sy = _sample_coords(c, m, out_w, out_h)
    gx = (sx * (2.0 / max(1, w - 1)) - 1.0).to(c.torch.float32)
    gy = (sy * (2.0 / max(1, h - 1)) - 1.0).to(c.torch.float32)
    grid = c.torch.stack([gx, gy], dim=-1)[None]
    out = F.grid_sample(src[None], grid, mode="bicubic",
                        padding_mode="zeros", align_corners=True)
    return out[0]


def warp_cubic_gather(c, src, m, out_w, out_h):
    """同一个 warp 的「逐 tap 直算」版：坐标与权重全程 float64，乘加 float32。

    边界用 reflect pad —— torch 的 mode="reflect" 就是 cv2 的 BORDER_REFLECT_101
    （fedcba|abcdefgh|hgfedcb，不含边界镜像），**与本项目 CPU 路径的
    cv2.warpAffine 默认 borderMode 一致**（worker 里没显式传 borderMode）。

    cv2 remap 的出界语义（对拍 16×16 平移 1px 实测确认）是**按像素中心判**：
      · 中心出界（sx<0 或 sx>=W 或同 y）→ 整像素 = 0（borderValue）；
      · 中心在界内、核 tap 跨界 → 出界的 tap 按 REFLECT_101 反射取值。

    还有第三层：cv2.warpAffine(INTER_CUBIC) 的坐标按 **INTER_BITS=5 定点量化**
    （对拍确认：整数平移/整数倍缩放逐位一致；带旋转分量的矩阵连续坐标 42% 像素
    差 max≈0.97 —— 采样点错位 1/32 px 的量级）。复刻：
      q = round(sx*32)（cv2 saturate_cast<int> 是 round-half-to-even，torch.round 同）
      sx_int = q >> 5；frac5 = q & 31；权重 = interpolateCubic(frac5/32)
    实测缩放+旋转 64→96×80 场景对 cv2 逐位一致。
    """
    t = c.torch
    _, h, w = src.shape
    sx, sy = _sample_coords(c, m, out_w, out_h)
    # 5bit 定点量化（界内像素 q>=0，移位与 floor 除法一致）
    qx = (sx * 32.0).round().to(t.int64)
    qy = (sy * 32.0).round().to(t.int64)
    wx = _cubic_w((qx & 31).to(t.float32) / 32.0)
    身份D = _cubic_w((qy & 31).to(t.float32) / 32.0)
    ix = qx >> 5
    iy = qy >> 5
    # 源四周补 2 圈反射（三次核半径）：所有 tap 索引 pad 后必然有效，
    # 反射值与 cv2 的 REFLECT_101 逐位一致，不需要逐 tap 建掩码。
    srcp = t.nn.functional.pad(src[None], (2, 2, 2, 2), mode="reflect")[0]
    wpad = w + 4
    flat = srcp.reshape(src.shape[0], (h + 4) * wpad)
    rows = [(iy + (i - 1)).clamp_(-2, h + 1).add_(2).mul_(wpad) for i in range(4)]
    cols = [(ix + (j - 1)).clamp_(-2, w + 1).add_(2) for j in range(4)]
    out = None
    for i in range(4):
        for j in range(4):
            idx = (rows[i] + cols[j]).reshape(-1)
            v = flat.index_select(1, idx).reshape(src.shape[0], out_h, out_w)
            term = v * (身份D[i] * wx[j])
            out = term if out is None else out + term
    # 中心出界 → 整像素 0（cv2 remap 的 borderValue 行为）
    in_img = (sx >= 0) & (sx < w) & (sy >= 0) & (sy < h)
    return out * in_img.to(out.dtype)


def warp(c, src, m, out_w, out_h):
    if warp_impl() == "grid":
        # grid 版只能复刻 BORDER_CONSTANT——本项目 CPU 是 REFLECT_101，逐位对不上，
        # 只在显式指定时用（且调用方要接受边界带差异）。
        return warp_cubic(c, src, m, out_w, out_h)
    return warp_cubic_gather(c, src, m, out_w, out_h)


# ============================================================
# 基元 ②：resize(INTER_CUBIC)
# ============================================================
def _resize_taps(n_in, n_out, c):
    """cv2.resize 取样点：fx=(dx+0.5)*scale-0.5，边界**钳位**（replicate）。

    只跟尺寸有关 → 按 (n_in, n_out) 缓存（生产里就是 256->S 一个组合；
    不缓存每次 1.8ms，是 mask 段大头）。
    """
    t = c.torch
    key = (int(n_in), int(n_out), str(c.dev))
    got = _TAPS.get(key)
    if got is not None:
        return got
    scale = float(n_in) / float(n_out)
    d = t.arange(n_out, dtype=t.float64, device=c.dev)
    f = (d + 0.5) * scale - 0.5
    i0 = t.floor(f)
    fr = f - i0
    i0 = i0.to(t.int64)
    idx = []
    for k in (-1, 0, 1, 2):
        idx.append((i0 + k).clamp_(0, n_in - 1))
    w0, w1, w2, w3 = _cubic_w(fr)
    got = (idx, (w0.to(t.float32), w1.to(t.float32), w2.to(t.float32), w3.to(t.float32)))
    _TAPS[key] = got
    return got


def resize_cubic(c, src, out_w, out_h):
    """src:(C,H,W) -> (C,oh,ow)，复刻 cv2.resize(INTER_CUBIC) 的 float32 路径。"""
    t = c.torch
    _, h, w = src.shape
    if (h, w) == (int(out_h), int(out_w)):
        return src
    ix, wx = _resize_taps(w, int(out_w), c)
    iy, 身份D = _resize_taps(h, int(out_h), c)
    tmp = None
    for k in range(4):
        part = src.index_select(2, ix[k]) * wx[k].view(1, 1, -1)
        tmp = part if tmp is None else tmp + part
    out = None
    for k in range(4):
        part = tmp.index_select(1, iy[k]) * 身份D[k].view(1, -1, 1)
        out = part if out is None else out + part
    return out


# ============================================================
# 基元 ③：GaussianBlur（借 cv2 的核）
# ============================================================
def gauss_kernel(ksize, sigma=0.0):
    """直接问 cv2 要核 —— sigma=0 时 OpenCV 用**硬编码小核表**（k<=9 全查表，
    k>=11 才走 exp 公式）。自己按公式推在 k=5 上会差 2.7e-1，所以不自己算。"""
    key = (int(ksize), float(sigma))
    k = _GAUSS.get(key)
    if k is not None:
        return k
    import cv2
    kk = np.asarray(cv2.getGaussianKernel(int(ksize), float(sigma), cv2.CV_32F),
                    np.float64).ravel()
    _GAUSS[key] = kk
    return kk


def gauss_blur(c, x, ksize, sigma=0.0):
    """x:(C,H,W) 可分离高斯，复刻 cv2.GaussianBlur（默认 BORDER_REFLECT_101，
    torch 的 padding mode 就叫 reflect，定义一致）。"""
    t = c.torch
    n = int(ksize)
    if n <= 1:
        return x
    k = c.torch.as_tensor(np.ascontiguousarray(gauss_kernel(n, sigma), np.float32),
                          device=c.dev)
    r = n // 2
    _, h, w = x.shape
    pad = t.nn.functional.pad(x, (r, r, 0, 0), mode="reflect")
    acc = None
    for i in range(n):
        part = pad[:, :, i:i + w] * k[i]
        acc = part if acc is None else acc + part
    pad2 = t.nn.functional.pad(acc, (0, 0, r, r), mode="reflect")
    acc = None
    for i in range(n):
        part = pad2[:, i:i + h, :] * k[i]
        acc = part if acc is None else acc + part
    return acc


# ============================================================
# 基元 ④：match_tone_np（ct=mt）的 GPU 版 —— 按**本项目**语义复刻
# ============================================================
def mt_np_gpu(c, src_t, trg_t, mask_t):
    """复刻 core/imagelib/color_transfer.py::match_tone_np（软加权，原生通道空间）。

    CPU 口径（_stats）：
        mean = Σ(x·m)/Σm          （m 逐像素广播到通道）
        var  = Σ((x-mean)^2·m)/Σm
        std  = sqrt(var + 1e-6)
        out  = (x - mean_src)*(std_trg/std_src) + mean_trg，再 clamp(0,1)

    输入全为 (C,S,S) float32 张量；mask (1,S,S)。与 CPU 的 float32 求和顺序不同
    （GPU 树归约 vs CPU 顺序累加），统计量差 ~1e-6 —— u8 量化边界上可能出现
    个别 1 LSB 差异，对拍时以统计口径验收。
    """
    t = c.torch
    ch = src_t.shape[0]
    flat = src_t.permute(1, 2, 0).reshape(-1, ch)
    tflat = trg_t.permute(1, 2, 0).reshape(-1, ch)
    w = mask_t.reshape(-1, 1).expand(-1, ch)
    ws = w.sum(dim=0) + 1e-8

    s_mean = (flat * w).sum(dim=0) / ws
    d = (flat - s_mean) ** 2 * w
    s_std = t.sqrt(d.sum(dim=0) / ws + 1e-6)

    t_mean = (tflat * w).sum(dim=0) / ws
    d2 = (tflat - t_mean) ** 2 * w
    t_std = t.sqrt(d2.sum(dim=0) / ws + 1e-6)

    scale = t_std / (s_std + 1e-6)
    out = (flat - s_mean) * scale + t_mean
    out = out.clamp_(0.0, 1.0).reshape(src_t.shape[1], src_t.shape[2], ch)
    return out.permute(2, 0, 1).contiguous()


# ============================================================
# 上传 / 下载工具
# ============================================================
def up(c, arr):
    """np(H,W,C)/(H,W) float32 -> (C,H,W) GPU 张量。"""
    a = np.ascontiguousarray(np.asarray(arr, np.float32))
    t = c.torch
    if a.ndim == 2:
        return t.as_tensor(a, device=c.dev)[None]
    return t.as_tensor(a.transpose(2, 0, 1), device=c.dev)


def down(c, x_t):
    """(C,H,W) GPU float32 -> np(H,W,C) float32。"""
    return x_t.detach().permute(1, 2, 0).contiguous().cpu().numpy()
