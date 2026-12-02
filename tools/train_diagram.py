# -*- coding: utf-8 -*-
r"""train_diagram.py — 训练 loss 图（diagram-design skill 的 line chart 规范，HTML+SVG → PNG）

手机阅读优先：字号/字重/线宽按"缩到 390pt 视口仍可读"标定（目标 ≈16pt 等效）。
用法：python tools\train_diagram.py [--log <日志>] [--out <png>] [--no-shot]
"""
import argparse, re, subprocess, sys
from pathlib import Path

ROOT = Path(r"F:\DFL-PyTorch")
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"

# ── style-guide 令牌（diagram-design 默认 editorial skin）
PAPER, INK, MUTED, SOFT = "#f5f5f5", "#2d3142", "#4f5d75", "#7a8399"
RULE = "rgba(45,49,66,0.16)"
ACCENT, SERIES1 = "#eb6c36", "#7c8f6f"
FONT_S = "'Geist','Segoe UI',system-ui,sans-serif"
FONT_M = "'Geist Mono','Consolas',monospace"
FONT_T = "'Instrument Serif','Times New Roman',serif"

# ── 手机可读尺度（1080 画布 ≈ 2.77× 缩放 → 42px ≈ 15pt）
FS_TITLE, FS_EYEBROW = 84, 26
FS_TICK, FS_XLAB, FS_AXIS, FS_END = 42, 40, 34, 44
FS_TD_K, FS_TD_V = 36, 42
LW_FOCAL, LW_OTHER, LW_AXIS, LW_GRID, DOT_R = 7.0, 5.0, 4.0, 2.2, 12
PAD = 72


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


def build_html(vals, pts):
    K = len(pts)
    VW, VH = 936, 1234
    PX0, PX1 = 200, 880
    PY0, PY1 = 80, 1130
    YMIN, YMAX = 0.30, 0.90
    xs = [PX0 + i * (PX1 - PX0) / (K - 1) for i in range(K)]
    ymap = lambda v: PY1 - (v - YMIN) / (YMAX - YMIN) * (PY1 - PY0)

    g = []
    for tv in (0.3, 0.45, 0.6, 0.75, 0.9):
        y = ymap(tv)
        g.append(f'<line x1="{PX0}" y1="{y:.1f}" x2="{PX1}" y2="{y:.1f}" stroke="{RULE}" stroke-width="{LW_GRID}"/>')
        g.append(f'<text x="{PX0-24}" y="{y+14:.1f}" text-anchor="end" fill="{SOFT}" font-family="{FONT_M}" '
                 f'font-size="{FS_TICK}" font-weight="500">{tv:.2f}</text>')
    g.append(f'<line x1="{PX0}" y1="{PY0-14}" x2="{PX0}" y2="{PY1}" stroke="{INK}" stroke-width="{LW_AXIS}"/>')
    g.append(f'<line x1="{PX0}" y1="{PY1}" x2="{PX1}" y2="{PY1}" stroke="{INK}" stroke-width="{LW_AXIS}"/>')

    def poly(idx, color, w):
        p = " ".join(f"{xs[i]:.1f},{ymap(pt[idx]):.1f}" for i, pt in enumerate(pts))
        return (f'<polyline points="{p}" fill="none" stroke="{color}" stroke-width="{w}" '
                f'stroke-linejoin="round" stroke-linecap="round"/>')

    g.append(poly(2, SERIES1, LW_OTHER))
    g.append(poly(1, ACCENT, LW_FOCAL))
    for i, pt in enumerate(pts):
        g.append(f'<circle cx="{xs[i]:.1f}" cy="{ymap(pt[1]):.1f}" r="{DOT_R}" fill="{ACCENT}" '
                 f'stroke="{PAPER}" stroke-width="3"/>')

    for i, pt in enumerate(pts):
        if i % 3 and i != K - 1:
            continue
        g.append(f'<text x="{xs[i]:.1f}" y="{PY1+52}" text-anchor="middle" fill="{SOFT}" '
                 f'font-family="{FONT_M}" font-size="{FS_XLAB}" font-weight="500">{pt[0]/1000:.0f}k</text>')
    g.append(f'<text x="{(PX0+PX1)/2}" y="{PY1+112}" text-anchor="middle" fill="{MUTED}" font-family="{FONT_M}" '
             f'font-size="{FS_AXIS}" font-weight="600" letter-spacing="0.16em">ITERATION</text>')
    cy = (PY0 + PY1) / 2
    g.append(f'<text x="{PX0-132}" y="{cy}" text-anchor="middle" fill="{MUTED}" font-family="{FONT_M}" '
             f'font-size="{FS_AXIS}" font-weight="600" letter-spacing="0.14em" '
             f'transform="rotate(-90 {PX0-132} {cy})">LOSS</text>')

    last = pts[-1]
    g.append(f'<text x="{xs[-1]-18}" y="{ymap(last[1])-30:.1f}" text-anchor="end" fill="{ACCENT}" font-family="{FONT_S}" '
             f'font-size="{FS_END}" font-weight="700">src</text>')
    g.append(f'<text x="{xs[-1]-18}" y="{ymap(last[2])+52:.1f}" text-anchor="end" fill="{SERIES1}" font-family="{FONT_S}" '
             f'font-size="{FS_END}" font-weight="700">dst</text>')

    cur_src = round(sum(v[1] for v in vals[-250:]) / 250, 3)
    cur_dst = round(sum(v[2] for v in vals[-250:]) / 250, 3)
    prev_src = round(sum(v[1] for v in vals[-500:-250]) / 250, 3)
    delta = (cur_src / prev_src - 1) * 100
    rows = [("iteration", f"{pts[-1][0]:,}"),
            ("loss · src / dst", f"{cur_src:.3f} / {cur_dst:.3f}"),
            ("vs prev 250", f"{delta:+.2f}%"),
            ("lowest src", f"{min(v[1] for v in vals):.3f}")]
    tbl = "\n".join(f'      <tr><td class="k">{k}</td><td class="v">{v}</td></tr>' for k, v in rows)
    inner = "\n    ".join(g)

    return f'''<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<link href="https://fonts.googleapis.com/css2?family=Instrument+Serif:ital@0;1&family=Geist:wght@400;500;600;700&family=Geist+Mono:wght@400;500;600&display=swap" rel="stylesheet">
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{ background: {PAPER}; }}
  body {{ width: 1080px; height: 1924px; padding: {PAD}px; font-family: {FONT_S}; color: {INK}; }}
  header {{ margin-bottom: 26px; }}
  h1 {{ font-family: {FONT_T}; font-size: {FS_TITLE}px; font-weight: 400; line-height: 1.02; letter-spacing: -0.01em; }}
  .eyebrow {{ margin-top: 14px; font-family: {FONT_M}; font-size: {FS_EYEBROW}px; font-weight: 500;
              letter-spacing: 0.16em; text-transform: uppercase; color: {MUTED}; }}
  .hair {{ height: 2px; background: {RULE}; margin: 24px 0 26px; }}
  svg {{ display: block; width: 100%; height: auto; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 26px; }}
  td {{ padding: 24px 0; border-bottom: 2px solid {RULE}; vertical-align: baseline; }}
  tr:last-child td {{ border-bottom: none; }}
  td.k {{ font-size: {FS_TD_K}px; font-weight: 500; color: {MUTED}; }}
  td.v {{ font-family: {FONT_M}; font-size: {FS_TD_V}px; font-weight: 600; color: {INK}; text-align: right; }}
</style></head>
<body>
  <header>
    <h1>身份B</h1>
    <div class="eyebrow">training loss &middot; src-dst</div>
  </header>
  <div class="hair"></div>
  <svg viewBox="0 0 {VW} {VH}" role="img" aria-labelledby="ttl dsc" xmlns="http://www.w3.org/2000/svg">
    <title id="ttl">身份B training loss over iteration</title>
    <desc id="dsc">Two-series line chart, 10 sampled points, y range 0.30 to 0.90.</desc>
    {inner}
  </svg>
  <table>
{tbl}
  </table>
</body></html>'''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", default=str(ROOT / "logs" / "train_身份B_srcdst.log"))
    ap.add_argument("--out", default=str(ROOT / "logs" / "report" / "loss_diagram.png"))
    ap.add_argument("--no-shot", action="store_true")
    a = ap.parse_args()

    vals, pts = sample(a.log)
    if len(vals) < 100:
        print("日志步数太少"); sys.exit(2)
    out_png = Path(a.out)
    html_path = out_png.with_suffix(".html")
    html_path.write_text(build_html(vals, pts), encoding="utf-8")
    print(f"[html] {html_path}")
    if not a.no_shot:
        if out_png.exists():
            out_png.unlink()
        url = "file:///" + str(html_path).replace("\\", "/")
        subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                        "--force-device-scale-factor=2", "--window-size=1080,1924",
                        "--virtual-time-budget=10000", f"--screenshot={out_png}", url],
                       capture_output=True)
        print(f"[png] {out_png}  {out_png.stat().st_size // 1024} KB" if out_png.exists() else "[png] 失败")
    print(f"[data] {pts}")


if __name__ == "__main__":
    main()
