# -*- coding: utf-8 -*-
r"""train_card.py — 训练快报卡片版（diagram-design template-full editorial 外壳，竖屏手机）

设计约束（2026-10-17 定稿）：
  · 字号只 4 档：60 display / 52 number / 36 body / 26 meta
  · 绘图区中心 = 画布中心（与 2×2 卡片中线对齐）
  · 无 ITERATION 轴标题；y 轴保留 LOSS 提示
用法：python tools\train_card.py [--log ...] [--out ...] [--dark] [--no-shot]
"""
import argparse, re, subprocess, sys
import numpy as np
from pathlib import Path

ROOT = Path(r"F:\DFL-PyTorch")
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"

LIGHT = dict(paper="#f5f5f5", ink="#2d3142", muted="#4f5d75", soft="#7a8399",
             rule="rgba(45,49,66,0.14)", card="#ffffff", accent="#eb6c36", series1="#7c8f6f")
DARK = dict(paper="#2d3142", ink="#f5f5f5", muted="#bfc0c0", soft="#8e98ac",
            rule="rgba(245,245,245,0.16)", card="#393e53", accent="#f08a59", series1="#9caf8f")

FONT_S = "'Geist','Segoe UI',system-ui,sans-serif"
FONT_M = "'Geist Mono','Consolas',monospace"
FONT_T = "'Instrument Serif','Times New Roman',serif"

# ── 4 档字号（唯一定义处）
FS_DISPLAY, FS_NUMBER, FS_BODY, FS_META = 60, 52, 36, 26
LW_FOCAL, LW_OTHER, LW_AXIS, LW_GRID, DOT_R = 6.5, 4.6, 3.6, 2.0, 11
PAD, GAP = 56, 24


def sample(log, k=10):
    lines = [l for l in open(log, encoding="utf-8", errors="ignore")
             if re.match(r"^\[\d\d:\d\d:\d\d\]\[#\d+\]", l)]
    vals = []
    for l in lines:
        m = re.search(r"\[#(\d+)\]\[\s*(\d+)ms\]\[lr:([\d.e-]+)\]\[([\d.]+)\]\[([\d.]+)\]", l)
        if m:
            vals.append((int(m.group(1)), float(m.group(4)), float(m.group(5))))
    n = len(vals)
    pts = []
    for i in range(k):
        seg = vals[int(i * n / k):int((i + 1) * n / k)]
        if seg:
            pts.append((seg[len(seg) // 2][0],
                        round(sum(v[1] for v in seg) / len(seg), 3),
                        round(sum(v[2] for v in seg) / len(seg), 3)))
    return vals, pts


def make_report(vals, pts, model="身份B", stage="warp 开"):
    """一行中文快报：控制在 ~100 字（微信约 3 行），绝对降幅（千步口径）+ 趋势外推。"""
    from datetime import datetime
    n = len(vals)
    cur_s = round(sum(v[1] for v in vals[-250:]) / 250, 3)
    cur_d = round(sum(v[2] for v in vals[-250:]) / 250, 3)

    # 绝对降幅用「近 1000 步 vs 前 1000 步」，比 250 步稳态、数字更有意义
    k = min(1000, n // 2 - 1)
    prev_s = sum(v[1] for v in vals[-2 * k:-k]) / k
    drop = round(prev_s - cur_s, 3)

    # 斜率：近 3000 步按 250 段取 MA 后线性拟合
    tail = vals[-3000:]
    seg = max(1, len(tail) // 12)
    xs, ys = [], []
    for i in range(0, len(tail) - seg + 1, seg):
        chunk = tail[i:i + seg]
        xs.append(sum(v[0] for v in chunk) / len(chunk))
        ys.append(sum(v[1] for v in chunk) / len(chunk))
    slope = float(np.polyfit(xs, ys, 1)[0]) if len(xs) >= 3 else 0.0
    per_k = -slope * 1000

    ahead = 5000
    pred = round(cur_s + slope * ahead, 3)
    if slope >= -1e-6:
        trend, advice = "loss 已走平", "该砍 lr 或收工"
    elif per_k >= 0.010:
        trend, advice = f"再 5 千步约 {pred:.3f}", "仍在有效下降，继续跑"
    elif per_k >= 0.003:
        trend, advice = f"再 5 千步约 {pred:.3f}", "可叠 color 0.1"
    else:
        trend, advice = f"再 5 千步约 {pred:.3f}", "准备关 warp 收细节"

    return (f"【{model} 快报 {datetime.now():%H:%M}】iter {vals[-1][0]:,}（+{n:,} 步），{stage}。"
            f"loss {cur_s:.3f} / dst {cur_d:.3f}，比前千步低 {drop:.3f}。"
            f"{trend}（降速 {per_k:.3f}/千步），{advice}。")


def build(vals, pts, t, model="身份B", ymin=0.30, ymax=0.90, foot=None):
    K = len(pts)
    VW, VH = 968, 1230
    # 绘图区中心对齐画布中心：(130 + 838) / 2 = 484；左侧只留刻度位
    PX0, PX1, PY0, PY1 = 130, 838, 40, 1120
    YMIN, YMAX = float(ymin), float(ymax)
    xs = [PX0 + i * (PX1 - PX0) / (K - 1) for i in range(K)]
    ymap = lambda v: PY1 - (v - YMIN) / (YMAX - YMIN) * (PY1 - PY0)

    g = []
    for tv in [YMIN + i * (YMAX - YMIN) / 4 for i in range(5)]:
        y = ymap(tv)
        g.append(f'<line x1="{PX0}" y1="{y:.1f}" x2="{PX1}" y2="{y:.1f}" stroke="{t["rule"]}" stroke-width="{LW_GRID}"/>')
        g.append(f'<text x="{PX0-18}" y="{y-10:.1f}" text-anchor="end" fill="{t["soft"]}" font-family="{FONT_M}" '
                 f'font-size="{FS_BODY}" font-weight="500">{tv:.2f}</text>')
    g.append(f'<line x1="{PX0}" y1="{PY0-12}" x2="{PX0}" y2="{PY1}" stroke="{t["ink"]}" stroke-width="{LW_AXIS}"/>')
    g.append(f'<line x1="{PX0}" y1="{PY1}" x2="{PX1}" y2="{PY1}" stroke="{t["ink"]}" stroke-width="{LW_AXIS}"/>')

    def poly(idx, color, w):
        p = " ".join(f"{xs[i]:.1f},{ymap(pt[idx]):.1f}" for i, pt in enumerate(pts))
        return (f'<polyline points="{p}" fill="none" stroke="{color}" stroke-width="{w}" '
                f'stroke-linejoin="round" stroke-linecap="round"/>')

    g.append(poly(2, t["series1"], LW_OTHER))
    g.append(poly(1, t["accent"], LW_FOCAL))
    for i, pt in enumerate(pts):
        g.append(f'<circle cx="{xs[i]:.1f}" cy="{ymap(pt[1]):.1f}" r="{DOT_R}" fill="{t["accent"]}" '
                 f'stroke="{t["paper"]}" stroke-width="3"/>')

    for i, pt in enumerate(pts):
        if i % 3 and i != K - 1:
            continue
        anchor = "start" if i == 0 else ("end" if i == K - 1 else "middle")
        g.append(f'<text x="{xs[i]:.1f}" y="{PY1+54}" text-anchor="{anchor}" fill="{t["soft"]}" '
                 f'font-family="{FONT_M}" font-size="{FS_BODY}" font-weight="500">{pt[0]/1000:.0f}k</text>')

    last = pts[-1]
    g.append(f'<text x="{PX1+22}" y="{ymap(last[1])+12:.1f}" fill="{t["accent"]}" font-family="{FONT_S}" '
             f'font-size="{FS_BODY}" font-weight="700">src</text>')
    g.append(f'<text x="{PX1+22}" y="{ymap(last[2])+34:.1f}" fill="{t["series1"]}" font-family="{FONT_S}" '
             f'font-size="{FS_BODY}" font-weight="700">dst</text>')

    cur_src = round(sum(v[1] for v in vals[-250:]) / 250, 3)
    cur_dst = round(sum(v[2] for v in vals[-250:]) / 250, 3)
    prev_src = round(sum(v[1] for v in vals[-500:-250]) / 250, 3)
    delta = (cur_src / prev_src - 1) * 100
    cards = [("ITERATION", f"{pts[-1][0]:,}", ""),
             ("STEPS · RUN", f"{len(vals):,}", ""),
             ("LOSS SRC", f"{cur_src:.3f}", f"{delta:+.2f}% vs prev"),
             ("LOSS DST", f"{cur_dst:.3f}", f"low {min(v[1] for v in vals):.3f}")]
    card_html = "\n".join(
        f'    <div class="card"><div class="ck">{k}</div><div class="cv">{v}</div>'
        + (f'<div class="cn">{n}</div>' if n else '') + '</div>' for k, v, n in cards)

    return f'''<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<link href="https://fonts.googleapis.com/css2?family=Instrument+Serif:ital@0;1&family=Geist:wght@400;500;600;700&family=Geist+Mono:wght@400;500;600&display=swap" rel="stylesheet">
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{ background: {t["paper"]}; }}
  body {{ width: 1080px; height: 1924px; padding: {PAD}px; font-family: {FONT_S};
          color: {t["ink"]}; display: flex; flex-direction: column; }}
  .top {{ display: flex; align-items: baseline; justify-content: space-between; }}
  .eyebrow {{ font-family: {FONT_M}; font-size: {FS_BODY}px; font-weight: 600; letter-spacing: 0.16em;
              text-transform: uppercase; color: {t["muted"]}; }}
  .brand {{ font-family: {FONT_T}; font-size: {FS_DISPLAY}px; font-weight: 400; line-height: 1.0;
            letter-spacing: -0.015em; }}
  .diagram {{ margin-top: 22px; }}
  svg {{ display: block; width: 100%; height: auto; }}
  .cards {{ display: grid; grid-template-columns: 1fr 1fr; gap: {GAP}px; margin-top: 26px; }}
  .card {{ background: {t["card"]}; border: 1.5px solid {t["rule"]}; border-radius: 10px; padding: 24px 26px; }}
  .ck {{ font-family: {FONT_M}; font-size: {FS_BODY}px; font-weight: 600; letter-spacing: 0.12em;
         text-transform: uppercase; color: {t["soft"]}; }}
  .cv {{ font-size: {FS_NUMBER}px; font-weight: 700; letter-spacing: -0.02em; margin-top: 8px; color: {t["ink"]}; }}
  .cn {{ font-family: {FONT_M}; font-size: {FS_META}px; color: {t["muted"]}; margin-top: 6px; }}
  .foot {{ margin-top: auto; padding-top: 20px; font-family: {FONT_M}; font-size: {FS_META}px;
           color: {t["soft"]}; letter-spacing: 0.1em; text-transform: uppercase; }}
</style></head>
<body>
  <div class="top">
    <div class="eyebrow">training loss &middot; src-dst</div>
    <div class="brand">{model}</div>
  </div>
  <div class="diagram">
    <svg viewBox="0 0 {VW} {VH}" role="img" aria-labelledby="ttl dsc" xmlns="http://www.w3.org/2000/svg">
      <title id="ttl">{model} training loss over iteration</title>
      <desc id="dsc">Two-series line chart, 10 sampled points, y range {YMIN:.2f} to {YMAX:.2f}.</desc>
      {"".join(g)}
    </svg>
  </div>
  <div class="cards">
{card_html}
  </div>
  <div class="foot">{foot or '2026-10-17 &middot; random_warp on &middot; lr 5e-05'}</div>
</body></html>'''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", default=str(ROOT / "logs" / "train_身份B_srcdst.log"))
    ap.add_argument("--out", default=str(ROOT / "logs" / "report" / "loss_card.png"))
    ap.add_argument("--dark", action="store_true")
    ap.add_argument("--no-shot", action="store_true")
    ap.add_argument("--stage", default="warp 开")
    ap.add_argument("--model", default="身份B")
    ap.add_argument("--ymin", type=float, default=0.30)
    ap.add_argument("--ymax", type=float, default=0.90)
    ap.add_argument("--foot", default=None)
    a = ap.parse_args()
    t = DARK if a.dark else LIGHT
    vals, pts = sample(a.log)
    if len(vals) < 100:
        print("步数太少"); sys.exit(2)
    out = Path(a.out)
    html = out.with_suffix(".html")
    html.write_text(build(vals, pts, t, model=a.model, ymin=a.ymin, ymax=a.ymax, foot=a.foot), encoding="utf-8")
    print(f"[html] {html}")
    if not a.no_shot:
        if out.exists():
            out.unlink()
        url = "file:///" + str(html).replace("\\", "/")
        subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                        "--force-device-scale-factor=2", "--window-size=1080,1924",
                        "--virtual-time-budget=10000", f"--screenshot={out}", url],
                       capture_output=True)
        print(f"[png] {out}  {out.stat().st_size // 1024} KB" if out.exists() else "[png] 失败")
    rep = make_report(vals, pts, model=a.model, stage=a.stage)
    (out.parent / "report.txt").write_text(rep + "\n", encoding="utf-8")
    print(f"[text] {rep}")
    print(f"[len] {len(rep)} 字")


if __name__ == "__main__":
    main()
