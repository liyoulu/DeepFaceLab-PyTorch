# -*- coding: utf-8 -*-
r"""train_report.py — 训练快报三件套生成器（手机竖屏版）

产出（默认 F:\DFL-PyTorch\logs\report\）：
  report.txt          文本快报（可直接当 IM 文本投递）
  loss_trend.png      竖屏 1080x1924：上方 loss 曲线 + 下方 md 表格风格统计
  preview_src.jpg     src 组（列1 src 原图 + 列2 src 重建），2 列 × N 行
  preview_dst.jpg     dst 组（列3 dst 原图 + 列4 dst 重建 + 列5 合成），3 列 × N 行

预览直接从训练 WebUI 的 /preview 端点取**原始 5 列图**再按语义分组，
避免 trainctl 的等分重排把「dst 原图」和它的重建/合成拆到不同行。

用法：
  python tools\train_report.py [--model 身份B] [--log <日志>] [--no-preview] [--password caiji]
"""
import argparse
import base64
import glob
import io
import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

ROOT = Path(r"F:\DFL-PyTorch")
OUT_DIR = ROOT / "logs" / "report"
LINE_RE = re.compile(r"^\[(\d\d:\d\d:\d\d)\]\[#(\d+)\]\[\s*(\d+)ms\]\[lr:([\d.eE+-]+)\]\[([\d.]+)\]\[([\d.]+)\]")

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

BG = "#0f1115"
PANEL = "#171a21"
LINE = "#2a3140"
TXT = "#f2f5fa"
DIM = "#8b95a8"
ACC = "#6ba6e8"


def latest_log():
    logs = sorted(glob.glob(str(ROOT / "logs" / "train_*.log")), key=os.path.getmtime, reverse=True)
    return Path(logs[0]) if logs else None


def parse_log(log_path):
    rows = []
    with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            m = LINE_RE.match(line.strip())
            if m:
                rows.append((int(m.group(2)), int(m.group(3)), float(m.group(4)),
                             float(m.group(5)), float(m.group(6))))
    return rows


def moving(vals, w):
    s = 0.0
    out = []
    for i, v in enumerate(vals):
        s += v
        if i >= w:
            s -= vals[i - w]
        out.append(s / min(i + 1, w))
    return out


# ---------------- 图表（md 表格风格） ----------------

# ── 设计令牌（统一口径，改这里就能整体调）─────────────────────
CANVAS_W, CANVAS_H, DPI = 8.3, 14.8, 130
PX_W, PX_H = CANVAS_W * DPI, CANVAS_H * DPI          # ≈1079 x 1924
MARGIN_X = 84                                        # 左右页边距（px）
MARGIN_TOP = 84
FS = dict(display=38, title=19, axis=20, tick=16, label=17, value=21, caption=14)
LH = dict(row=64, block=40)                          # 行高 / 区块间距（px）
INK, DIMI, GRID = "#1c1c1e", "#8e8e93", "#e8e8ed"
C_SRC, C_DST = "#5fb53f", "#f0a72b"


def _fx(px):
    return px / PX_W


def _fy_from_top(px):
    return 1.0 - px / PX_H


def make_chart(iters, src, dst, png, model, window, kv_rows, stamp):
    """统一栅格版：左缘对齐 / 字号阶梯 / 统一行距 / 图表主、表格辅。"""
    from matplotlib.ticker import MaxNLocator, FuncFormatter

    fig = plt.figure(figsize=(CANVAS_W, CANVAS_H), dpi=DPI, facecolor="#ffffff")

    y = MARGIN_TOP
    fig.text(_fx(MARGIN_X), _fy_from_top(y), model, fontsize=FS["display"],
             color=INK, fontweight="bold", va="top", ha="left")
    y += FS["display"] * 1.35
    fig.text(_fx(MARGIN_X), _fy_from_top(y), f"training loss · {stamp}",
             fontsize=FS["title"], color=DIMI, va="top", ha="left")
    y += FS["title"] * 2.0
    fig.add_artist(Line2D([_fx(MARGIN_X), 1 - _fx(MARGIN_X)], [_fy_from_top(y)] * 2,
                          color=GRID, lw=1.4))
    y += LH["block"]

    chart_h = 1030
    ax = fig.add_axes([_fx(MARGIN_X + 46), _fy_from_top(y + chart_h), 1 - _fx(MARGIN_X * 2 + 46), chart_h / PX_H])
    ax.set_facecolor("#ffffff")

    ma_s, ma_d = moving(src, window), moving(dst, window)
    step = max(1, len(iters) // 7)
    ax.plot(iters, ma_s, lw=3.2, color=C_SRC, marker="o", markevery=step, ms=8,
            markeredgecolor="white", markeredgewidth=1.2, solid_capstyle="round", zorder=3)
    ax.plot(iters, ma_d, lw=3.2, color=C_DST, marker="o", markevery=step, ms=8,
            markeredgecolor="white", markeredgewidth=1.2, solid_capstyle="round", zorder=2)
    for name, ys, col in (("src", ma_s, C_SRC), ("dst", ma_d, C_DST)):
        ax.annotate(name, xy=(iters[-1], ys[-1]), xytext=(8, 4), textcoords="offset points",
                    fontsize=FS["label"], color=col, fontweight="bold", va="bottom", ha="left")

    ax.set_yscale("log")
    ax.yaxis.set_major_locator(MaxNLocator(5))
    ax.xaxis.set_major_locator(MaxNLocator(5))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.2f}".rstrip("0").rstrip(".")))
    ax.grid(axis="y", color=GRID, lw=1.2, zorder=0)
    ax.grid(axis="x", visible=False)
    ax.tick_params(axis="both", colors=INK, labelsize=FS["tick"], length=0, pad=12)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(INK)
        ax.spines[side].set_linewidth(1.8)
    ax.annotate("", xy=(1.018, 0), xycoords="axes fraction",
                xytext=(1.0, 0), textcoords="axes fraction",
                arrowprops=dict(arrowstyle="-|>", color=INK, lw=1.8, mutation_scale=16),
                annotation_clip=False)
    ax.annotate("", xy=(0, 1.018), xycoords="axes fraction",
                xytext=(0, 1.0), textcoords="axes fraction",
                arrowprops=dict(arrowstyle="-|>", color=INK, lw=1.8, mutation_scale=16),
                annotation_clip=False)
    ax.set_xlabel("iteration", fontsize=FS["axis"], color=INK, labelpad=14)
    ax.set_ylabel("loss (log)", fontsize=FS["axis"], color=INK, labelpad=14)

    y += chart_h + LH["block"]
    fig.add_artist(Line2D([_fx(MARGIN_X), 1 - _fx(MARGIN_X)], [_fy_from_top(y)] * 2,
                          color=GRID, lw=1.4))
    y += LH["block"]

    # 表格：注释层级（无格线，靠行距与字号分层；标签左/数值右共两列基线）
    for k, v in kv_rows:
        fig.text(_fx(MARGIN_X), _fy_from_top(y), k, fontsize=FS["label"],
                 color=DIMI, va="top", ha="left")
        fig.text(1 - _fx(MARGIN_X), _fy_from_top(y), v, fontsize=FS["value"],
                 color=INK, va="top", ha="right")
        y += LH["row"]

    fig.savefig(png, facecolor="#ffffff")
    plt.close(fig)


# ---------------- 预览（按语义分组） ----------------

def _api(base, path, password=None):
    """训练 WebUI 的两个预览端点不带鉴权；返回空 body 时按 {} 处理（trainctl 同款行为）。"""
    req = urllib.request.Request(base + path, method="GET")
    with urllib.request.urlopen(req, timeout=60) as r:
        body = r.read()
    if not body:
        return {}
    try:
        return json.loads(body.decode("utf-8", "replace"))
    except Exception:
        return {}


def fetch_raw_previews(base, password, wait=300):
    """取原始 5 列预览（不重排）。返回 (PIL 图列表, labels)"""
    from PIL import Image
    try:
        _api(base, "/request-preview", password)
    except Exception as e:
        print("[preview] 请求预览失败:", e)
        return [], {}
    deadline = time.time() + wait
    while time.time() < deadline:
        time.sleep(5)
        try:
            res = _api(base, "/preview", password)
        except Exception:
            continue
        if res.get("previews"):
            imgs = [Image.open(io.BytesIO(base64.b64decode(p["data"]))) for p in res["previews"]]
            return imgs, res.get("labels") or {}
    print("[preview] 等待超时，跳过")
    return [], {}


def build_sheet(img, n_cols, n_rows, col_range, out_path, target_w=1080):
    """按列区间切格并重排：保持组内横向顺序，每格正方形放大。"""
    from PIL import Image
    w, h = img.size
    cell_w = w // n_cols
    cell_h = h // max(1, n_rows)
    idxs = list(col_range)
    n = len(idxs)
    cw = target_w // n
    rows = []
    for r in range(n_rows):
        row_cells = []
        for c in idxs:
            if c >= n_cols:
                continue
            box = (c * cell_w, r * cell_h, (c + 1) * cell_w, (r + 1) * cell_h)
            row_cells.append(img.crop(box).resize((cw, cw), Image.LANCZOS))
        rows.append(row_cells)
    sheet = Image.new("RGB", (cw * n, cw * n_rows), (16, 16, 16))
    for r, cells in enumerate(rows):
        for i, cimg in enumerate(cells):
            sheet.paste(cimg, (i * cw, r * cw))
    sheet.save(out_path, quality=90)
    return sheet.size


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", default=None)
    ap.add_argument("--model", default="身份B")
    ap.add_argument("--window", type=int, default=250)
    ap.add_argument("--no-preview", action="store_true")
    ap.add_argument("--password", default="caiji")
    ap.add_argument("--webui", default="http://127.0.0.1:6789")
    a = ap.parse_args()

    log = Path(a.log) if a.log else latest_log()
    if not log or not log.exists():
        print("找不到训练日志"); sys.exit(2)
    rows = parse_log(log)
    if len(rows) < 50:
        print(f"日志只有 {len(rows)} 步，太少"); sys.exit(2)

    iters = [r[0] for r in rows]
    src = [r[3] for r in rows]
    dst = [r[4] for r in rows]
    ms = [r[1] for r in rows]

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    png = OUT_DIR / "loss_trend.png"
    txt = OUT_DIR / "report.txt"

    n = len(rows)
    w = min(a.window, n)
    src_now = sum(src[-w:]) / w
    dst_now = sum(dst[-w:]) / w
    prev = src[-2 * w:-w] if n >= 2 * w else src[:w]
    delta = 100 * (src_now / (sum(prev) / len(prev)) - 1)
    ms_med = sorted(ms[-200:])[len(ms[-200:]) // 2]
    lr = "?"
    with open(log, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            m = re.search(r"lr:([\d.eE+-]+)", line)
            if m:
                lr = m.group(1)

    stamp = f"{datetime.now():%H:%M}"
    kv = [
        ("iter", f"{iters[-1]:,}（本轮 {n:,} 步）"),
        ("loss", f"src {src_now:.3f} · dst {dst_now:.3f}"),
        ("较前 250 步", f"{delta:+.2f}%  ·  最低 {min(src[-w:]):.3f}"),
        ("速度 / lr", f"{ms_med} ms/step  ·  {lr}"),
    ]
    make_chart(iters, src, dst, png, a.model, a.window, kv, stamp)

    files = [png]
    if not a.no_preview:
        imgs, labels = fetch_raw_previews(a.webui, a.password)
        if imgs:
            n_cols = int(labels.get("n_cols") or 5)
            n_rows = int(labels.get("n_samples") or 4)
            spec = labels.get("col_spec") or ["src", "src_loss", "dst", "dst_loss", "pred"]
            src_cols = [i for i, s in enumerate(spec) if s in ("src", "src_loss")]
            dst_cols = [i for i, s in enumerate(spec) if s in ("dst", "dst_loss", "pred")]
            p1, p2 = OUT_DIR / "preview_src.jpg", OUT_DIR / "preview_dst.jpg"
            s1 = build_sheet(imgs[0], n_cols, n_rows, src_cols, p1)
            s2 = build_sheet(imgs[0], n_cols, n_rows, dst_cols, p2)
            files += [p1, p2]
            print(f"[preview] src 组 {len(src_cols)} 列 -> {p1.name} {s1[0]}x{s1[1]}")
            print(f"[preview] dst 组 {len(dst_cols)} 列 -> {p2.name} {s2[0]}x{s2[1]}")
            print(f"[preview] 列语义 {spec}")

    head = (f"【{a.model} 快报 {stamp}】iter {iters[-1]:,}（本轮 {n:,} 步）"
            f" · loss src {src_now:.3f} / dst {dst_now:.3f}（近 {w} 步，较前 {w} 步 {delta:+.2f}%）"
            f" · {ms_med} ms/step · lr {lr} · 最低 src {min(src[-w:]):.3f}")
    with open(txt, "w", encoding="utf-8") as f:
        f.write(head + "\n")
        for p in files:
            f.write(str(p) + "\n")
    print(head)
    for p in files:
        print(f"[out] {p}  ({p.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
