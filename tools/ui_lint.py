#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tools/ui_lint.py —— 深变三端 UI 设计 lint

法源：tszaks/design-thesis LLM.md v1.2（thesis 5.1「写一个 design lint，每次提交前跑」）

检查项
  1. 颜色字面量（hex / rgb / rgba / hsl）只允许出现在 assets/ui-kit.css
  2. 六个 UI 文件内零 emoji / 零字符图标
  3. font-size 小于 13px 必须同行标 /*dense*/
  4. 零 !important（prefers-reduced-motion 块内是唯一例外）
  5. linear-gradient / radial-gradient 必须在标了 /*skeleton*/ 或 /*scrim*/ 的行上
  6. 零禁用色相（blue/teal/cyan/purple/pink 一代的老色值）
  7. border-radius 必须命中圆角刻度 4/6/10/14/18/24/9999（或 0 / 50% / var()）
  8. 零 text-transform

豁免：同一行出现 /*dense*/ /*skeleton*/ /*scrim*/ /*lint-allow*/ 任一标记，
      该行跳过 1/3/5/6/7 项；2 与 4 项不可豁免。

用法
    python tools/ui_lint.py            # 退出码 0 = 通过
    python tools/ui_lint.py --list     # 只列出被检查的文件
"""
from __future__ import annotations

import re
import sys
from html import unescape as html_unescape
from pathlib import Path

# Windows 控制台默认可能是 GBK，中文与符号输出会抛 UnicodeEncodeError
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:                                       # pragma: no cover
        pass

ROOT = Path(__file__).resolve().parent.parent
KIT = ROOT / "assets" / "ui-kit.css"

# 允许出现颜色字面量的唯一文件
COLOR_OWNERS = {KIT}

TARGETS = [
    ROOT / 'MergeStudio' / 'ui' / 'js' / 'identity-review.js',
    ROOT / 'MergeStudio' / 'ui' / 'editor.html',
    ROOT / 'MergeStudio' / 'ui' / 'css' / 'editor.css',
    ROOT / 'MergeStudio' / 'ui' / 'js' / 'project-editor.js',
    ROOT / 'MergeStudio' / 'ui' / 'js' / 'workspace-project.js',
    ROOT / 'MergeStudio' / 'ui' / 'js' / 'media-loading.js',
    ROOT / 'MergeStudio' / 'ui' / 'js' / 'frame-skimmer.js',
    ROOT / 'MergeStudio' / 'ui' / 'css' / 'media-loading.css',
    ROOT / "MergeStudio" / "ui" / "index.html",
    ROOT / "MergeStudio" / "ui" / "css" / "style.css",
    ROOT / "MergeStudio" / "ui" / "css" / "people.css",
    ROOT / "MergeStudio" / "ui" / "js" / "params.js",
    ROOT / "MergeStudio" / "ui" / "js" / "app.js",
    ROOT / "MergeStudio" / "ui" / "js" / "timeline.js",
    ROOT / "MergeStudio" / "ui" / "js" / "export-flow.js",
    ROOT / "MergeStudio" / "ui" / "js" / "preview.js",
    ROOT / "MergeStudio" / "ui" / "js" / "heat.js",
    ROOT / "WebUI" / "page_trainer.py",
    ROOT / "WebUI" / "trainer.html",
    ROOT / "WebUI" / "page_settings.py",
    ROOT / "WebUI" / "page_flit_game.py",
    ROOT / "samplelib" / "page_sample_viz.py",
    ROOT / "tools" / "faceid_browser.py",
    ROOT / 'assets' / 'app-shell.js',
    ROOT / 'assets' / 'monitor.css',
    ROOT / 'assets' / 'preview-groups.js',
    ROOT / 'assets' / 'monitor-ui.js',
    ROOT / 'assets' / 'loss-chart.js',
    ROOT / 'assets' / 'loss-chart-data.js',
    ROOT / 'WebUI' / 'control_center.html',
    ROOT / 'MergeStudio' / 'ui' / 'js' / 'selectmenu.js',
    KIT,
]

MARKER = re.compile(r"/\*(dense|skeleton|scrim|lint-allow)\*/")
COLOR_LITERAL = re.compile(
    r"(?<![&\w])#[0-9a-fA-F]{3,8}(?![0-9a-zA-Z_-])"   # 不吃 #facedb-list 与 &#9707; 实体
    r"|rgba?\(\s*\d"
    r"|hsla?\("
)
FONT_SIZE = re.compile(r"font-size\s*:\s*([0-9.]+)px", re.I)
RADIUS = re.compile(r"border-radius\s*:\s*([^;}'\"\n]+)", re.I)
GRADIENT = re.compile(r"(linear|radial)-gradient\(", re.I)
IMPORTANT = re.compile(r"!\s*important", re.I)
TEXT_TRANSFORM = re.compile(r"text-transform\s*:", re.I)

# 退休色值 + 禁用色相（blue/teal/cyan/purple/pink 一代）
# 2026-10-18：收紧为「唯一一种蓝」。--accent: #0a84ff 是产品唯一的强调色，
# 其余蓝色变体与其他色相继续禁止，防止重新滑回「一屏四种蓝」。
BANNED_HEX = {
    "#007aff", "#3395ff", "#0070e0",  # 其他系统蓝变体（只留 #0a84ff 为 --accent）
    "#6f8f90", "#67878a", "#7a9e9f", "#557071", "#638485",  # 退休的青灰
    "#22d3ee", "#45a2ff", "#4a9eff", "#7fc4ff",  # cyan / faceid 的四种蓝
    "#7b7be6", "#bf5af2", "#c07ef7", "#f77eb8",  # purple / pink
    "#64d2ff", "#7ef7f0", "#5ac8fa",  # teal / cyan
    "#00ff96", "#0f766e", "#0d9488", "#14b8a6",  # 老 teal 系
}

ALLOWED_RADIUS = {"0", "4px", "50%", "6px", "10px", "14px", "18px", "24px", "9999px", "999px"}
RADIUS_VAR = re.compile(r"var\(--r-")

# emoji 与字符图标（thesis Part 7：Emojis, anywhere, ever）
# 注：制表符 ─ │ ┌ 只用于注释分隔线，不算图标，故不在禁用集内
EMOJI = re.compile(
    "["
    "\U0001F000-\U0001FAFF"   # 图形符号与表情
    "\u2600-\u26FF"           # 杂项符号（☰ ⚡ ★ …）
    "\u2B00-\u2BFF"           # ⬇ ⬆ …
    "\u2700-\u27BF"           # 装饰符号（✂ ✕ ✦ …）
    "\uFE0F"                  # 变体选择符
    "\u25BE\u25B4\u25B8\u25C2\u25CF\u25CB\u25C6"  # ▾ ▴ ▸ ◂ ● ○ ◆ 字符图标
    "\u22EF"                  # ⋯
    "]"
)
# 允许保留的排版标点（不是表情，也不是图标）
EMOJI_OK = {"·", "×", "→", "↑", "↓", "–", "—", "…"}


def _is_color_owner(path: Path) -> bool:
    return path.resolve() in {p.resolve() for p in COLOR_OWNERS}



def reduced_motion_lines(text: str) -> set[int]:
    """prefers-reduced-motion 块内的行号：只有这里允许 !important。"""
    inside, depth, out = False, 0, set()
    for lineno, line in enumerate(text.splitlines(), 1):
        if not inside and "prefers-reduced-motion" in line:
            inside, depth = True, 0
        if inside:
            out.add(lineno)
            depth += line.count("{") - line.count("}")
            if depth <= 0 and "}" in line and lineno > 1:
                inside = False
    return out

def scan(path: Path) -> list[str]:
    if not path.exists():
        return []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:                                  # pragma: no cover
        return [f"{path}: 读取失败 {exc}"]

    problems: list[str] = []
    rel = path.relative_to(ROOT)
    owner = _is_color_owner(path)

    rm_lines = reduced_motion_lines(text)
    for lineno, line in enumerate(text.splitlines(), 1):
        exempt = bool(MARKER.search(line))
        where = f"{rel}:{lineno}"

        # 2) emoji / 字符图标 —— 不可豁免（先把 HTML 数字实体解码，&#128274; 这类图标也要抓）
        for ch in html_unescape(line):
            if EMOJI.match(ch) and ch not in EMOJI_OK:
                problems.append(f"{where}: [emoji] 出现字符图标/表情 {ch!r}，删掉或换内联 SVG")
                break

        # 4) !important —— 不可豁免
        if IMPORTANT.search(line) and lineno not in rm_lines:
            problems.append(f"{where}: [important] 禁用 !important（thesis 5.1）")

        if exempt:
            continue

        # 1) 颜色字面量只许出现在 ui-kit.css
        if not owner:
            for m in COLOR_LITERAL.finditer(line):
                problems.append(
                    f"{where}: [color] 颜色字面量 {m.group(0)!r} 只能写在 assets/ui-kit.css，"
                    f"改用它对应的 var(--*)"
                )
                break

        # 3) 13px 地板
        m = FONT_SIZE.search(line)
        if m:
            try:
                px = float(m.group(1))
            except ValueError:
                px = 0.0
            if px < 13:
                problems.append(
                    f"{where}: [type] font-size:{m.group(1)}px 低于 13px 地板；"
                    f"密集区域改用 var(--fs-dense) 并同行标 /*dense*/"
                )

        # 5) 渐变只许是骨架或压图 scrim
        if GRADIENT.search(line):
            problems.append(
                f"{where}: [gradient] 渐变只允许骨架动画或压图遮罩，同行标 /*skeleton*/ 或 /*scrim*/"
            )

        # 6) 禁用色相
        for m in COLOR_LITERAL.finditer(line):
            token = m.group(0).lower()
            if token in BANNED_HEX:
                problems.append(f"{where}: [hue] 禁用色 {token}（thesis Part 7 blocklist）")
                break

        # 7) 圆角刻度
        for m in RADIUS.finditer(line):
            value = m.group(1).strip().lower()
            if RADIUS_VAR.search(value) or value in ALLOWED_RADIUS:
                continue
            parts = [p.strip() for p in value.split("/")]
            if all(p in ALLOWED_RADIUS or RADIUS_VAR.search(p) for p in parts):
                continue
            problems.append(
                f"{where}: [radius] border-radius:{m.group(1).strip()} 不在刻度 "
                f"6/10/14/18/24/9999 上（用 var(--r-1..5) / var(--r-pill)）"
            )

        # 8) text-transform
        if TEXT_TRANSFORM.search(line):
            problems.append(f"{where}: [transform] 禁 text-transform（CJK 用 letter-spacing 表达 kicker）")

    return problems


ICON_SOURCES = [
    ROOT / 'assets' / 'app-shell.js',
    ROOT / 'WebUI' / 'trainer.html',
    ROOT / 'MergeStudio' / 'ui' / 'index.html',
    ROOT / 'MergeStudio' / 'ui' / 'js' / 'app.js',
    ROOT / 'MergeStudio' / 'ui' / 'js' / 'params.js',
    ROOT / 'tools' / 'faceid_browser.py',
]
ICON_LIB = ROOT / 'assets' / 'icons' / 'lucide'
CUSTOM_LIB = ROOT / 'assets' / 'icons' / 'ui'
SVG_TAG = re.compile(r'<svg\b[^>]*>', re.S)
ICON_NAME = re.compile(r'data-icon="(lucide|ui):([\w-]+)"')
SHELL_WRAPPER = '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" aria-hidden="true">'
LUCIDE_CSS_PATHS = ('m7 15 5 5 5-5', 'm7 9 5-5 5 5', 'M3 12a9 9 0 1 0 9-9', 'M20 6 9 17l-5-5')


def scan_icons() -> list[str]:
    """Every business SVG is labelled Lucide, and no CSS icon is hand-drawn."""
    problems: list[str] = []
    for path in ICON_SOURCES:
        if not path.exists():
            continue
        text = path.read_text(encoding='utf-8', errors='replace')
        for match in SVG_TAG.finditer(text):
            tag = match.group(0)
            name = ICON_NAME.search(tag)
            where = f'{path.resolve().relative_to(ROOT)}:{text.count(chr(10), 0, match.start()) + 1}'
            if name:
                lib = ICON_LIB if name.group(1) == 'lucide' else CUSTOM_LIB
                if name.group(2) not in ('trash-refresh',) and not (lib / (name.group(2) + '.svg')).exists():
                    problems.append(f'{where}: [icon] {name.group(1)}:{name.group(2)} 没有对应的 SVG 资源')
            elif tag != SHELL_WRAPPER:
                problems.append(f'{where}: [icon] 未标记的 SVG，换成 data-icon="lucide:…"')
    kit = KIT.read_text(encoding='utf-8', errors='replace')
    for lineno, line in enumerate(kit.splitlines(), 1):
        if 'data:image/svg+xml' in line and not any(p in line for p in LUCIDE_CSS_PATHS):
            problems.append(f'{KIT.relative_to(ROOT)}:{lineno}: [icon] CSS 内嵌图标不是 Lucide 路径')
    return problems


CHROME = ROOT / 'MergeStudio' / 'ui' / 'index.html'
TOOLBAR_LIMIT = 8
GLOBALS_FILE = ROOT / 'MergeStudio' / 'ui' / 'js'
GLOBALS_ALLOWED = {
    'window.WorkspaceProject',
    'window.ProjectSidebar',
    'window.AutoIdentity',
    'window.IdentityReview',
    'window.FrameSkimmer',
    'window.App', 'window.MergeAnalysis', 'window.MergeIdentity', 'window.Timeline',
    'window.CutEditor', 'window.CutSegments', 'window.Preview', 'window.Heat',
    'window.API', 'window.FaceEmbedder', 'window.GlobalSettings', 'window.MediaControls',
    'window.Params', 'window.SelectMenu', 'window.ExportFlow', 'window.ExportProgress',
    'window.Alignment', 'window.MergeSettings',
    # 预览点框与项目备选模型：两个 UI 模块之间的跨文件挂钩（沿用 app.js 的 IIFE 约定）。
    'window.PreviewPeople', 'window.CandidateModels',
    'window.MergeIdentityFix', 'window.MergeIdentityFixScores', 'window.MergeIdentityFixApply',
    # 历史遗留：app.js 内部跨 IIFE 的挂钩，未重构。新增全局不要往这里加。
    'window.MSLayoutApply', 'window.MSSidebar', 'window.MSFaceFocus',
    'window.MSFaceFocusNoteFit', 'window.MSZoomApply', 'window.__HEAT_SLOW__',
}


def scan_toolbar() -> list[str]:
    """顶栏图标按钮只允许 8 个：再多就没有层级了。"""
    problems: list[str] = []
    if not CHROME.exists():
        return problems
    text = CHROME.read_text(encoding='utf-8', errors='replace')
    if '<header' not in text or '</header>' not in text:
        return problems
    header = text[text.index('<header'):text.index('</header>')]
    count = 0
    for tag in re.finditer(r'<button\b[^>]*>', header):
        cls = re.search(r'class="([^"]*)"', tag.group(0))
        # 只数按钮本体，别把 .chrome__toggles 这个容器算进去
        if cls and 'chrome__toggle' in cls.group(1).split():
            count += 1
    if count > TOOLBAR_LIMIT:
        problems.append(f'{CHROME.relative_to(ROOT)}: [toolbar] 顶栏图标按钮 {count} 个，超过 {TOOLBAR_LIMIT}；'
                        f'新增动作请进菜单')
    return problems


def scan_globals() -> list[str]:
    """新增 window 全局必须在白名单登记，否则复杂度的闸门形同不存在。"""
    problems: list[str] = []
    if not GLOBALS_FILE.exists():
        return problems
    for path in sorted(GLOBALS_FILE.glob('*.js')):
        text = path.read_text(encoding='utf-8', errors='replace')
        for match in re.finditer(r'window\.([A-Za-z_$][\w$]*)\s*=', text):
            name = 'window.' + match.group(1)
            if name not in GLOBALS_ALLOWED:
                line = text.count('\n', 0, match.start()) + 1
                problems.append(f'{path.relative_to(ROOT)}:{line}: [global] 未登记的全局 {name}；'
                                f'加进 ui_lint.GLOBALS_ALLOWED 或改成模块内变量')
    return problems


def main(argv: list[str]) -> int:
    wanted = [p for p in TARGETS if p != KIT] + [KIT]

    if "--list" in argv:
        for p in wanted:
            state = "exists" if p.exists() else "MISSING"
            print(f"{state:8} {p.relative_to(ROOT)}")
        return 0

    if not KIT.exists():
        print(f"FATAL 设计基座缺失：{KIT.relative_to(ROOT)}")
        return 2

    problems: list[str] = []
    for path in wanted:
        problems.extend(scan(path))
    problems.extend(scan_icons())
    problems.extend(scan_toolbar())
    problems.extend(scan_globals())

    if not problems:
        print(f"ui-lint PASS  ({len(wanted)} files)")
        return 0

    for p in problems:
        print(p)
    print(f"\nui-lint FAIL  {len(problems)} 处")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
