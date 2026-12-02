"""Refresh generated inline assets for backward-compatible embedded trainers.

Older long-running trainers hot-read trainer.html but do not know new JS routes.
Canonical sources remain in assets/. Run before ui_lint after editing them.

2026-10-21：侧边栏不再内联。内联副本会在页面里重新定义 window.AppShell，把
assets/app-shell.js 整个盖掉——副本一漂移，看板页就在跟 6780 通信、dot 全显示未启动
（实测踩过）。现在 trainer.html 只有一行 `<script src="/app-shell.js">`，单一实现；
页面自己的 monitor.css / monitor-ui.js 仍然内联，那是给"不认识新路由的旧进程"的兼容。
"""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]

SHELL_REF = '<script src="/app-shell.js">'


def build(root=ROOT):
    target = root/'WebUI/trainer.html'
    text = target.read_text(encoding='utf-8')
    for key, source, tag in [('style','monitor.css','style'),
                             ('view','monitor-ui.js','script'),
                             ('chart','loss-chart.js','script')]:
        pattern = rf'<!-- monitor:{key}:start -->.*?<!-- monitor:{key}:end -->'
        body = (root/'assets'/source).read_text(encoding='utf-8')
        if key == 'view':
            body = '\n'.join((root/'assets'/name).read_text(encoding='utf-8') for name in
                             ('preview-groups.js', 'loss-series.js', 'loss-chart-data.js')) + '\n' + body
        replacement = f'<!-- monitor:{key}:start -->\n<{tag}>\n{body}\n</{tag}>\n<!-- monitor:{key}:end -->'
        text, count = re.subn(pattern, lambda _: replacement, text, flags=re.S)
        if count != 1:
            raise RuntimeError(f'Expected exactly one {key} marker, got {count}')
    # 侧边栏只允许以引用方式出现：内联副本会覆盖 window.AppShell。
    if '<!-- monitor:shell:start -->' in text:
        raise RuntimeError('trainer.html 又内联了侧边栏：请改成 ' + SHELL_REF)
    if SHELL_REF not in text:
        raise RuntimeError('trainer.html 缺少 ' + SHELL_REF)
    target.write_text(text,encoding='utf-8',newline='\n')
    # Existing MergeStudio servers already serve files from ui/ but do not know
    # the new canonical route. Keep a generated fallback for those live hosts.
    merge_ui = root/'MergeStudio/ui'
    if merge_ui.is_dir():
        shell = (root/'assets/app-shell.js').read_text(encoding='utf-8')
        (merge_ui/'app-shell.js').write_text('// Generated from assets/app-shell.js; do not edit.\n'+shell,
                                           encoding='utf-8',newline='\n')


if __name__ == '__main__':
    build()
    print('Monitor inline assets refreshed from assets/')
