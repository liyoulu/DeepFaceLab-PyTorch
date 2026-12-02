# -*- coding: utf-8 -*-
"""faceid_browser —— iOS 相册风格 faceid 分组浏览/删除工具

用法：
  python tools/faceid_browser.py --root <含 faceid_group_xxx 子夹的目录> [--port 8100]

功能：
  首页 = 每个子目录显示一张封面（iOS 相册网格），显示组名+张数
  点击封面 → 展开该组全部脸图
  图片交互：单击选中（高亮框）/ Shift+点击范围多选 / Ctrl+A 全选
  删除：选中图移到 <root>/.trash/（可恢复），按组名+文件名保留路径
  快捷键：Delete=删除选中，Esc=取消选中，Backspace=返回上级
"""
import argparse
import sys
import datetime
import json
import os
import re
import shutil
import threading
import collections
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import unquote, urlparse, parse_qs, urlsplit
try:
    from tools.gallery_sort_store import load_sort, save_sort
except ModuleNotFoundError:
    from gallery_sort_store import load_sort, save_sort

def reveal_file_in_explorer(path):
    """通过 Shell 原生接口定位文件，避免 Explorer 命令行静默丢失选择。"""
    import ctypes
    from ctypes import wintypes
    if os.name != 'nt':
        raise OSError('此功能需要 Windows 资源管理器')
    shell = ctypes.WinDLL('shell32')
    ole = ctypes.WinDLL('ole32')
    ole.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole.CoInitializeEx.restype = ctypes.c_long
    ole.CoUninitialize.argtypes = []
    shell.ILCreateFromPathW.argtypes = [wintypes.LPCWSTR]
    shell.ILCreateFromPathW.restype = ctypes.c_void_p
    shell.ILFindLastID.argtypes = [ctypes.c_void_p]
    shell.ILFindLastID.restype = ctypes.c_void_p
    shell.ILFree.argtypes = [ctypes.c_void_p]
    shell.SHOpenFolderAndSelectItems.argtypes = [ctypes.c_void_p, wintypes.UINT,
                                               ctypes.POINTER(ctypes.c_void_p), wintypes.DWORD]
    shell.SHOpenFolderAndSelectItems.restype = ctypes.c_long
    initialized = ole.CoInitializeEx(None, 2)  # 每个 HTTP 工作线程单独初始化 COM。
    if initialized < 0:
        raise OSError(f'Windows Shell 初始化失败：0x{initialized & 0xffffffff:08X}')
    folder_id = file_id = None
    try:
        folder_id = shell.ILCreateFromPathW(os.path.dirname(path))
        file_id = shell.ILCreateFromPathW(path)
        if not folder_id or not file_id:
            raise OSError('Windows 无法解析该文件路径')
        items = (ctypes.c_void_p * 1)(shell.ILFindLastID(file_id))
        result = shell.SHOpenFolderAndSelectItems(folder_id, 1, items, 0)
        if result < 0:
            raise OSError(f'资源管理器定位失败：0x{result & 0xffffffff:08X}')
    finally:
        if file_id:
            shell.ILFree(file_id)
        if folder_id:
            shell.ILFree(folder_id)
        ole.CoUninitialize()


HTML = """<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>FaceID Group Browser</title>
<style>
/*__UI_KIT__*/
* { margin:0; padding:0; box-sizing:border-box; }
body { background:var(--page); color:var(--ink); font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif; height:100vh; overflow:hidden; display:flex; flex-direction:column; }
#topbar { position:sticky; top:0; z-index:100; flex:none; height:49px; background:var(--card); padding:10px 16px 10px var(--sp-2); display:flex; align-items:center; gap:6px; border-bottom:1px solid var(--hover); }
#topbar h1 { font-size:var(--fs-2); font-weight:600; flex:1; }
.iconbtn.dim { opacity:.35; cursor:default; }
.iconbtn.active { background:var(--accent); color:var(--accent-ink); }
#btn-selectmode { width:auto; padding:0 10px; font-size:var(--fs-1); font-weight:600; }
.face-item.mismatch { border-color:var(--error); }
.face-item.dupe { border-color:var(--error); }
.face-item .cnum { position:absolute; top:2px; left:2px; z-index:2; font-size:var(--fs-1); line-height:1.3; padding:1px 4px; border-radius:var(--r-1); background:var(--shadow-float); color:var(--error); pointer-events:none; }
.face-item .cnum.keep { color:var(--act); }
/* 训练 loss 角标：仿 iOS 图标名质感，按图局部亮度自动切白字/深字 */
.face-item .loss-badge { position:absolute; right:4px; bottom:4px; z-index:3;
  font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI",sans-serif;
  font-size:var(--fs-1); font-weight:500; letter-spacing:-0.15px; line-height:16px;
  font-variant-numeric:tabular-nums; -webkit-font-smoothing:antialiased;
  pointer-events:none; user-select:none; }
.face-item .loss-badge.light, .group-card .glabel.light { color:var(--ink);
  text-shadow:0 1px 2px var(--scrim), 0 0 1px var(--page); }
.face-item .loss-badge.dark, .group-card .glabel.dark { color:var(--page);
  text-shadow:0 1px 2px var(--ink), 0 0 1px var(--ink); }
#modal-progress { height:6px; background:var(--hover); border-radius:var(--r-1); margin-bottom:14px; overflow:hidden; }
#modal-progress-fill { height:100%; background:var(--accent); transition:width .3s; }
canvas.lm-cv { position:absolute; inset:0; width:100%; height:100%; pointer-events:none; }
.iconbtn.dim:hover { background:none; }
.iconbtn.dim:hover::after { opacity:0; }
#btn-back:hover { background:var(--hairline-strong); }
#btn-del:hover { background:var(--error); }
#sel-count { font-size:var(--fs-1); color:var(--ink-2); display:none; }
#title { flex:1; min-width:0; margin:0; visibility:hidden; }
#grid { display:grid; gap:4px; padding:4px; overflow-anchor:none; }
#grid.groups { grid-template-columns: repeat(auto-fill, minmax(180px, 1fr)); }
#grid.faces { grid-template-columns: repeat(auto-fill, minmax(var(--fs, 120px), 1fr)); }
/* 删除时的"渐隐副本"浮层：被删的那张在自身位置上淡出，网格则同时把后面的图补上来 */
#delete-layer { position:fixed; inset:0; z-index:900; pointer-events:none; }
#delete-layer .delete-ghost { position:fixed; margin:0; aspect-ratio:auto; pointer-events:none;
  will-change:transform,opacity; transform-origin:50% 50%; }
.group-card { position:relative; cursor:pointer; overflow:hidden; aspect-ratio:1; background:var(--card); }
.group-card.gsel { outline:3px solid var(--accent); outline-offset:-3px; }
.album-cover-flight { position:fixed; z-index:250; pointer-events:none; object-fit:cover; transform-origin:top left; margin:0;
  will-change:transform,opacity; backface-visibility:hidden; contain:paint; }
#size-slider { width:110px; accent-color:var(--accent); }
.dist-pop { position:fixed; z-index:260; width:340px; max-height:70vh; display:flex; flex-direction:column;
  background:var(--card); border:1px solid var(--hairline); border-radius:var(--r-3); box-shadow:var(--shadow-float); overflow:hidden; }
.dist-pop[hidden] { display:none; }
.dist-pop__head { display:flex; align-items:center; gap:8px; padding:8px 10px; border-bottom:1px solid var(--hairline); }
.dist-pop__body { flex:1 1 auto; min-height:200px; width:100%; background:var(--page); padding:2px; }
.heat-wrap { padding:8px 12px 4px; }
.heat-box { position:relative; }
.heat-grid { display:grid; gap:1px; }
.heat-cell { aspect-ratio:1; border-radius:var(--r-1); }
.heat-line { position:absolute; left:0; right:0; height:1px; background:var(--hairline); }
.heat-line--v { top:0; bottom:0; height:auto; width:1px; }
.heat-cross { position:absolute; background:var(--ink-3); opacity:.55; }
.heat-cross--v { top:0; bottom:0; width:1px; left:50%; }
.heat-cross--h { left:0; right:0; height:1px; top:50%; }

.heat-canvas { width:100%; height:auto; display:block; image-rendering:auto; }
.heat-cell { aspect-ratio:1; border-radius:var(--r-1); }
.heat-axis { display:flex; justify-content:space-between; font-size:var(--fs-1); color:var(--ink-2); margin-top:6px; }
.dist-axis { display:flex; align-items:center; gap:8px; }
.dist-axis__label { width:76px; font-size:var(--fs-1); color:var(--ink-2); }
.dist-axis__range { font-size:var(--fs-1); color:var(--ink-2); }
.dist-bars { display:flex; align-items:flex-end; gap:2px; height:56px; flex:1 1 auto; }
.dist-bar { flex:1 1 0; background:var(--accent); border-radius:var(--r-1) var(--r-1) 0 0; min-height:2px; }
.dist-pop__note { padding:12px; color:var(--ink-2); font-size:var(--fs-1); }
.marquee { position:fixed; z-index:240; pointer-events:none; border:1px solid var(--accent);
  background:var(--marquee-fill); border-radius:var(--r-1); }
#topbar button { border-radius:0; }
#topbar button.iconbtn, #topbar #zc-grid { border-radius:var(--r-2); }
#zoomctl { display:flex; align-items:center; gap:2px; }
.iconbtn { background:none; border:none; color:var(--ink-2); width:28px; height:28px; display:flex; align-items:center; justify-content:center; cursor:pointer; padding:0; position:relative; }
.iconbtn:hover { background:var(--hairline-strong); }
.iconbtn svg { display:block; color:var(--accent); }
.iconbtn:hover:not(:disabled) svg { color:var(--ink); }
.iconbtn.active svg { color:var(--accent-ink); }
.iconbtn:disabled svg { color:var(--ink-3); }
.iconbtn::after { content:attr(data-tip); position:absolute; top:calc(100% + 8px); left:50%; transform:translateX(-50%); background:var(--hover); border:1px solid var(--hairline-strong); color:var(--ink); font-size:var(--fs-1); padding:5px 10px; border-radius:var(--r-2); white-space:nowrap; opacity:0; pointer-events:none; transition:opacity .12s; z-index:300; }
.iconbtn:hover::after { opacity:1; }
#modal-mask { position:fixed; inset:0; z-index:400; background:var(--shadow-toast); display:none; align-items:center; justify-content:center; opacity:0; transition:opacity .15s; }
#modal-card { background:var(--card); border:1px solid var(--hover); border-radius:var(--r-3); min-width:280px; max-width:420px; padding:18px 20px 14px; transform:scale(.95); transition:transform .15s; }
#modal-text { color:var(--ink); font-size:var(--fs-1); line-height:1.5; margin-bottom:16px; word-break:break-all; }
#modal-btns { display:flex; gap:10px; justify-content:flex-end; }
#modal-btns button { border:none; cursor:pointer; font-size:var(--fs-1); padding:7px 18px; border-radius:var(--r-2); }
#modal-cancel { background:var(--hairline-strong); color:var(--ink); }
#modal-ok { background:var(--accent); color:var(--accent-ink); }
#modal-input { display:none; width:100%; background:var(--hover); border:1px solid var(--hairline-strong); color:var(--ink); font-size:var(--fs-1); padding:8px 10px; border-radius:var(--r-2); margin-bottom:16px; outline:none; }
#ctxmenu { position:fixed; z-index:500; display:none; background:var(--card); backdrop-filter:blur(20px) saturate(1.4); -webkit-backdrop-filter:blur(20px) saturate(1.4); border:1px solid var(--hairline-strong); border-radius:var(--r-2); padding:5px; min-width:210px; max-width:min(300px,calc(100vw - 12px)); max-height:calc(100vh - 12px); overflow-y:auto; box-shadow:0 8px 30px var(--shadow-toast); }
.ctx-item { display:flex; align-items:center; gap:10px; padding:6px 10px; color:var(--ink); font-size:var(--fs-1); border-radius:var(--r-1); cursor:pointer; }
.ctx-item:hover { background:var(--hairline-strong); }
.ctx-item svg { color:var(--act); flex:none; }
.ctx-section-title { display:flex; align-items:center; gap:10px; padding:6px 10px 3px; color:var(--ink); font-size:var(--fs-1); }
.ctx-section-title svg { color:var(--act); flex:none; }
.ctx-child { padding-left:52px; color:var(--ink-2); font-size:var(--fs-dense); min-height:28px; }
.ctx-child:hover { color:var(--ink); }
.ctx-child span { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.ctx-empty { padding:4px 10px 6px 52px; color:var(--ink-3); font-size:var(--fs-dense); }
.ctx-item.danger, .ctx-item.danger svg { color:var(--error); }
#grid-sentinel { height: 1px; }
#lightbox { position:fixed; inset:0; z-index:630; display:none; background:var(--shadow-float); opacity:0; transition:opacity .22s; }
#lb-img { position:absolute; left:50%; top:50%; transform:translate(-50%,-50%); max-width:92vw; max-height:92vh; object-fit:contain; }
.group-card img { width:100%; height:100%; object-fit:cover; display:block; }
.group-card .glabel { position:absolute; bottom:0; left:0; right:0; padding:8px 10px 6px;
  pointer-events:none; -webkit-font-smoothing:antialiased; }
.group-card .gname { font-size:var(--fs-1); font-weight:600; color:inherit; }
.group-card .gcount { font-size:var(--fs-1); color:inherit; opacity:.85; }
.face-item { position:relative; cursor:pointer; overflow:hidden; aspect-ratio:1; background:var(--card); border:2px solid transparent; transition:border-color .1s; }
.face-item img { width:100%; height:100%; object-fit:cover; display:block; pointer-events:none; }
/* 选中走 outline，不抢 border-color：这样「选中 + 重复/不匹配（红框）」能同时看见 */
.face-item.selected { outline:2px solid var(--accent); outline-offset:-2px; }
.face-item .fname { position:absolute; bottom:0; left:0; right:0; font-size:var(--fs-1); color:var(--ink-2); padding:2px 4px; background:linear-gradient(transparent,var(--shadow-float)); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; pointer-events:none; } /*scrim*/
#status { position:fixed; bottom:12px; right:12px; background:var(--hover); padding:8px 16px; font-size:var(--fs-1); color:var(--ink-2); z-index:100; display:none; }
#hover-preview-wrap { position:fixed; z-index:620; display:none; filter:drop-shadow(0 12px 40px var(--shadow-toast)); }
#hover-preview { background:var(--card); padding:12px; width:100%; height:100%; flex-direction:column; opacity:0; transform:scale(.92); transform-origin:top left; transition:opacity .14s ease, transform .14s cubic-bezier(.2,.7,.3,1); }
#hover-preview.hp-show { opacity:1; transform:scale(1); }
#hover-preview .hp-grid { display:grid; gap:4px; overflow-y:auto; overflow-x:hidden; min-height:0; align-content:start; }
#hover-preview .hp-grid img { width:100%; aspect-ratio:1; object-fit:cover; background:var(--page); }
#hover-preview .hp-grid::-webkit-scrollbar { width:4px; }
#hover-preview .hp-grid::-webkit-scrollbar-thumb { background:var(--ink-3); border-radius:var(--r-pill); }
#hover-preview .hp-grid::-webkit-scrollbar-thumb:hover { background:var(--ink-2); }
#hover-preview .hp-grid::-webkit-scrollbar-track { background:transparent; }
html { height:100%; }
html, body { -webkit-user-select:none; user-select:none; }
#scrollarea { flex:1; min-height:0; overflow-y:auto; overflow-x:hidden; scrollbar-gutter:stable; }
#modal-input { -webkit-user-select:text; user-select:text; }
img { -webkit-user-drag:none; }
</style>
</head>
<body>
<script src="/app-shell.js"></script>
<div id="topbar">
  <button id="btn-back" class="iconbtn" onclick="goBack()" data-tip="返回" style="display:none;"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:chevron-left" aria-hidden="true"><path d="m15 18-6-6 6-6" /></svg></button>
  <div id="zoomctl" style="display:none;">
    <button id="zc-grid" class="iconbtn" data-tip="恢复自动尺寸"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:grid-3x3" aria-hidden="true"><rect width="18" height="18" x="3" y="3" rx="2" /> <path d="M3 9h18" /> <path d="M3 15h18" /> <path d="M9 3v18" /> <path d="M15 3v18" /></svg></button>
    <button id="zc-minus" class="iconbtn" data-tip="缩小"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:minus" aria-hidden="true"><path d="M5 12h14" /></svg></button>
    <input type="range" id="size-slider" min="0" max="2" step="1" oninput="applySize(this.value)">
    <button id="zc-plus" class="iconbtn" data-tip="放大"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:plus" aria-hidden="true"><path d="M5 12h14" /> <path d="M12 5v14" /></svg></button>
  </div>
  <h1 id="title"></h1>
  <span id="sel-count"></span>
  <button id="btn-selectmode" class="iconbtn" onclick="toggleSelectMode()" data-tip="选择模式：单击即多选">Select</button>
  <button id="btn-landmarks" class="iconbtn" onclick="toggleLandmarks()" data-tip="显示人脸标记点" aria-label="显示人脸标记点" aria-pressed="false"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:grip" aria-hidden="true"><circle cx="12" cy="5" r="1" /> <circle cx="19" cy="5" r="1" /> <circle cx="5" cy="5" r="1" /> <circle cx="12" cy="12" r="1" /> <circle cx="19" cy="12" r="1" /> <circle cx="5" cy="12" r="1" /> <circle cx="12" cy="19" r="1" /> <circle cx="19" cy="19" r="1" /> <circle cx="5" cy="19" r="1" /></svg></button>
  <button id="btn-mask" class="iconbtn" onclick="toggleMasks()" data-tip="显示遮罩" aria-label="显示遮罩" aria-pressed="false"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:scan-face" aria-hidden="true"><path d="M3 7V5a2 2 0 0 1 2-2h2" /><path d="M17 3h2a2 2 0 0 1 2 2v2" /><path d="M21 17v2a2 2 0 0 1-2 2h-2" /><path d="M7 21H5a2 2 0 0 1-2-2v-2" /><path d="M8 14s1.5 2 4 2 4-2 4-2" /><path d="M9 9h.01" /><path d="M15 9h.01" /></svg></button>
  <button id="btn-newfolder" class="iconbtn" onclick="ctxNewFolder()" data-tip="移到新文件夹" aria-label="移到新文件夹"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:folder-plus" aria-hidden="true"><path d="M12 10v6" /> <path d="M9 13h6" /> <path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z" /></svg></button>
  <button id="btn-merge" class="iconbtn" onclick="ctxMergeMain()" data-tip="合并选中到主簇"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:merge" aria-hidden="true"><path d="m8 6 4-4 4 4" /> <path d="M12 2v10.3a4 4 0 0 1-1.172 2.872L4 22" /> <path d="m20 22-5-5" /></svg></button>
  <button id="btn-sort" class="iconbtn" onclick="showSortMenu(event)" data-tip="排序"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:arrow-up-down" aria-hidden="true"><path d="m21 16-4 4-4-4" /> <path d="M17 20V4" /> <path d="m3 8 4-4 4 4" /> <path d="M7 4v16" /></svg></button>
  <button id="btn-dedupe" class="iconbtn" onclick="dedupeOrMoveMarked()" data-tip="查重"><svg id="dd-icon-find" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:copy" aria-hidden="true"><rect width="14" height="14" x="8" y="8" rx="2" ry="2" /> <path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2" /></svg><svg id="dd-icon-move" style="display:none" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:folder-input" aria-hidden="true"><path d="M2 9V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H20a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-1" /> <path d="M2 13h10" /> <path d="m9 16 3-3-3-3" /></svg></button>
  <button id="btn-dist" class="iconbtn" hidden onclick="openDist()" aria-expanded="false" aria-haspopup="dialog" data-tip="角度分布（仅 src/dst）" aria-label="角度分布"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" data-icon="lucide:chart-column"><path d="M4 20V10M9 20V5M14 20v-6M19 20V8"/></svg></button>
<button id="btn-del" class="iconbtn" onclick="ctxDeleteSel()" data-tip="删除选中"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:trash-2" aria-hidden="true"><path d="M10 11v6" /> <path d="M14 11v6" /> <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6" /> <path d="M3 6h18" /> <path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" /></svg></button>
</div>
<div id="scrollarea"><div id="grid" class="groups"></div><div id="grid-sentinel"></div></div>
<div id="status"></div>
<div id="hover-preview-wrap"><div id="hover-preview"></div></div>
<div id="modal-mask"><div id="modal-card"><div id="modal-text"></div><input id="modal-input" type="text"><div id="modal-btns"><button id="modal-cancel">取消</button><button id="modal-ok">确认</button></div></div></div>
<div id="ctxmenu"></div>
<div id="lightbox"><img id="lb-img" alt=""></div>
<div id="dist-pop" class="dist-pop" role="dialog" aria-label="角度分布" hidden>
  <div id="dist-pop-body" class="dist-pop__body"></div>
</div>
<script>
  // 画布等拿不到 var() 的地方，读一次计算值
  const CSSV = function (k) { return getComputedStyle(document.documentElement).getPropertyValue(k).trim(); };

const API = window.__API__ || '';
let currentGroup = null;
let selected = new Set();
let lastClickIdx = -1;
let allFaces = [];
let gridObs = null;
// 大群组窗口化渲染的阈值/缓冲行数/当前状态（见 faceWindow 与 startGridWindow）
const GRID_WINDOW_THRESHOLD = 1200;
const GRID_WINDOW_BUFFER = 10;   // 行缓冲：拖动滚动条时不至于先露白再补图
let gridWin = null;
let groupSel = new Set();
let lastGroup = null;
let allGroups = [];
let lastGroupIdx = -1;
let groupCards = [];
const physKeys = { ctrl: false, shift: false, meta: false };

async function api(path, opts) {
  const r = await fetch(API + path, opts);
  return r.json();
}

// ── 首页：分组列表 ──
async function loadGroups() {
  if(albumTransition)albumTransition.cancel();
  const navigation = ++galleryNavigation;
  stopGridWindow();
  currentGroup = null;
  selected.clear();
  groupSel.clear(); lastGroup = null; lastGroupIdx = -1;
  // 刷新目录只清除已选项目；Select 模式由用户显式开关，删除后也保持。
  document.getElementById('btn-back').style.display = 'none';
  document.getElementById('sel-count').style.display = 'none';
  document.getElementById('zoomctl').style.display = 'none';
  document.getElementById('title').textContent = '';   // 组总览不显示标题（该元素留作 flex 占位，别删）
  const _sen0 = document.getElementById('grid-sentinel');
  if (_sen0) _sen0.style.display = 'none';
  const data = await api('/api/groups');
  if(navigation !== galleryNavigation)return;
  const grid = document.getElementById('grid');
  grid.className = 'groups';
  grid.innerHTML = '';
  const groups = data.groups || [];
  groups.sort((a, b) => b.count - a.count);
  allGroups = groups;
  groupCards = [];
  groups.forEach((g, i) => {
    const card = document.createElement('div');
    card.className = 'group-card';
    const gLabel = g.root ? '（根目录）' : g.name;
    if (g.cover) card.dataset.cover = g.cover;
    card.innerHTML = `<img src="/api/thumb/${encodeURIComponent(g.name)}" loading="${i < 8 ? 'eager' : 'lazy'}">
      <div class="glabel light"><div class="gname">${gLabel}</div><div class="gcount">${g.count} 张</div></div>`;
    const cover = card.querySelector('img');
    const label = card.querySelector('.glabel');
    const updateContrast = () => sampleImageContrast(cover, label, false);
    if (cover.complete && cover.naturalWidth) updateContrast();
    else cover.addEventListener('load', updateContrast, { once: true });
    card.onclick = () => {
      if (physKeys.ctrl || physKeys.meta) toggleGroupSel(g.name, card, i);
      else if (physKeys.shift && groupSel.size > 0) rangeGroupSel(i);
      else if (selectMode || groupSel.size > 0) toggleGroupSel(g.name, card, i);
      else openGroupAnimated(g.name, card);
    };
    card.onmouseenter = () => { hpHoverGroup = g.name; prefetchGroup(g.name, g.cover); };
    card.onmouseleave = () => { hpHoverGroup = null; };
    if (g.name !== '.') card.addEventListener('contextmenu', (e) => showGroupCtx(e, g.name));
    groupCards.push({ name: g.name, el: card });
    grid.appendChild(card);
  });
  updateSelUI();
}

let hpHideTimer = null, hpOnPv = false;
const HP_SIZES = [180, 250, 340];
const hpCache = {};
let hpHoverGroup = null;

function endHoverPreview() {
  hpOnPv = false;
  const pv = document.getElementById('hover-preview');
  const wp = document.getElementById('hover-preview-wrap');
  if (pv && wp) {
    pv.classList.remove('hp-show');
    clearTimeout(hpHideTimer);
    hpHideTimer = setTimeout(() => { if (!hpOnPv) { pv.style.display = 'none'; wp.style.display = 'none'; } }, 150);
  }
}

function squirclePath(w, h, d, n) {
  d = Math.min(d, w / 2, h / 2);
  const seg = 10;
  const pts = [];
  const corner = (cx, cy, a0, a1) => {
    for (let i = 0; i <= seg; i++) {
      const t = a0 + (a1 - a0) * i / seg;
      const c = Math.cos(t), s = Math.sin(t);
      const x = cx + d * Math.sign(c) * Math.pow(Math.abs(c), 2 / n);
      const y = cy + d * Math.sign(s) * Math.pow(Math.abs(s), 2 / n);
      pts.push((pts.length === 0 ? 'M' : 'L') + x.toFixed(2) + ' ' + y.toFixed(2));
    }
  };
  corner(d, d, Math.PI, Math.PI * 1.5);
  corner(w - d, d, Math.PI * 1.5, Math.PI * 2);
  corner(w - d, h - d, 0, Math.PI * 0.5);
  corner(d, h - d, Math.PI * 0.5, Math.PI);
  return pts.join(' ') + ' Z';
}

async function showHoverPreview(name, e) {
  const pv = document.getElementById('hover-preview');
  if (!pv) return;
  let faces = hpCache[name];
  if (!faces) {
    try { const data = await api(`/api/group/${encodeURIComponent(name)}`); faces = hpCache[name] = (data.faces || []); }
    catch (err) { return; }
  }
  if (!faces.length) return;
  const cells = faces.map(f => `<img src="/api/face/${encodeURIComponent(name)}/${encodeURIComponent(f)}?t=1" loading="lazy">`).join('');
  pv.innerHTML = `<div class="hp-grid">${cells}</div>`;
  pv.querySelector('.hp-grid').onclick = () => openGroup(name);
  pv.onmouseenter = () => { hpOnPv = true; clearTimeout(hpCloseTimer); };
  pv.onmouseleave = () => { hpOnPv = false; endHoverPreview(); };
  const n = faces.length;
  // 预览格子尺寸 = 网页图片当前尺寸（--fs，未设置时用 CSS 默认 120px）
  let cell = parseInt(getComputedStyle(document.documentElement).getPropertyValue('--fs')) || 0;
  if (!cell) {
    const slv = document.getElementById('size-slider');
    cell = (slv && slv.value !== '' && HP_SIZES[Number(slv.value)]) ? HP_SIZES[Number(slv.value)] : 120;
  }
  const cgap = 4, pad = 24;
  const W_max = innerWidth * 0.94, H_max = innerHeight * 0.86;
  const colsMax = Math.max(1, Math.floor((W_max - pad - cgap) / (cell + cgap)));
  const cols = Math.min(colsMax, n);
  const rows = Math.ceil(n / cols);
  const w = Math.min(W_max, cols * (cell + cgap) - cgap + pad);
  const h = Math.min(H_max, rows * (cell + cgap) - cgap + pad + 2);
  pv.querySelector('.hp-grid').style.gridTemplateColumns = `repeat(${cols}, minmax(0, 1fr))`;
  const gap = 3;
  let x, y, flipX = false, flipY = false;
  if (e) {
    x = e.clientX + gap; y = e.clientY + gap;
    if (x + w > innerWidth - 6) { x = Math.max(6, e.clientX - w - gap); flipX = true; }
    if (y + h > innerHeight - 6) { y = Math.max(6, e.clientY - h - gap); flipY = true; }
  } else {
    x = Math.max(6, (innerWidth - w) / 2); y = Math.max(6, (innerHeight - h) / 2);
  }
  const wp = document.getElementById('hover-preview-wrap');
  pv.style.transformOrigin = (flipX ? 'right' : 'left') + ' ' + (flipY ? 'bottom' : 'top');
  wp.style.width = w + 'px'; wp.style.height = h + 'px';
  wp.style.left = x + 'px'; wp.style.top = y + 'px';
  pv.style.clipPath = `path("${squirclePath(w, h, 26, 5)}")`;
  clearTimeout(hpHideTimer);
  wp.style.display = 'block';
  pv.style.display = 'flex';
  void pv.offsetHeight;
  pv.classList.add('hp-show');
}

function toggleGroupSel(name, card, idx) {
  if (groupSel.has(name)) { groupSel.delete(name); card.classList.remove('gsel'); }
  else { groupSel.add(name); lastGroup = name; card.classList.add('gsel'); if (idx !== undefined) lastGroupIdx = idx; }
  updateGroupSelUI();
}

function rangeGroupSel(idx) {
  if (lastGroupIdx < 0) lastGroupIdx = idx;
  const a = Math.min(lastGroupIdx, idx), b = Math.max(lastGroupIdx, idx);
  for (let i = a; i <= b; i++) {
    const gc = groupCards[i];
    if (!gc) continue;
    groupSel.add(gc.name);
    gc.el.classList.add('gsel');
  }
  lastGroupIdx = idx;
  updateGroupSelUI();
}

function updateGroupSelUI() {
  updateSelUI();
}

const AUTO_DIR_NAMES = new Set(['noise', 'faceid_noise', 'merged', 'groups', 'repeated', 'blurry', 'low_quality', 'medium_quality', 'high_quality']);
function isClusterCandidate(group) {
  const name = (group.name || '').toLowerCase();
  return name && !name.startsWith('.') && !name.startsWith('trash:')
    && !AUTO_DIR_NAMES.has(name) && !/^(?:faceid_)?noise(?:[_-]|$)/.test(name)
    && !/^filtered(?:[_-]|$)/.test(name);
}

function mainClusterName() {
  const candidates = (allGroups || []).filter(isClusterCandidate);
  const bySize = (a, b) => (Number(b.count) || 0) - (Number(a.count) || 0) || a.name.localeCompare(b.name);
  const explicit = candidates.find(g => g.name.toLowerCase() === 'faceid_group_000')
    || candidates.find(g => g.name === '000')
    || candidates.filter(g => /^(?:(?:faceid[_-])?group[_-])?0+$/i.test(g.name)).sort(bySize)[0];
  return (explicit || candidates.sort(bySize)[0] || {}).name || null;
}


async function mergeGroups() {
  const target = mainClusterName();
  if (!target) return;
  const sources = Array.from(groupSel).filter(n => n !== target);
  if (sources.length === 0) return;
  if (!await showConfirm(`把 ${sources.length} 个组（${sources.join('、')}）并入 ${target}/ ？`)) return;
  const r = await api('/api/merge', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ groups: sources, target: target })
  });
  if (r.moved !== undefined) { invalidateCaches([...sources, target]); console.log(`组级合并 ${r.moved} 张`); loadGroups(); }
}

async function trashGroups() {
  const sources = Array.from(groupSel);
  if (sources.length === 0) return;
  const total = sources.reduce((a, nm) => a + ((allGroups.find(g => g.name === nm) || {}).count || 0), 0);
  if (!await showConfirm(`永久删除 ${sources.length} 个组（${sources.join('、')}）共 ${total} 张？（不可恢复）`)) return;
  const r = await api('/api/delete-groups', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ groups: sources })
  });
  if (r.deleted !== undefined) { invalidateCaches(sources); console.log(`永久删除 ${r.deleted} 张`); loadGroups(); refreshShellDirs(); }
}

async function groupsToNew() {
  const sources = Array.from(groupSel);
  if (sources.length === 0) return;
  const target = await showPrompt(`把 ${sources.length} 个组（${sources.join('、')}）的全部图移到新文件夹，文件夹名：`, 'faceid_group_new');
  if (!target) return;
  const r = await api('/api/merge', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ groups: sources, target: target })
  });
  if (r.moved !== undefined) { invalidateCaches([...sources, target]); console.log(`移入新夹 ${r.target} 共 ${r.moved} 张`); loadGroups(); }
}

// 悬停预取：点下去再请求 /api/group 的话，48k 组那份 2.7MB JSON 要几百毫秒，
// 这段时间动画根本还没开始 —— 用户看到的就是"点了一下，卡一下，才飞"。
const groupPrefetch = new Map();          // name -> {ts, promise}

function prefetchGroup(name, cover) {
  if (!name) return;
  const hit = groupPrefetch.get(name);
  if (!hit || Date.now() - hit.ts > 60000) {
    const entry = { ts: Date.now(), promise: api(`/api/group/${encodeURIComponent(name)}`) };
    entry.promise.catch(() => groupPrefetch.delete(name));
    groupPrefetch.set(name, entry);
  }
  // 顺手把封面那张大图拉进缓存，飞行结束时目标格不是空白
  if (cover) {
    const img = new Image();
    img.src = `/api/face/${encodeURIComponent(name)}/${encodeURIComponent(cover)}?t=1`;
  }
}

async function fetchGroup(name) {
  const hit = groupPrefetch.get(name);
  if (hit && Date.now() - hit.ts <= 60000) {
    groupPrefetch.delete(name);
    try { return await hit.promise; } catch (err) { /* 落回现取 */ }
  }
  return api(`/api/group/${encodeURIComponent(name)}`);
}

// Only explicit album navigation animates; refreshes and sorting keep their position.
let albumTransition = null;
function albumFlightTiming(fromRect, toRect) {
  const base = springCurve();
  const dist = Math.hypot(toRect.left - fromRect.left, toRect.top - fromRect.top);
  const ratio = Math.max(0.01, (toRect.width || 1) / Math.max(1, fromRect.width || 1));
  const scaleDelta = Math.abs(Math.log(ratio));
  const duration = Math.min(760, base.duration + dist * 0.05 + scaleDelta * 90);
  return {easing: base.easing, duration: Math.round(duration)};
}
let lastOpenCard = null;   // 从哪张组卡片进来的，返回时飞回去
let shellLinks = {};          // 各界面地址（/api/shell-dirs 的 links）
let currentGroupDir = '';     // 当前组的绝对路径（跳遮罩编辑器用）
let galleryNavigation = 0;
// 等到某张图的尺寸/位置连续两帧不变 —— 换组时 initSlider 会在 rAF 里重排，
// 立刻量到的矩形是旧的，飞行终点就会落在错的位置（第二个相册"抽风"的主因）。
async function stableRect(selector, tries) {
  let last = null;
  for (let i = 0; i < (tries || 15); i++) {
    await new Promise((resolve) => requestAnimationFrame(resolve));
    const el = document.querySelector(selector);
    if (!el) continue;
    const rect = el.getBoundingClientRect();
    if (!rect.width || !rect.height) continue;
    if (last && Math.abs(last.left - rect.left) < 0.5 && Math.abs(last.top - rect.top) < 0.5
        && Math.abs(last.width - rect.width) < 0.5 && Math.abs(last.height - rect.height) < 0.5) return rect;
    last = rect;
  }
  return last;
}

// 进入相册前就计算第一张照片的落点。返回目录列表后 grid 是组卡片，
// 不能只依赖上一组留下的 .face-item，否则第二次打开仍走慢路径。
function predictedFirstCellRect(name) {
  const scroll = document.getElementById('scrollarea');
  const grid = document.getElementById('grid');
  if (!scroll || !grid) return null;
  const cs = getComputedStyle(grid);
  // 大组 startGridWindow() 会把 paddingTop 设为 0；普通组仍是 CSS 的 4px。
  const windowed = allGroups.some(g => g.name === name && g.count > GRID_WINDOW_THRESHOLD);
  const padTop = windowed ? 0 : (parseFloat(cs.paddingTop) || 0);
  const padLeft = parseFloat(cs.paddingLeft) || 0;
  const padRight = parseFloat(cs.paddingRight) || 0;
  const scrollRect = scroll.getBoundingClientRect();
  const gridRect = grid.getBoundingClientRect();
  if (!gridRect.width) return null;
  const gap = parseFloat(cs.columnGap) || 0;
  // 重开同一组时 initSlider() 会保留缩放，换组才清掉 --fs。
  const minWidth = sliderGroup === name ? (parseFloat(cs.getPropertyValue('--fs')) || 120) : 120;
  const innerWidth = gridRect.width - padLeft - padRight;
  const cols = Math.max(1, Math.floor((innerWidth + gap) / (minWidth + gap)));
  const cellWidth = (innerWidth - gap * (cols - 1)) / cols;
  if (!cellWidth) return null;
  // 抵消当前滚动：目标网格在进入相册后会滚回顶部。
  const offsetTop = gridRect.top - scrollRect.top + (scroll.scrollTop || 0);
  return {
    left: gridRect.left + padLeft + 2,
    top: scrollRect.top + offsetTop + padTop + 2,
    width: cellWidth - 4,
    height: cellWidth - 4
  };
}

// 临界阻尼弹簧：快速响应、逐渐减速，无过冲。采样关键帧兼容不支持 CSS linear() 的浏览器。
// 真弹簧：对阻尼振子做数值积分，采样成 CSS linear() 缓动。
// linear() 由合成器插值，所以不会像"采 41 帧再 linear 连接"那样一顿一顿。
function springCurve(opt) {
  // k=300 / c=28 → ζ≈0.81：约 1% 过冲，视觉收尾约 440ms，整体更像苹果的弹簧
  const stiffness = (opt && opt.stiffness) || 300;
  const damping = (opt && opt.damping) || 28;
  const mass = (opt && opt.mass) || 1;
  const dt = 1 / 480;
  const maxT = 1.4;
  const samples = 80;
  const xs = [];
  let x = 0, v = 0, t = 0, settledAt = maxT;
  for (let i = 0; i <= samples; i++) {
    const target = (maxT * i) / samples;
    while (t < target) {
      const a = (-stiffness * (x - 1) - damping * v) / mass;
      v += a * dt;
      x += v * dt;
      t += dt;
      if (Math.abs(x - 1) < 0.005 && Math.abs(v) < 0.05) { settledAt = Math.min(settledAt, t); }
    }
    xs.push(x);
  }
  // 末值归一化到 1（去掉数值残差），过冲保留（linear() 允许 >1）
  const last = xs[xs.length - 1] || 1;
  const stops = xs.map((value) => (value / last).toFixed(3));
  return {
    easing: 'linear(' + stops.join(', ') + ')',
    duration: Math.min(680, Math.max(460, Math.round(settledAt * 1000) + 120)),
  };
}

// 在封面飞行期间预解码目标首屏；不在动画中重建网格，也不拉取整个相册。
function preloadAlbumFaces(name, data, rect) {
  const scroll = document.getElementById('scrollarea');
  const grid = document.getElementById('grid');
  if (!rect || !scroll || !grid) return [];
  const gap = parseFloat(getComputedStyle(grid).columnGap) || 0;
  const cols = Math.max(1, Math.floor((grid.getBoundingClientRect().width + gap) / (rect.width + 4 + gap)));
  const rows = Math.ceil(scroll.getBoundingClientRect().height / (rect.height + 4 + gap)) + 1;
  const count = Math.min(96, cols * rows);
  const names = data.sort && Array.isArray(data.sort.faces) ? data.sort.faces : (data.faces || []);
  return names.slice(0, count).map(face => {
    const img = new Image();
    img.src = `/api/face/${encodeURIComponent(name)}/${encodeURIComponent(face)}?t=1`;
    img.decode().catch(() => {});
    return img;
  });
}

// 只等首屏照片，不能把几万张图的载入当作整页入场的前提。
async function preloadVisibleFaces(grid, scroll) {
  if (!grid || !scroll) return;
  const bottom = scroll.getBoundingClientRect().bottom;
  const pending = [];
  for (const img of grid.querySelectorAll('.face-item img')) {
    const rect = img.getBoundingClientRect();
    if (rect.top >= bottom) break;
    if (rect.bottom <= 0) continue;
    img.loading = 'eager';
    pending.push(img.decode().catch(() => {}));
    if (pending.length >= 96) break;
  }
  if (!pending.length) return;
  let timer;
  try {
    await Promise.race([
      Promise.all(pending),
      new Promise(resolve => { timer = setTimeout(resolve, 650); })
    ]);
  } finally { clearTimeout(timer); }
}

async function openGroupAnimated(name, card) {
  if (albumTransition) albumTransition.cancel();
  const image = card.querySelector('img');
  const coverName = card.dataset.cover || '';
  const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
  let flight = null, animation = null, gridReveal = null, heldGrid = null, warmedImages = [];
  let flightStartedAt = 0, flightPlannedMs = 0;
  const transition = {cancel(){
    if (albumTransition === transition) albumTransition = null;
    if (animation) animation.cancel();
    if (gridReveal) gridReveal.cancel();
    if (heldGrid) heldGrid.style.opacity = '';
    if (flight) flight.remove();
    warmedImages = [];
  }};
  albumTransition = transition;

  // 封面还没解码完就克隆 → 飞出去是个空白框
  if (image && !reduced) { try { await image.decode(); } catch (err) {} }
  if (albumTransition !== transition) return;

  if (!image || !image.complete || !image.naturalWidth || reduced) {
    try { await openGroup(name); }
    catch (err) { if (albumTransition === transition && err.name !== 'AbortError') flashStatus('打开相册失败：' + err.message); }
    finally { if (albumTransition === transition) albumTransition = null; }
    return;
  }

  const origin = image.getBoundingClientRect();
  // 记下"从哪张卡片进来的"，返回时把照片飞回同一位置（滚动位置也一起记）
  lastOpenCard = {
    name,
    index: (typeof groupCards !== 'undefined' && groupCards ? groupCards.indexOf(card) : -1),
    rect: {left: origin.left, top: origin.top, width: origin.width, height: origin.height},
    scrollTop: (document.getElementById('scrollarea') || {}).scrollTop || 0,
  };
  if (!origin.width || !origin.height) {
    try { await openGroup(name); }
    finally { if (albumTransition === transition) albumTransition = null; }
    return;
  }
  flight = image.cloneNode(false);
  flight.className = 'album-cover-flight';
  flight.removeAttribute('loading');
  flight.removeAttribute('id');
  flight.alt = '';
  flight.setAttribute('aria-hidden', 'true');
  Object.assign(flight.style, {left: origin.left+'px', top: origin.top+'px',
                               width: origin.width+'px', height: origin.height+'px'});
  document.body.appendChild(flight);

  const predicted = predictedFirstCellRect(name);

  // 同一条 300ms 弹簧曲线，远近相册使用一致的响应与收尾。
  let flightEnd = 'none';
  const transformFor = (rect) => {
    const dx = rect.left - origin.left;
    const dy = rect.top - origin.top;
    const sw = Math.max(0.01, rect.width / Math.max(1, origin.width));
    const sh = Math.max(0.01, rect.height / Math.max(1, origin.height));
    return `translate(${dx}px,${dy}px) scale(${sw},${sh})`;
  };
  const fly = (rect) => {
    if (!rect || !rect.width || !rect.height) return null;
    flightEnd = transformFor(rect);
    // 只给起点和终点两个关键帧，让合成器按贝塞尔曲线自己插值：
    // 之前采 41 帧再 linear 连接，每 7ms 一次的离散矩阵会让动画看着"一顿一顿"。
    // 真弹簧：缓动由数值积分得到的 linear() 提供，时长取弹簧收尾时间
    const curve = albumFlightTiming(origin, rect);
    flightPlannedMs = curve.duration;
    flightStartedAt = (typeof performance !== 'undefined' ? performance.now() : Date.now());
    animation = flight.animate(
      [{opacity: 1, transform: transformFor({
          left: origin.left, top: origin.top, width: origin.width, height: origin.height})},
       {opacity: 1, transform: flightEnd}],
      {duration: curve.duration, easing: curve.easing, fill: 'forwards'});
    return animation;
  };

  try {
    // 先等一帧把 flight 提到合成器图层（首帧不被丢），再决定怎么取目标位置
    await new Promise((resolve) => requestAnimationFrame(resolve));
    if (albumTransition !== transition || !flight.isConnected) return;
    const pendingData = fetchGroup(name).then(data => {
      if (albumTransition === transition) warmedImages = preloadAlbumFaces(name, data, predicted);
      return {data};
    }, error => ({error}));
    if (predicted) fly(predicted);            // 目录卡片和上一组网格都不等数据
    const result = await pendingData;
    if (albumTransition !== transition) return;
    if (result.error) throw result.error;
    // 大组排序、查重与窗口化 DOM 重建留到飞行结束后，避免占住动画帧。
    heldGrid = document.getElementById('grid');
    await openGroup(name, {data: result.data, holdGrid: true});
    if (currentGroup !== name || albumTransition !== transition) return;
    const scroll = document.getElementById('scrollarea');
    if (scroll) scroll.scrollTop = 0;
    const ready = preloadVisibleFaces(heldGrid, scroll);
    if (!predicted) {
      // 尚未得到网格宽度时，退回渲染后的实际坐标。
      const selector = coverName
        ? '#grid .face-item[title="' + coverName.replace(/"/g, '\\"') + '"] img'
        : '#grid .face-item img';
      let rect = await stableRect(selector);
      if (!rect && coverName) rect = await stableRect('#grid .face-item img');
      if (albumTransition !== transition) return;
      fly(rect);
      if (animation) { try { await animation.finished; } catch (err) {} }
    }
    await ready;
    if (albumTransition !== transition) return;
    if (flight && flight.isConnected && heldGrid) {
      // 真实网格已排版，渐隐时顺势校准几像素残差（窗口化、缩放、滚动条均适用）。
      const actual = await stableRect('#grid .face-item img', 4);
      if (albumTransition !== transition) return;
      const alignedEnd = actual ? transformFor(actual) : flightEnd;
      // 只做淡入，不做位移：位移交给上面那一条弹簧动画，避免"先停住再挪一下"的断裂感
      // 成熟做法（shared-element / hero 的通行时序）：
      // 目标视图在飞行尾段就开始淡入，落地后约 60ms 完成 —— 落地那一刻背景已接近 100%，
      // 视觉上不是"落地 → 再淡入"，而是"飞到一半，背景已经在后面就位"。
      const elapsed = Math.max(0,
        (typeof performance !== 'undefined' ? performance.now() : Date.now()) - flightStartedAt);
      const planned = flightPlannedMs || 560;
      const revealMs = Math.max(120, Math.round(planned - elapsed + 60));
      gridReveal = heldGrid.animate([{opacity: 0}, {opacity: 1}],
        {duration: revealMs, easing: 'linear', fill: 'forwards'});
      // 预测落点准确时（绝大多数情况）什么都不用补；
      // 真有偏差才接着当前位置补完，绝不从旧终点重新起步。
      if (alignedEnd !== flightEnd) {
        let current = null;
        try { current = getComputedStyle(flight).transform; } catch (err) {}
        animation = flight.animate(
          [{opacity: 1, transform: current && current !== 'none' ? current : flightEnd},
           {opacity: 1, transform: alignedEnd}],
          {duration: 160, easing: 'cubic-bezier(.4,0,.2,1)', fill: 'forwards'});
        try { await animation.finished; } catch (err) {}
      }
      if (animation) { try { await animation.finished; } catch (err) {} }
      if (albumTransition !== transition) return;   // 期间被取消/切走就别再收尾
      try { await gridReveal.finished; } catch (err) {}
    }
  }
  catch (err) { if (albumTransition === transition && err.name !== 'AbortError') flashStatus('打开相册失败：' + err.message); }
  finally {
    transition.cancel();
    if (albumTransition === transition) albumTransition = null;
  }
}

// ── 组内视图：全部脸图 ──
async function openGroup(name, opts) {
  const navigation = ++galleryNavigation;
  endHoverPreview();
  // 同一个组重新载入（删除/移动后刷新）时，先记下"现在视口第一张是哪张"，
  // 渲染完再按它复位——否则窗口化那一支会把滚动条重置到顶部，小群组那一支
  // 又只是"像素没变、内容变短"，两种表现都是图上说的瞬移/不动不一致。
  const reloading = currentGroup === name;
  const anchor = (opts && 'anchor' in opts) ? opts.anchor : (reloading ? gridAnchor() : null);
  currentGroup = name;
  selected.clear();
  lastClickIdx = -1;
  endHoverPreview();
  // opts.bust：老页面/中间层把 /api/group 缓存过时，用一次性参数强取（换排序后看不到变化）
  const data = (opts && opts.data) ? opts.data : (opts && opts.bust)
    ? await api(`/api/group/${encodeURIComponent(name)}?t=${Date.now()}`)
    : await fetchGroup(name);
  if(navigation !== galleryNavigation)return;
  sortState = data.sort ? Object.assign({}, data.sort, {group:name, stale:!!data.sort_stale}) : null;
  // 恢复的是上次的顺序：训练又写过 .train_loss.json 就提示一句，别把旧排名当新的
  if (sortState && sortState.stale) flashStatus('排序来自上次记录（训练有更新），点「排序」刷新');
  allFaces = data.faces || [];
  currentGroupDir = data.dir || '';
  if (sortState && sortState.group === name) {
    const _set = new Set(allFaces);
    const _ordered = sortState.faces.filter(f => _set.has(f));
    const _seen = new Set(_ordered);
    allFaces = _ordered.concat(allFaces.filter(f => !_seen.has(f)));
  }
  // 训练 loss 排序时，建 文件名→loss 映射（角标用）；metrics=收缩后评分，raw=原始均值，ns=采样次数
  let lossMap = null, lossNMap = null, lossRawMap = null, lossEmaMap = null;
  if (sortState && sortState.group === name && sortState.by === 'loss' && Array.isArray(sortState.metrics)) {
    lossMap = new Map();
    lossNMap = new Map();
    lossRawMap = new Map();
    lossEmaMap = new Map();
    sortState.faces.forEach((fn, i) => {
      if (fn == null) return;
      lossMap.set(fn, sortState.metrics[i]);
      if (Array.isArray(sortState.ns)) lossNMap.set(fn, sortState.ns[i]);
      if (Array.isArray(sortState.raw)) lossRawMap.set(fn, sortState.raw[i]);
      if (Array.isArray(sortState.ema)) lossEmaMap.set(fn, sortState.ema[i]);
    });
  }
  // 有查重结果（内存或落盘）→ 取回，并让同簇图片相邻显示
  let ddRes = null;
  if (dedupeResult && dedupeResult.group === name) ddRes = { groups: dedupeResult.clusters || [] };
  else {
    try {
      const st = await api('/api/dedupe-status');
      if (st && st.result && !st.result.error && st.result.group === name) ddRes = st.result;
    } catch (err) { }
  }
  const clusterNo = {};
  if (ddRes) {
    dedupeResult = { group: name, red: new Set(), clusters: ddRes.groups || [] };
    for (const g of dedupeResult.clusters) for (const d of g.dupes) dedupeResult.red.add(d);
    dedupeResult.clusters.forEach((g, ci) => {
      if (g.keep) clusterNo[g.keep] = [ci + 1, true];
      for (const d of g.dupes) clusterNo[d] = [ci + 1, false];
    });
    const inCluster = new Set(Object.keys(clusterNo));
    const ordered = [];
    for (const g of dedupeResult.clusters) for (const n of [g.keep, ...g.dupes]) if (inCluster.has(n) && !ordered.includes(n)) ordered.push(n);
    allFaces = ordered.concat(allFaces.filter(f => !inCluster.has(f)));
  }
  if(navigation !== galleryNavigation)return;
  document.getElementById('btn-back').style.display = 'flex';
  document.getElementById('title').textContent = name === '.' ? '（根目录）' : name;
  const grid = document.getElementById('grid');
  if (opts && opts.holdGrid) grid.style.opacity = '0';
  grid.className = 'faces';
  grid.innerHTML = '';
  const sentinel = document.getElementById('grid-sentinel');
  const wantDedupe = !!(dedupeResult && dedupeResult.group === currentGroup);
  const wantRef = !!(refResult && refResult.group === currentGroup);
    // 唯一的"把某个格子指向某张脸"入口：复用与新建都走这里，避免字段漏同步
  const updateFaceEl = (el, f, i) => {
    el.dataset.idx = i;
    el.dataset.name = f;
    el.title = f;
    el.classList.remove('dupe', 'mismatch', 'selected');
    el.innerHTML = (clusterNo[f]
      ? `<span class="cnum${clusterNo[f][1] ? ' keep' : ''}">${clusterNo[f][0]}</span>`
      : '') + `<img src="/api/face/${encodeURIComponent(name)}/${encodeURIComponent(f)}?t=1" loading="lazy">`;
    if (lossMap && lossMap.has(f)) {
      const _v = lossMap.get(f);
      if (typeof _v === 'number' && _v >= 0) {
        const _n = lossNMap ? lossNMap.get(f) : null;
        const _raw = lossRawMap ? lossRawMap.get(f) : null;
        const _em = lossEmaMap ? lossEmaMap.get(f) : null;
        const _b = document.createElement('span');
        _b.className = 'loss-badge light';
        _b.textContent = _v.toFixed(3) + (typeof _n === 'number' ? '·' + _n : '');
        _b.title = (typeof _raw === 'number' ? `历史均值 m=${_raw}\n` : '') +
          (typeof _em === 'number' ? `近期均值 ema=${_em}\n` : '') +
          (typeof _n === 'number' ? `采样次数 n=${_n}\n` : '') + `收缩评分=${_v}`;
        el.appendChild(_b);
        const _im = el.querySelector('img');
        if (_im) {
          const _do = () => sampleBadgeContrast(_im, _b);
          if (_im.complete && _im.naturalWidth) _do();
          else _im.addEventListener('load', _do, { once: true });
        }
      }
    }
    if (wantDedupe && dedupeResult.red.has(f)) el.classList.add('dupe');
    if (wantRef && refResult.mismatch.has(f)) el.classList.add('mismatch');
    if (selected.has(i)) el.classList.add('selected');
    if (lmShow || maskShow) lmObserver.observe(el);
  };

  const makeFaceEl = (f, i) => {
    const el = document.createElement('div');
    el.className = 'face-item';
    updateFaceEl(el, f, i);
    bindFaceEvents(el, name);
    return el;
  };
  const BATCH = 240;
  // 大群组走窗口化渲染：总高度由 cols/rowH 算出来、不随渲染变化，
  // 所以「滚到底部再加载」不会把滚动条和内容一起顶上去；DOM 也只留视口附近几百张。
  stopGridWindow();
  if (allFaces.length > GRID_WINDOW_THRESHOLD) {
    startGridWindow({ grid, sentinel, makeFaceEl, updateFaceEl, groupName: name });
  } else {
    let rendered = 0;
    const renderBatch = () => {
      const end = Math.min(rendered + BATCH, allFaces.length);
      const frag = document.createDocumentFragment();
      for (let i = rendered; i < end; i++) frag.appendChild(makeFaceEl(allFaces[i], i));
      grid.appendChild(frag);
      rendered = end;
      if (sentinel) sentinel.style.display = rendered < allFaces.length ? 'block' : 'none';
      if (rendered >= allFaces.length && gridObs) { gridObs.disconnect(); gridObs = null; }
    };
    renderBatch();
    if (anchor && allFaces.length) {
      // 非窗口化网格也分批渲染：锚点若在第 240 张之后，先补到那一批再复位滚动。
      const found = allFaces.indexOf(anchor.name);
      const anchorIndex = found >= 0 ? found : Math.min(anchor.index, allFaces.length - 1);
      while (rendered <= anchorIndex && rendered < allFaces.length) renderBatch();
    }
    if (gridObs) { gridObs.disconnect(); gridObs = null; }
    gridObs = new IntersectionObserver((ents) => {
      if (ents.some((x) => x.isIntersecting)) renderBatch();
    }, { root: document.getElementById('scrollarea'), rootMargin: '600px 0px' });
    if (sentinel) gridObs.observe(sentinel);
  }
  initSlider();
  // 删除/移动后的重新载入：把视口钉回原来那张图，画面不跳
  if (anchor) restoreGridAnchor(anchor);
  refreshGroupsSilently();
  updateSelUI();
  maybeResumeRefcheck();
}

/*__FACE_WINDOW__*/
// 窗口几何唯一实现（纯函数，单测直接切出去跑）。
// padTop/padBottom 把没渲染的行也撑出高度，因此总高度恒为 rows*rowH。
function faceWindow(o) {
  const cols = Math.max(1, o.cols | 0);
  const total = Math.max(0, o.total | 0);
  const rowH = Math.max(1, o.rowH || 1);
  const rows = Math.ceil(total / cols);
  const totalH = rows * rowH;
  if (!total) return { rows: 0, totalH: 0, firstRow: 0, lastRow: 0, firstIndex: 0, lastIndex: 0, padTop: 0, padBottom: 0, topIndex: 0 };
  const viewRows = Math.max(1, Math.ceil((o.clientH || 0) / rowH));
  const topRow = Math.min(rows - 1, Math.max(0, Math.floor((o.scrollTop || 0) / rowH)));
  const buffer = Math.max(0, o.bufferRows | 0);
  const firstRow = Math.max(0, topRow - buffer);
  const lastRow = Math.min(rows, topRow + viewRows + buffer);
  return {
    rows, totalH,
    firstRow, lastRow,
    firstIndex: firstRow * cols,
    lastIndex: Math.min(total, lastRow * cols),
    padTop: firstRow * rowH,
    padBottom: (rows - lastRow) * rowH,
    topIndex: topRow * cols
  };
}

// 把「某个下标 + 行内偏移」换算成 scrollTop。
// 删除之后用它把视口第一张可见的图钉在原位：前面的图一张都不许动。
function anchorScrollTop(index, cols, rowH, offset) {
  const c = Math.max(1, cols | 0);
  const i = Math.max(0, index | 0);
  const h = Math.max(1, rowH || 1);
  return Math.floor(i / c) * h + Math.max(0, offset || 0);
}
/*__FACE_WINDOW_END__*/

// ── 删除/移动后保持视口不跳 ────────────────────────────────────────────
// 记「第一张可见的图」而不是滚动像素：删除会改变前面的张数，像素值不再是同一个位置。
function gridAnchor() {
  const scroll = document.getElementById('scrollarea');
  const grid = document.getElementById('grid');
  if (!scroll || !grid || !grid.children.length) return null;
  const top = scroll.getBoundingClientRect().top;
  for (const el of grid.querySelectorAll('.face-item')) {
    const rect = el.getBoundingClientRect();
    if (rect.bottom <= top + 1) continue;          // 完全滚出视口上方
    const index = Number(el.dataset.idx);
    const name = allFaces[index];
    if (name === undefined) return null;
    return { name: name, index: index, offset: Math.max(0, top - rect.top) };
  }
  return null;
}

function restoreGridAnchor(anchor) {
  if (!anchor) return;
  // 按文件名找回新下标：删掉的图在它后面时，前面的图坐标一动不动。
  let index = allFaces.indexOf(anchor.name);
  if (index < 0) index = Math.min(anchor.index, allFaces.length - 1);  // 锚点自己被删：留在原地附近
  if (index < 0) return;
  const scroll = document.getElementById('scrollarea');
  const win = gridWin;
  if (win) {
    scroll.scrollTop = anchorScrollTop(index, win.cols, win.rowH, anchor.offset);
    paintGridWindow(win, true);
    return;
  }
  const el = document.querySelector('#grid .face-item[data-idx="' + index + '"]');
  if (!el) return;
  // 让这张图的顶边落回"比视口顶高 offset"的位置：向上要多大就滚多少
  scroll.scrollTop += el.getBoundingClientRect().top - scroll.getBoundingClientRect().top + anchor.offset;
}

// ── 删除动画：被删的渐隐，后面的图补位 ──────────────────────────────────
// 两段同时跑（180ms 淡出 / 220ms 补位），且都只动 transform/opacity，不碰布局。
function deleteLayer() {
  let layer = document.getElementById('delete-layer');
  if (!layer) {
    layer = document.createElement('div');
    layer.id = 'delete-layer';
    document.body.appendChild(layer);
  }
  return layer;
}

function animateDeleteGap(names) {
  const grid = document.getElementById('grid');
  const scroll = document.getElementById('scrollarea');
  if (!grid || !scroll) return false;
  const win = gridWin;
  const doomed = new Set(names);
  const anchor = gridAnchor();
  const reduced = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);

  // 先留快照：位置都是"改之前"的
  const snapshot = [];
  for (const el of grid.querySelectorAll('.face-item')) {
    const name = allFaces[Number(el.dataset.idx)];
    if (name) snapshot.push({ el: el, name: name, rect: el.getBoundingClientRect() });
  }

  // 1) 被删的那几张：克隆到浮层原地淡出（元素本身马上要被替换掉）
  if (!reduced) {
    const layer = deleteLayer();
    for (const item of snapshot) {
      if (!doomed.has(item.name)) continue;
      const ghost = item.el.cloneNode(true);
      ghost.classList.add('delete-ghost');
      ghost.removeAttribute('data-idx');
      ghost.style.left = item.rect.left + 'px';
      ghost.style.top = item.rect.top + 'px';
      ghost.style.width = item.rect.width + 'px';
      ghost.style.height = item.rect.height + 'px';
      layer.appendChild(ghost);
      const done = ghost.animate(
        [{ opacity: 1, transform: 'none' }, { opacity: 0, transform: 'scale(.92)' }],
        { duration: 180, easing: 'ease-out', fill: 'forwards' });
      if (done && done.finished) done.finished.catch(() => {}).then(() => ghost.remove());
      else ghost.remove();
    }
  }

  // 2) 数据先改（不重进 openGroup，否则整屏重建就看不见动画了）
  allFaces = allFaces.filter((name) => !doomed.has(name));
  selected.clear();
  lastClickIdx = -1;                     // Shift 连选的锚点也失效了，别让下一次 Shift 选到错的区间
  if (win) win.total = allFaces.length;

  // 3) 重建 DOM，视口仍然钉在"原来第一张可见的图"
  if (win) {
    let index = anchor ? allFaces.indexOf(anchor.name) : -1;
    if (index < 0) index = Math.min(anchor ? anchor.index : 0, allFaces.length - 1);
    if (index < 0) index = 0;
    scroll.scrollTop = anchorScrollTop(index, win.cols, win.rowH, anchor ? anchor.offset : 0);
    paintGridWindow(win, true);
  } else {
    for (const item of snapshot) if (doomed.has(item.name)) item.el.remove();
    Array.from(grid.querySelectorAll('.face-item')).forEach((el, i) => { el.dataset.idx = String(i); });
    const index = anchor ? allFaces.indexOf(anchor.name) : -1;
    const target = index >= 0 ? grid.querySelector('.face-item[data-idx="' + index + '"]') : null;
    if (target) {
      scroll.scrollTop += target.getBoundingClientRect().top - scroll.getBoundingClientRect().top
        + (anchor ? anchor.offset : 0);
    }
  }
  updateSelUI();

  // 4) 活下来的图：从旧位置滑到新位置（FLIP），后方的图就"补位"上来了
  if (reduced) return true;
  const after = new Map();
  for (const el of grid.querySelectorAll('.face-item')) {
    const name = allFaces[Number(el.dataset.idx)];
    if (name) after.set(name, el);
  }
  for (const item of snapshot) {
    if (doomed.has(item.name)) continue;
    const el = after.get(item.name);
    if (!el) continue;                       // 已经滚出窗口
    const now = el.getBoundingClientRect();
    const dx = item.rect.left - now.left;
    const dy = item.rect.top - now.top;
    if (!dx && !dy) continue;
    el.animate([{ transform: 'translate(' + dx + 'px,' + dy + 'px)' }, { transform: 'none' }],
      { duration: 220, easing: 'cubic-bezier(.2,.8,.2,1)' });
  }
  return true;
}

function stopGridWindow() {
  const win = gridWin;
  if (!win) return;
  gridWin = null;
  win.scroll.removeEventListener('scroll', win.onScroll);
  if (win.ro) win.ro.disconnect();
  if (win.raf) cancelAnimationFrame(win.raf);
  win.grid.style.paddingTop = '';
  win.grid.style.paddingBottom = '';
  win.grid.replaceChildren();
  const sentinel = document.getElementById('grid-sentinel');
  if (sentinel) sentinel.style.display = 'none';
}

function measureGridWindow(win) {
  const grid = win.grid;
  const cs = getComputedStyle(grid);
  let cols = (cs.gridTemplateColumns || '').split(' ').filter(Boolean).length;
  const gap = parseFloat(cs.rowGap) || 0;
  let rowH = 0;
  const probe = grid.querySelector('.face-item');
  if (probe) rowH = probe.getBoundingClientRect().height + gap;
  if (!cols || !rowH) {
    // 还没渲染过任何一张：拿第一张当尺子量一次，再把量尺撤掉
    const first = win.makeFaceEl(allFaces[0], 0);
    grid.replaceChildren(first);
    const cs2 = getComputedStyle(grid);
    cols = (cs2.gridTemplateColumns || '').split(' ').filter(Boolean).length || 1;
    rowH = first.getBoundingClientRect().height + (parseFloat(cs2.rowGap) || 0);
    grid.replaceChildren();
  }
  win.cols = Math.max(1, cols);
  win.rowH = Math.max(1, rowH);
}

function paintGridWindow(win, force) {
  if (gridWin !== win) return;
  const box = faceWindow({
    scrollTop: win.scroll.scrollTop, clientH: win.scroll.clientHeight,
    cols: win.cols, rowH: win.rowH, total: win.total, bufferRows: GRID_WINDOW_BUFFER
  });
  if (!force && box.firstRow === win.firstRow && box.lastRow === win.lastRow) return;
  win.firstRow = box.firstRow;
  win.lastRow = box.lastRow;
  // 池化：只维护"可视区需要的格子数"，索引变了的才更新内容（不销毁重建）
  const wanted = Math.max(0, box.lastIndex - box.firstIndex);
  const gridEl = win.grid;
  while (gridEl.children.length > wanted) gridEl.lastElementChild.remove();
  while (gridEl.children.length < wanted) {
    const el = document.createElement('div');
    el.className = 'face-item';
    gridEl.appendChild(el);
    bindFaceEvents(el, win.groupName || name);
    if (lmShow || maskShow) lmObserver.observe(el);
  }
  for (let k = 0; k < wanted; k++) {
    const idx = box.firstIndex + k;
    const el = gridEl.children[k];
    // 只比较 idx 不够：删除/排序后 allFaces 整体错位，idx 还是 0..N，
    // 但每个位置对应的图变了 —— 必须连名字一起比，否则删完还显示旧图。
    if (el.dataset.idx !== String(idx) || el.dataset.name !== allFaces[idx]) {
      win.updateFaceEl(el, allFaces[idx], idx);
    }
  }
  gridEl.style.paddingTop = box.padTop + 'px';
  gridEl.style.paddingBottom = box.padBottom + 'px';
}

// 尺寸档位/窗口宽度变了之后，按「第一张可见的图」复位，而不是按像素复位，
// 否则换一次档位就等于跳到另一个位置。
function reflowGridWindow(keepIndex) {
  const win = gridWin;
  if (!win) return;
  const box = faceWindow({ scrollTop: win.scroll.scrollTop, clientH: win.scroll.clientHeight,
    cols: win.cols, rowH: win.rowH, total: win.total, bufferRows: 0 });
  const index = keepIndex == null ? box.topIndex : keepIndex;
  measureGridWindow(win);
  win.scroll.scrollTop = Math.floor(index / win.cols) * win.rowH;
  paintGridWindow(win, true);
}

function startGridWindow(host) {
  const grid = host.grid;
  const scroll = document.getElementById('scrollarea');
  if (host.sentinel) host.sentinel.style.display = 'none';
  grid.replaceChildren();
  grid.style.paddingTop = '0px';
  grid.style.paddingBottom = '0px';
  const win = {
    grid, scroll, makeFaceEl: host.makeFaceEl, updateFaceEl: host.updateFaceEl,
    groupName: host.groupName || '',
    total: allFaces.length,
    cols: 1, rowH: 1, firstRow: -1, lastRow: -1, raf: 0, ro: null, onScroll: null
  };
  win.onScroll = () => {
    if (win.raf) return;
    win.raf = requestAnimationFrame(() => {
      win.raf = 0;
      if (gridWin !== win) return;
      // 拖动滚动条时行跨度很大：先只记下位置，等手停下来再画一次，
      // 避免每帧都 replaceChildren（那会让滚动条一顿一顿、很难控制）。
      const box = faceWindow({scrollTop: win.scroll.scrollTop, clientH: win.scroll.clientHeight,
        cols: win.cols, rowH: win.rowH, total: win.total, bufferRows: GRID_WINDOW_BUFFER});
      const jump = win.firstRow < 0 ? 0 : Math.abs(box.firstRow - win.firstRow);
      if (jump > 40) {
        clearTimeout(win.idle);
        win.idle = setTimeout(() => { if (gridWin === win) paintGridWindow(win, false); }, 90);
        return;
      }
      paintGridWindow(win, false);
    });
  };
  scroll.addEventListener('scroll', win.onScroll, { passive: true });
  win.ro = new ResizeObserver(() => {
    if (gridWin !== win) return;
    if (win.scroll.clientHeight && win.rowH > 1) reflowGridWindow();
  });
  win.ro.observe(scroll);
  gridWin = win;
  measureGridWindow(win);
  scroll.scrollTop = 0;
  paintGridWindow(win, true);
}

function initSlider() {
  const zc = document.getElementById('zoomctl');
  const sl = document.getElementById('size-slider');
  zc.style.display = 'flex';
  if (sliderGroup === currentGroup) return;
  sliderGroup = currentGroup;
  document.documentElement.style.removeProperty('--fs');
  requestAnimationFrame(() => {
    const first = document.querySelector('.face-item');
    if (first) {
      const w = Math.round(first.getBoundingClientRect().width);
      sl.value = nearestSizeIdx(w);
    }
    // --fs 复位会改变格子尺寸：窗口化渲染必须重新量一次几何（刚进组，落回第一行）
    if (gridWin) reflowGridWindow(0);
  });
}

function nearestSizeIdx(w) {
  let best = 0, bd = Infinity;
  HP_SIZES.forEach((s, i) => { const d = Math.abs(s - w); if (d < bd) { bd = d; best = i; } });
  return best;
}

function applySize(idx) {
  document.documentElement.style.setProperty('--fs', HP_SIZES[idx] + 'px');
  if (gridWin) reflowGridWindow();   // 换档后按「原来第一张可见图」复位，不按像素复位
}

function stepSize(d) {
  const sl = document.getElementById('size-slider');
  sl.value = Math.max(0, Math.min(HP_SIZES.length - 1, Number(sl.value) + d));
  applySize(sl.value);
}

function resetAutoSize() {
  document.documentElement.style.removeProperty('--fs');
  if (gridWin) reflowGridWindow();
}

let selectMode = false;
let sliderGroup = null;
function setSelectMode(on) {
  selectMode = on;
  const b = document.getElementById('btn-selectmode');
  if (b) b.classList.toggle('active', on);
}
function toggleSelectMode() { setSelectMode(!selectMode); }

// 点击一律按"元素当前的 data-idx"取下标，不能捕获创建时的 i：
// 删除图片后是就地更新（animateDeleteGap 会重排 data-idx），捕获的 i 会变成旧值，
// 于是点 A 却选中了 A 右边那张（偏差 = 它前面删掉的数量）。
function bindFaceEvents(el, groupName) {
  // 只绑一次；脸名从 dataset.name 读，元素复用到别的图上时指向当前图
  el.addEventListener('click', (e) => faceClick(e, Number(el.dataset.idx)));
  el.addEventListener('dblclick', () => openLightbox(el.querySelector('img'),
    `/api/face/${encodeURIComponent(groupName)}/${encodeURIComponent(el.dataset.name || '')}`));
  el.addEventListener('contextmenu', (e) => {
    ensureContextSelection(el);
    showCtxMenu(e, groupName, el.dataset.name || '');
  });
}

// 拖框多选：框到的图按"原本选中的取消、原本没选的选上"处理（Finder 语义）。
let marqueeState = null;
let suppressMarqueeClick = false;

function initMarquee() {
  const grid = document.getElementById('grid');
  const scroll = document.getElementById('scrollarea');
  if (!grid || !scroll) return;
  const syncSelection = () => grid.querySelectorAll('.face-item').forEach((el) => {
    el.classList.toggle('selected', selected.has(Number(el.dataset.idx)));
  });

  scroll.addEventListener('pointerdown', (e) => {
    if (e.button !== 0 || e.pointerType !== 'mouse' || !currentGroup) return;
    // 图片上也能起框；先不阻止默认事件，让未达到拖动阈值的单击照常触发。
    if (e.target.closest('button, input, a, .group-card')) return;
    const lightbox = document.getElementById('lightbox');
    if (lightbox && lightbox.style.display === 'block') return;
    marqueeState = { pointerId: e.pointerId, box: null, x0: e.clientX, y0: e.clientY,
                     marks: new Set(), moved: false };
  });

  document.addEventListener('pointermove', (e) => {
    if (!marqueeState || e.pointerId !== marqueeState.pointerId) return;
    const { x0, y0 } = marqueeState;
    const left = Math.min(x0, e.clientX), top = Math.min(y0, e.clientY);
    const width = Math.abs(e.clientX - x0), height = Math.abs(e.clientY - y0);
    if (!marqueeState.moved && Math.hypot(width, height) >= 5) {
      marqueeState.moved = true;
      const box = document.createElement('div');
      box.className = 'marquee';
      document.body.appendChild(box);
      marqueeState.box = box;
    }
    if (!marqueeState.moved) return;
    e.preventDefault();
    Object.assign(marqueeState.box.style, { left: left + 'px', top: top + 'px',
                                            width: width + 'px', height: height + 'px' });
    const hit = new Set();
    grid.querySelectorAll('.face-item').forEach((el) => {
      const r = el.getBoundingClientRect();
      const overlap = r.left < left + width && r.right > left && r.top < top + height && r.bottom > top;
      const idx = Number(el.dataset.idx);
      el.classList.toggle('selected', selected.has(idx) !== overlap);
      if (overlap) hit.add(idx);
    });
    marqueeState.marks = hit;
  }, { passive: false });

  document.addEventListener('pointerup', (e) => {
    if (!marqueeState || e.pointerId !== marqueeState.pointerId) return;
    const { box, marks, moved } = marqueeState;
    marqueeState = null;
    if (box) box.remove();
    if (!moved) return;                              // 单击仍由 faceClick 处理
    suppressMarqueeClick = true;
    setTimeout(() => { suppressMarqueeClick = false; }, 0);
    marks.forEach((idx) => {
      if (selected.has(idx)) selected.delete(idx);   // 框到已选中 → 反选
      else selected.add(idx);                        // 框到未选中 → 选上
    });
    lastClickIdx = -1;
    syncSelection();
    updateSelUI();
  });

  // pointerup 后浏览器还会发 click；拖框时吞掉这一次，避免把框选结果改成单选。
  document.addEventListener('click', (e) => {
    if (!suppressMarqueeClick) return;
    suppressMarqueeClick = false;
    e.preventDefault();
    e.stopImmediatePropagation();
  }, true);

  document.addEventListener('pointercancel', (e) => {
    if (!marqueeState || e.pointerId !== marqueeState.pointerId) return;
    if (marqueeState.box) marqueeState.box.remove();
    marqueeState = null;
    syncSelection();
  });

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && marqueeState) {
      if (marqueeState.box) marqueeState.box.remove();
      marqueeState = null;
      syncSelection();
      e.stopImmediatePropagation();
    }
  });
}

// 首次进入页面时绑定（脚本在 body 末尾，DOM 已就绪）
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initMarquee);
else initMarquee();

function faceClick(e, idx) {
  e.stopPropagation();
  const el = e.currentTarget;
  if (physKeys.shift && lastClickIdx >= 0) {
    // Shift 范围选
    const a = Math.min(lastClickIdx, idx), b = Math.max(lastClickIdx, idx);
    for (let i = a; i <= b; i++) selected.add(i);
  } else if (physKeys.ctrl || physKeys.meta) {
    // Ctrl 切换
    if (selected.has(idx)) selected.delete(idx); else selected.add(idx);
    lastClickIdx = idx;
  } else if (selectMode) {
    // Select 模式：单击切换，累积多选
    if (selected.has(idx)) selected.delete(idx); else selected.add(idx);
    lastClickIdx = idx;
  } else {
    // 单击 = 单选切换
    if (selected.has(idx) && selected.size === 1) { selected.delete(idx); }
    else { selected.clear(); selected.add(idx); }
    lastClickIdx = idx;
  }
  // 同步 DOM
  document.querySelectorAll('.face-item').forEach(el2 => {
    el2.classList.toggle('selected', selected.has(Number(el2.dataset.idx)));
  });
  updateSelUI();
}

function updateSelUI() {
  const n = selected.size;
  const sc = document.getElementById('sel-count');
  if (currentGroup) {
    sc.textContent = n > 0 ? `已选 ${n}/${allFaces.length} 张` : '';
    sc.style.display = n > 0 ? 'block' : 'none';
  } else if (groupSel.size > 0) {
    sc.textContent = `已选 ${groupSel.size} 组 → 将并入 ${mainClusterName() || '主簇'}`;
    sc.style.display = 'block';
  } else {
    sc.textContent = '';
    sc.style.display = 'none';
  }
  // 统一工具条：所有按钮常显，按情境置灰（内外视图完全一致）
  const anySel = currentGroup ? n > 0 : groupSel.size > 0;
  for (const id of ['btn-merge', 'btn-newfolder', 'btn-del']) {
    const b = document.getElementById(id);
    if (b) b.classList.toggle('dim', !anySel);
  }
  const bmRoot = document.getElementById('btn-merge');
  if (bmRoot && currentGroup === '.') {
    bmRoot.classList.add('dim');
    bmRoot.setAttribute('data-tip', '直审：无需合并主簇');
  }
  const blm = document.getElementById('btn-landmarks');
  if (blm) blm.classList.toggle('dim', !currentGroup);
  const bsm = document.getElementById('btn-selectmode');
  if (bsm) bsm.classList.remove('dim');
  const bdd = document.getElementById('btn-dedupe');
  if (bdd) {
    const hasRed = !!(dedupeResult && dedupeResult.group === currentGroup && dedupeResult.red.size > 0);
    bdd.dataset.mode = hasRed ? 'move' : 'find';
    bdd.classList.toggle('dim', !hasRed && !currentGroup);
    bdd.setAttribute('data-tip', hasRed ? `把 ${dedupeResult.red.size} 张标红重复图移到 repeated/` : '查重');
    const icF = document.getElementById('dd-icon-find');
    const icM = document.getElementById('dd-icon-move');
    if (icF) icF.style.display = hasRed ? 'none' : 'block';
    if (icM) icM.style.display = hasRed ? 'block' : 'none';
  }
  const brc = document.getElementById('btn-refcheck'); if (!brc) return;
  if (brc) {
    const hasMm = !!(refResult && refResult.group === currentGroup && refResult.mismatch.size > 0);
    brc.dataset.mode = hasMm ? 'move' : 'find';
    brc.classList.toggle('dim', !currentGroup);
    brc.setAttribute('data-tip', hasMm ? `把 ${refResult.mismatch.size} 张不匹配脸移到 mismatch/` : '指定人脸检测（先选中 1 张参考脸）');
    const rF = document.getElementById('rc-icon-find');
    const rM = document.getElementById('rc-icon-move');
    if (rF) rF.style.display = hasMm ? 'none' : 'block';
    if (rM) rM.style.display = hasMm ? 'block' : 'none';
  }
  const bsort = document.getElementById('btn-sort');
  if (bsort) {
    const sact = !!(sortState && sortState.group === currentGroup);
    bsort.classList.toggle('active', sact);
    bsort.classList.toggle('dim', !currentGroup);
    const label = {blur:'模糊度（最糊在前）', hist:'直方图相似度（最离群在前）', loss:'训练 loss（最难的在前）', refcheck:'参考脸相似度（最像在前）'};
    bsort.setAttribute('data-tip', !sact ? '排序'
      : (sortState.stale ? '排序已过期（训练有更新）· 点击重排' : '排序：' + (label[sortState.by] || '已排序')));
  }
}

function ctxMergeMain() { if (currentGroup === '.') return; if (currentGroup) return mergeSelected(); return mergeGroups(); }
function ctxNewFolder() { if (currentGroup) return moveFacesToNew(); return groupsToNew(); }
function ctxDeleteSel() { if (currentGroup) return deleteSelected(); return trashGroups(); }

async function mergeSelected() {
  if (!currentGroup || selected.size === 0) return;
  if (mainClusterName() === currentGroup) return;
  const group = currentGroup;
  const names = Array.from(selected).map(i => allFaces[i]);
  const target = mainClusterName() || 'faceid_group_000';
  if (!await showConfirm(`将 ${names.length} 张从 ${group} 合并到 ${target}/ ？`)) return;
  const r = await api('/api/move-faces', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ group: group, faces: names, target: target })
  });
  finishFaceMove(group, target, names, r);
}

async function deleteSelected() {
  if (!currentGroup || selected.size === 0) return;
  const names = Array.from(selected).map(i => allFaces[i]);
  const r = await api('/api/delete', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ group: currentGroup, faces: names })
  });
  if (r.deleted === undefined) return;
  console.log(`删除 ${r.deleted} 张`);
  // 全部删成功就本地做动画（渐隐 + 后方补位），不整屏重建；
  // 只删掉一部分（后端有个别失败）才整组刷新，免得本地列表和磁盘不一致。
  if (r.deleted === names.length) {
    animateDeleteGap(names);
    invalidateCaches([currentGroup]);
  } else {
    if (r.deleted > 0) invalidateCaches([currentGroup]);
    openGroup(currentGroup);
  }
  if (r.deleted > 0) refreshGroupsSilently();
}

// 一次性的封面飞行：从 fromRect 飞到 toRect，结束后自清理
function runCoverFlight(img, fromRect, toRect) {
  const clone = img.cloneNode(false);
  clone.className = 'album-cover-flight';
  clone.removeAttribute('loading');
  clone.removeAttribute('id');
  clone.alt = '';
  clone.setAttribute('aria-hidden', 'true');
  Object.assign(clone.style, {
    left:fromRect.left + 'px', top:fromRect.top + 'px',
    width:fromRect.width + 'px', height:fromRect.height + 'px'});
  document.body.appendChild(clone);
  const dx = toRect.left - fromRect.left;
  const dy = toRect.top - fromRect.top;
  const sx = Math.max(0.01, toRect.width / Math.max(1, fromRect.width));
  const sy = Math.max(0.01, toRect.height / Math.max(1, fromRect.height));
  const curve = albumFlightTiming(fromRect, toRect);
  const animation = clone.animate(
    [{transform:'translate(0px,0px) scale(1,1)', opacity:1},
     {transform:'translate(' + dx + 'px,' + dy + 'px) scale(' + sx + ',' + sy + ')', opacity:1}],
    {duration:curve.duration, easing:curve.easing, fill:'forwards'});
  const done = () => clone.remove();
  animation.finished.then(done, done);
  return animation;
}

// 返回目录：把相册里第一张照片飞回进来的那张卡片，再显示目录
async function closeGroupAnimated() {
  if (!currentGroup) return;
  const name = currentGroup;
  const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const img = document.querySelector('#grid .face-item img');
  const saved = lastOpenCard && lastOpenCard.name === name ? lastOpenCard : null;
  if (reduced || !img || !saved) { await loadGroups(); return; }
  const fromRect = img.getBoundingClientRect();
  if (!fromRect.width || !fromRect.height) { await loadGroups(); return; }
  // 先克隆（loadGroups 会重建 #grid），再切换视图
  const clone = img.cloneNode(false);
  clone.className = 'album-cover-flight';
  clone.removeAttribute('loading');
  clone.removeAttribute('id');
  clone.alt = '';
  clone.setAttribute('aria-hidden', 'true');
  Object.assign(clone.style, {
    left:fromRect.left + 'px', top:fromRect.top + 'px',
    width:fromRect.width + 'px', height:fromRect.height + 'px'});
  document.body.appendChild(clone);
  await loadGroups();
  const scroll = document.getElementById('scrollarea');
  if (scroll && saved.scrollTop) scroll.scrollTop = saved.scrollTop;
  // 目录网格同样淡入：与打开时的 160ms 一致，不再"照片还在飞、背景已经硬切出来"
  const groupsGrid = document.getElementById('grid');
  if (groupsGrid && groupsGrid.animate) {
    groupsGrid.animate([{opacity: 0}, {opacity: 1}],
      {duration: 160, easing: 'linear', fill: 'forwards'});
  }
  await new Promise((resolve) => requestAnimationFrame(resolve));
  const cards = document.querySelectorAll('#grid .group-card');
  const target = cards[saved.index] || null;
  const toRect = target ? target.getBoundingClientRect() : saved.rect;
  const dx = toRect.left - fromRect.left;
  const dy = toRect.top - fromRect.top;
  const sx = Math.max(0.01, toRect.width / Math.max(1, fromRect.width));
  const sy = Math.max(0.01, toRect.height / Math.max(1, fromRect.height));
  const curve = springCurve();
  const animation = clone.animate(
    [{transform:'translate(0px,0px) scale(1,1)', opacity:1},
     {transform:'translate(' + dx + 'px,' + dy + 'px) scale(' + sx + ',' + sy + ')', opacity:1}],
    {duration:curve.duration, easing:curve.easing, fill:'forwards'});
  const done = () => clone.remove();
  animation.finished.then(done, done);
}

function goBack() {
  if (currentGroup) closeGroupAnimated();
}

document.addEventListener('keydown', (e) => {
  if (modalOpen) return;
  if (currentGroup && (e.ctrlKey || e.metaKey) && (e.key === 'a' || e.key === 'A')) {
    e.preventDefault();
    selected.clear();
    for (let i = 0; i < allFaces.length; i++) selected.add(i);
    document.querySelectorAll('.face-item').forEach(el => el.classList.add('selected'));
    updateSelUI();
    return;
  }
  if (currentGroup && (e.ctrlKey || e.metaKey) && (e.key === 'i' || e.key === 'I')) {
    e.preventDefault();
    const inv = new Set();
    for (let i = 0; i < allFaces.length; i++) if (!selected.has(i)) inv.add(i);
    selected.clear();
    inv.forEach(i => selected.add(i));
    document.querySelectorAll('.face-item').forEach(el => el.classList.toggle('selected', selected.has(Number(el.dataset.idx))));
    updateSelUI();
    return;
  }
  if (e.key === 'Escape') { if (document.getElementById('lightbox').style.display === 'block') { closeLightbox(); return; } hideCtxMenu(); selected.clear(); updateSelUI(); document.querySelectorAll('.face-item.selected').forEach(el => el.classList.remove('selected')); groupSel.clear(); lastGroup = null; document.querySelectorAll('.group-card.gsel').forEach(el => el.classList.remove('gsel')); updateGroupSelUI(); endHoverPreview(); }
  if (e.key === 'Backspace' && currentGroup) goBack();
  if (e.key === 'Delete' && selected.size > 0 && currentGroup) { e.preventDefault(); deleteSelected(); }
});

document.addEventListener('keydown', (e) => {
  if (e.key === 'Shift') physKeys.shift = true;
  else if (e.key === 'Control') physKeys.ctrl = true;
  else if (e.key === 'Meta') physKeys.meta = true;
});
document.addEventListener('keyup', (e) => {
  if (e.key === 'Shift') physKeys.shift = false;
  else if (e.key === 'Control') physKeys.ctrl = false;
  else if (e.key === 'Meta') physKeys.meta = false;
});
window.addEventListener('blur', () => { physKeys.shift = physKeys.ctrl = physKeys.meta = false; });

let lbFromRect = null;

function openLightbox(thumbEl, bigSrc) {
  const lb = document.getElementById('lightbox');
  const im = document.getElementById('lb-img');
  lbFromRect = thumbEl.getBoundingClientRect();
  im.src = bigSrc;
  lb.style.display = 'block';
  lb.style.opacity = '0';
  const go = () => {
    const tr = im.getBoundingClientRect();
    if (!tr.width || !tr.height) return;
    const sx = lbFromRect.width / tr.width, sy = lbFromRect.height / tr.height;
    const s0 = Math.max(sx, sy) * 0.97;
    const dx = (lbFromRect.left + lbFromRect.width / 2) - (tr.left + tr.width / 2);
    const dy = (lbFromRect.top + lbFromRect.height / 2) - (tr.top + tr.height / 2);
    im.style.transition = 'none';
    im.style.transform = `translate(calc(-50% + ${dx}px), calc(-50% + ${dy}px)) scale(${s0})`;
    void im.offsetHeight;
    lb.style.opacity = '1';
    im.style.transition = 'transform .34s cubic-bezier(.2,.75,.3,1.1)';
    im.style.transform = 'translate(-50%,-50%) scale(1.015)';
    setTimeout(() => {
      im.style.transition = 'transform .18s cubic-bezier(.3,.7,.4,1)';
      im.style.transform = 'translate(-50%,-50%) scale(1)';
    }, 350);
  };
  if (im.complete && im.naturalWidth) go(); else im.onload = go;
}

function closeLightbox() {
  const lb = document.getElementById('lightbox');
  const im = document.getElementById('lb-img');
  lb.style.opacity = '0';
  const tr = im.getBoundingClientRect();
  if (lbFromRect && tr.width && tr.height) {
    const sx = lbFromRect.width / tr.width, sy = lbFromRect.height / tr.height;
    const s = Math.max(sx, sy);
    const dx = (lbFromRect.left + lbFromRect.width / 2) - (tr.left + tr.width / 2);
    const dy = (lbFromRect.top + lbFromRect.height / 2) - (tr.top + tr.height / 2);
    im.style.transition = 'transform .2s cubic-bezier(.4,.6,.4,1)';
    im.style.transform = `translate(calc(-50% + ${dx}px), calc(-50% + ${dy}px)) scale(${s})`;
  }
  setTimeout(() => { lb.style.display = 'none'; im.style.transform = 'translate(-50%,-50%)'; }, 210);
}

// 目标文件夹白名单：只允许「新建的/重命名的」文件夹（自动簇与流程目录不可作目标）
function curatedFolders() {
  return (allGroups || []).filter(g => isClusterCandidate(g) && !/^faceid_group_[0-9]+$/i.test(g.name));
}

function escapeCtxText(value) {
  return String(value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

async function revealContextFace() {
  const c = window._ctx;
  if (!c) return;
  try {
    const result = await api('/api/reveal', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(c)
    });
    if (!result.ok) flashStatus('无法在文件夹中显示：' + (result.error || '打开失败'));
  } catch (err) {
    flashStatus('无法在文件夹中显示：' + err.message);
  }
}

// 把当前这张图丢给遮罩编辑器（MaskProcessor 8000）：?open=<组目录>&file=<文件名>。
// 编辑器那边会先打开这个目录、再跳到这张图（MaskProcessor/ui/js/app.js 读这两个参数）。
function openInMaskEditor() {
  const c = window._ctx;
  if (!c) return;
  const base = ((shellLinks && shellLinks.mask) || 'http://127.0.0.1:8000/').replace(/[/]+$/, '');
  const dir = currentGroupDir || '';
  if (!dir) { flashStatus('拿不到这个组的绝对路径，先刷新一下相册'); return; }
  const url = base + '/?open=' + encodeURIComponent(dir) + '&file=' + encodeURIComponent(c.face);
  window.open(url, '_blank', 'noopener');
}

// 右键也要有选框：点未选中的图 → 单选它；点已选中的保持多选不变（和左键单击同一套视觉）
function ensureContextSelection(el) {
  const idx = Number(el.dataset.idx);
  if (!Number.isFinite(idx) || !allFaces[idx]) return;
  if (selected.has(idx)) { lastClickIdx = idx; return; }
  selected.clear();
  selected.add(idx);
  lastClickIdx = idx;
  document.querySelectorAll('.face-item').forEach(el2 => {
    el2.classList.toggle('selected', selected.has(Number(el2.dataset.idx)));
  });
  updateSelUI();
}

function showCtxMenu(e, group, face) {
  e.preventDefault();
  e.stopPropagation();
  window._ctx = { group, face };
  const mc = mainClusterName();
  const mainItem = (mc && mc !== group)
    ? `<div class="ctx-item" data-act="move-main"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:merge" aria-hidden="true"><path d="m8 6 4-4 4 4" /> <path d="M12 2v10.3a4 4 0 0 1-1.172 2.872L4 22" /> <path d="m20 22-5-5" /></svg><span>移动到主簇</span></div>`
    : '';
  const subs = curatedFolders();
  const subHtml = subs.length
    ? subs.map(g => `<div class="ctx-item ctx-child" data-target="${escapeCtxText(g.name)}" title="${escapeCtxText(g.name)}"><span>${escapeCtxText(g.name)}</span></div>`).join('')
    : '<div class="ctx-empty">先用 ＋ 新建文件夹</div>';
  openCtxMenu(e.clientX, e.clientY, `
    ${mainItem}
    <div class="ctx-item" data-act="reveal"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:folder-open" aria-hidden="true"><path d="m6 14 1.5-2.9A2 2 0 0 1 9.24 10H20a2 2 0 0 1 1.94 2.5l-1.54 6a2 2 0 0 1-1.95 1.5H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H18a2 2 0 0 1 2 2v2" /></svg><span>在文件夹中显示</span></div>
    <div class="ctx-item" data-act="mask-edit"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:scan-face" aria-hidden="true"><path d="M3 7V5a2 2 0 0 1 2-2h2" /><path d="M17 3h2a2 2 0 0 1 2 2v2" /><path d="M21 17v2a2 2 0 0 1-2 2h-2" /><path d="M7 21H5a2 2 0 0 1-2-2v-2" /><path d="M8 14s1.5 2 4 2 4-2 4-2" /><path d="M9 9h.01" /><path d="M15 9h.01" /></svg><span>在遮罩编辑器打开</span></div>
    <div class="ctx-section-title"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:folder-input" aria-hidden="true"><path d="M2 9V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H20a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-1" /> <path d="M2 13h10" /> <path d="m9 16 3-3-3-3" /></svg><span>移动到文件夹</span></div>
    ${subHtml}
    <div class="ctx-item danger" data-act="del"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:trash-2" aria-hidden="true"><path d="M10 11v6" /> <path d="M14 11v6" /> <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6" /> <path d="M3 6h18" /> <path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" /></svg><span>删除</span></div>
  `);
}

function contextGroupSources(target) {
  const names = window._ctxGroups || [window._ctxGroup];
  return Array.from(new Set(names)).filter(n => n && n !== target && n !== '.' && !n.includes(':'));
}

function showGroupCtx(e, name) {
  e.preventDefault();
  e.stopPropagation();
  // 右击已选项保留多选；右击未选项则把操作范围切到该项。
  if (!groupSel.has(name)) {
    groupSel.clear();
    groupSel.add(name);
    groupCards.forEach(g => g.el.classList.toggle('gsel', groupSel.has(g.name)));
    updateGroupSelUI();
  }
  window._ctxGroup = name;
  window._ctxGroups = Array.from(groupSel);
  const mc = mainClusterName();
  const mainItem = (mc && contextGroupSources(mc).length)
    ? `<div class="ctx-item" data-act="merge-main"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:merge" aria-hidden="true"><path d="m8 6 4-4 4 4" /> <path d="M12 2v10.3a4 4 0 0 1-1.172 2.872L4 22" /> <path d="m20 22-5-5" /></svg><span>合并到主簇</span></div>`
    : '';
  const subs = curatedFolders().filter(g => contextGroupSources(g.name).length);
  const subHtml = subs.length
    ? subs.map(g => `<div class="ctx-item ctx-child" data-gtarget="${escapeCtxText(g.name)}" title="${escapeCtxText(g.name)}"><span>${escapeCtxText(g.name)}</span></div>`).join('')
    : '<div class="ctx-empty">先用「移到新文件夹」建目标夹</div>';
  openCtxMenu(e.clientX, e.clientY, `
    ${mainItem}
    <div class="ctx-section-title"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:folder-input" aria-hidden="true"><path d="M2 9V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H20a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-1" /> <path d="M2 13h10" /> <path d="m9 16 3-3-3-3" /></svg><span>合并到文件夹</span></div>
    ${subHtml}
    <div class="ctx-item" data-act="rename"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:pencil" aria-hidden="true"><path d="M21.174 6.812a1 1 0 0 0-3.986-3.987L3.842 16.174a2 2 0 0 0-.5.83l-1.321 4.352a.5.5 0 0 0 .623.622l4.353-1.32a2 2 0 0 0 .83-.497z" /> <path d="m15 5 4 4" /></svg><span>重命名</span></div>
    <div class="ctx-item danger" data-act="del-group"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:trash-2" aria-hidden="true"><path d="M10 11v6" /> <path d="M14 11v6" /> <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6" /> <path d="M3 6h18" /> <path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" /></svg><span>删除文件夹</span></div>
  `);
}

function openCtxMenu(x, y, html) {
  const m = document.getElementById('ctxmenu');
  m.innerHTML = html;
  m.style.display = 'block';
  const mw = m.offsetWidth, mh = m.offsetHeight;
  if (x + mw > innerWidth - 6) x = Math.max(6, innerWidth - mw - 6);
  if (y + mh > innerHeight - 6) y = Math.max(6, innerHeight - mh - 6);
  m.style.left = x + 'px'; m.style.top = y + 'px';
}

function invalidateCaches(groups) {
  for (const g of groups) { delete hpCache[g]; groupPrefetch.delete(g); }
  if (groups.length) api('/api/invalidate', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ groups }) });
}

async function doMoveFaces(target) {
  const c = window._ctx;
  if (!c) return;
  const names = selected.size ? Array.from(selected).map(i => allFaces[i]) : [c.face];
  const r = await api('/api/move-faces', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ group: c.group, faces: names, target: target })
  });
  finishFaceMove(c.group, target, names, r);
}

function finishFaceMove(group, target, names, result) {
  const moved = result && result.moved;
  if (!Number.isInteger(moved) || moved <= 0) {
    flashStatus('移动失败: ' + (result && result.error || '没有图片被移动'));
    return;
  }
  invalidateCaches([group, target]);
  refreshGroupsSilently();
  if (group !== currentGroup) return; // 等待接口期间用户可能已切换相册
  if (moved === names.length && animateDeleteGap(names)) return;
  // 部分成功时不知道具体哪几张已移动，只能从磁盘重新读取。
  selected.clear();
  openGroup(group);
}

async function deleteGroupAction() {
  const name = window._ctxGroup;
  if (!name) return;
  const info = (allGroups.find(g => g.name === name) || {}).count || 0;
  if (!await showConfirm(`永久删除文件夹「${name}」及其中 ${info} 张图？（不可恢复）`)) return;
  const r = await api('/api/delete-groups', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ groups: [name] })
  });
  if (r.deleted !== undefined) { invalidateCaches([name]); loadGroups(); refreshShellDirs(); }
}

async function renameGroupAction() {
  const name = window._ctxGroup;
  if (!name || name.includes(':')) return;
  const nn = await showPrompt(`重命名「${name}」为：`, name);
  if (!nn || nn === name) return;
  const r = await api('/api/rename-group', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ group: name, new: nn })
  });
  if (r.ok) loadGroups();
  else flashStatus(`重命名失败: ${r.error || ''}`);
}

function hideCtxMenu() { document.getElementById('ctxmenu').style.display = 'none'; }

let lmShow = false;
let maskShow = false;
const lmCache = {};
const maskCache = {};
const lmObserver = new IntersectionObserver((ents) => {
  for (const en of ents) {
    if (!en.isIntersecting) continue;
    lmObserver.unobserve(en.target);
    drawLandmarks(en.target);
  }
}, { rootMargin: '300px' });

function loadOverlayImage(src) {
  return new Promise((resolve) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => resolve(null);
    img.src = src;
  });
}

// 连续多张都没有遮罩时提示一次：这批图可能压根没内嵌 xseg mask（不是功能坏了）
let maskMissStreak = 0;
async function maskDataUrl(fileName) {
  const key = currentGroup + '/' + fileName;
  if (maskCache[key] !== undefined) return maskCache[key];
  let value = null;
  try {
    const r = await api(`/api/mask?g=${encodeURIComponent(currentGroup)}&f=${encodeURIComponent(fileName)}`);
    value = (r && r.ok && r.mask) ? 'data:image/png;base64,' + r.mask : null;
  } catch (err) {
    value = null;
  }
  maskCache[key] = value;
  if (value) maskMissStreak = 0;
  else if (maskMissStreak >= 0 && ++maskMissStreak === 8) {
    flashStatus('这些图没有内嵌 xseg 遮罩；需要的话右键「在遮罩编辑器打开」做一份');
  }
  return value;
}

// 遮罩用强调色染一层再半透明盖在缩略图上（红色留给标记点，不撞色）
async function paintMask(el, ctx, W, H, fileName) {
  const url = await maskDataUrl(fileName);
  if (!url) return;
  const src = await loadOverlayImage(url);
  if (!src || !src.naturalWidth) return;
  const tint = document.createElement('canvas');
  tint.width = W; tint.height = H;
  const tctx = tint.getContext('2d');
  tctx.drawImage(src, 0, 0, W, H);
  tctx.globalCompositeOperation = 'source-in';
  tctx.fillStyle = CSSV('--accent');
  tctx.fillRect(0, 0, W, H);
  ctx.save();
  ctx.globalAlpha = 0.45;
  ctx.drawImage(tint, 0, 0);
  ctx.restore();
}

async function drawLandmarks(el) {
  const idx = Number(el.dataset.idx);
  const f = allFaces[idx];
  if (!f) return;
  const ckey = currentGroup + '/' + f;
  const img = el.querySelector('img');
  if (!img) return;
  if (!img.naturalWidth) { img.addEventListener('load', () => drawLandmarks(el), { once: true }); return; }
  const W = el.clientWidth, H = el.clientHeight;
  if (!W || !H) return;
  let cv = el.querySelector('canvas.lm-cv');
  if (!cv) { cv = document.createElement('canvas'); cv.className = 'lm-cv'; el.appendChild(cv); }
  cv.width = W; cv.height = H;
  const ctx = cv.getContext('2d');
  ctx.clearRect(0, 0, W, H);
  if (maskShow) await paintMask(el, ctx, W, H, f);
  if (!lmShow) return;
  let lms = lmCache[ckey];
  if (lms === undefined) {
    try {
      const r = await api(`/api/landmarks?g=${encodeURIComponent(currentGroup)}&f=${encodeURIComponent(f)}`);
      lms = lmCache[ckey] = (r.ok && r.landmarks && r.landmarks.length) ? { pts: r.landmarks, w: r.w, h: r.h } : null;
    } catch (err) { lms = lmCache[ckey] = null; }
  }
  if (!lms) return;
  const sx = W / lms.w, sy = H / lms.h;
  const r = Math.max(1.4, W * 0.014);
  ctx.fillStyle = CSSV('--error');
  for (const pt of lms.pts) {
    ctx.beginPath();
    ctx.arc(pt[0] * sx, pt[1] * sy, r, 0, 6.2832);
    ctx.fill();
  }
}

function repaintOverlays() {
  if (!currentGroup) return;
  if (!lmShow && !maskShow) {
    document.querySelectorAll('canvas.lm-cv').forEach(c => c.remove());
    return;
  }
  document.querySelectorAll('.face-item').forEach(el => lmObserver.observe(el));
}

function toggleLandmarks() {
  lmShow = !lmShow;
  document.getElementById('btn-landmarks').classList.toggle('active', lmShow);
  document.getElementById('btn-landmarks').setAttribute('aria-pressed', String(lmShow));
  if (!currentGroup) return;
  repaintOverlays();
}

function toggleMasks() {
  maskShow = !maskShow;
  const btn = document.getElementById('btn-mask');
  btn.classList.toggle('active', maskShow);
  btn.setAttribute('aria-pressed', String(maskShow));
  if (!currentGroup) return;
  repaintOverlays();
}

let modalOpen = false;
let modalHideTimer = null;

function showConfirm(text) {
  return new Promise((resolve) => {
    clearTimeout(modalHideTimer);
    const mask = document.getElementById('modal-mask');
    const card = document.getElementById('modal-card');
    const inp = document.getElementById('modal-input');
    inp.style.display = 'none';
    const bar = document.getElementById('modal-progress');
    if (bar) bar.remove();
    document.getElementById('modal-btns').style.display = 'flex';
    document.getElementById('modal-text').textContent = text;
    modalOpen = true;
    mask.style.display = 'flex';
    void mask.offsetHeight;
    mask.style.opacity = '1';
    card.style.transform = 'scale(1)';
    const close = (val) => {
      mask.style.opacity = '0';
      card.style.transform = 'scale(.95)';
      clearTimeout(modalHideTimer);
      modalHideTimer = setTimeout(() => { mask.style.display = 'none'; }, 160);
      document.getElementById('modal-ok').onclick = null;
      document.getElementById('modal-cancel').onclick = null;
      mask.onclick = null;
      document.removeEventListener('keydown', onKey);
      modalOpen = false;
      resolve(val);
    };
    const onKey = (e) => { if (e.key === 'Escape') close(false); else if (e.key === 'Enter') close(true); };
    document.getElementById('modal-ok').onclick = () => close(true);
    document.getElementById('modal-cancel').onclick = () => close(false);
    mask.onclick = (e) => { if (e.target === mask) close(false); };
    document.addEventListener('keydown', onKey);
    document.getElementById('modal-ok').focus();
  });
}

function showPrompt(text, defval = '') {
  return new Promise((resolve) => {
    clearTimeout(modalHideTimer);
    const mask = document.getElementById('modal-mask');
    const card = document.getElementById('modal-card');
    const inp = document.getElementById('modal-input');
    const bar = document.getElementById('modal-progress');
    if (bar) bar.remove();
    document.getElementById('modal-btns').style.display = 'flex';
    document.getElementById('modal-text').textContent = text;
    inp.style.display = 'block';
    inp.value = defval;
    modalOpen = true;
    mask.style.display = 'flex';
    void mask.offsetHeight;
    mask.style.opacity = '1';
    card.style.transform = 'scale(1)';
    const close = (val) => {
      mask.style.opacity = '0';
      card.style.transform = 'scale(.95)';
      clearTimeout(modalHideTimer);
      modalHideTimer = setTimeout(() => { mask.style.display = 'none'; inp.style.display = 'none'; }, 160);
      document.getElementById('modal-ok').onclick = null;
      document.getElementById('modal-cancel').onclick = null;
      mask.onclick = null;
      document.removeEventListener('keydown', onKey);
      modalOpen = false;
      resolve(val);
    };
    const submit = () => { const v = inp.value.trim(); if (v) close(v); };
    const onKey = (e) => { if (e.key === 'Escape') close(null); else if (e.key === 'Enter') submit(); };
    document.getElementById('modal-ok').onclick = submit;
    document.getElementById('modal-cancel').onclick = () => close(null);
    mask.onclick = (e) => { if (e.target === mask) close(null); };
    document.addEventListener('keydown', onKey);
    inp.focus();
    inp.select();
  });
}

let dedupeResult = null;

function showProgressModal(text, onCancel) {
  clearTimeout(modalHideTimer);
  const mask = document.getElementById('modal-mask');
  const card = document.getElementById('modal-card');
  const inp = document.getElementById('modal-input');
  inp.style.display = 'none';
  // 长任务（排序）给一个「取消」：只显示取消按钮，确认按钮藏起来
  const btns = document.getElementById('modal-btns');
  const cancel = document.getElementById('modal-cancel');
  const ok = document.getElementById('modal-ok');
  if (onCancel) {
    cancel.onclick = () => { onCancel(); };
    cancel.style.display = '';
    ok.style.display = 'none';
    btns.style.display = 'flex';
  } else {
    btns.style.display = 'none';
    cancel.onclick = null;
    ok.style.display = '';
  }
  document.getElementById('modal-text').textContent = text;
  let bar = document.getElementById('modal-progress');
  if (!bar) {
    bar = document.createElement('div');
    bar.innerHTML = '<div id="modal-progress-fill"></div>';
    bar.id = 'modal-progress';
    document.getElementById('modal-text').after(bar);
  }
  bar.firstChild.style.width = '0%';
  modalOpen = true;
  mask.style.display = 'flex';
  void mask.offsetHeight;
  mask.style.opacity = '1';
  card.style.transform = 'scale(1)';
}

function updateProgressModal(text, pct) {
  document.getElementById('modal-text').textContent = text;
  const fill = document.getElementById('modal-progress-fill');
  if (fill) fill.style.width = Math.max(0, Math.min(100, pct)) + '%';
}

function hideProgressModal() {
  const mask = document.getElementById('modal-mask');
  const card = document.getElementById('modal-card');
  mask.style.opacity = '0';
  card.style.transform = 'scale(.95)';
  clearTimeout(modalHideTimer);
  modalHideTimer = setTimeout(() => {
    mask.style.display = 'none';
    const bar = document.getElementById('modal-progress');
    if (bar) bar.remove();
    const cancel = document.getElementById('modal-cancel');
    if (cancel) { cancel.onclick = null; cancel.style.display = ''; }
    const ok = document.getElementById('modal-ok');
    if (ok) ok.style.display = '';
    document.getElementById('modal-btns').style.display = 'flex';
  }, 160);
  modalOpen = false;
}

async function startDedupe() {
  if (!currentGroup) return;
  if (!await showConfirm(`在「${currentGroup}」内查重（感知哈希相似度 ≥ 0.98）？`)) return;
  const r0 = await api('/api/dedupe', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ group: currentGroup })
  });
  if (!r0.ok) { await showConfirm(r0.error === 'busy' ? '查重已在进行中' : '查重启动失败'); return; }
  showProgressModal('查重中…');
  let sawRunning = false, polls = 0;
  const timer = setInterval(async () => {
    let st;
    try { st = await api('/api/dedupe-status'); } catch (err) { return; }
    polls++;
    if (st.running) {
      sawRunning = true;
      const label = st.phase === 'hashing' ? '计算哈希' : '两两比对';
      updateProgressModal(`${label} ${st.done}/${st.total}`, st.total ? st.done / st.total * 100 : 0);
      return;
    }
    if (!sawRunning && !st.result && polls < 6) return;  // 启动竞态：再等几拍
    clearInterval(timer);
    hideProgressModal();
    if (!st.result || st.result.error) { await showConfirm('查重失败: ' + (st.result && st.result.error || '未知')); return; }
    applyDedupeResult(st.result);
    await openGroup(currentGroup);
    await showConfirm(`检出 ${st.result.dupe_groups} 组重复 / ${st.result.dupes_total} 张重复图，已按簇相邻排列并红框标出（簇内第一张保留）`);
  }, 500);
}

function applyDedupeResult(res) {
  dedupeResult = { group: currentGroup, red: new Set(), clusters: res.groups || [] };
  for (const g of res.groups) for (const d of g.dupes) dedupeResult.red.add(d);
  document.querySelectorAll('.face-item').forEach(el => {
    const f = allFaces[Number(el.dataset.idx)];
    el.classList.toggle('dupe', dedupeResult.red.has(f));
  });
  updateSelUI();
}

async function moveMarkedDupes() {
  if (!dedupeResult || dedupeResult.group !== currentGroup || dedupeResult.red.size === 0) return;
  const names = Array.from(dedupeResult.red);
  if (!await showConfirm(`把 ${names.length} 张标红重复图移到 repeated/ ？`)) return;
  const r = await api('/api/move-faces', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ group: currentGroup, faces: names })
  });
  if (r.moved !== undefined) {
    dedupeResult = null;
    try { await api('/api/dedupe-clear', { method: 'POST' }); } catch (err) { }
    invalidateCaches([currentGroup, 'repeated']);
    openGroup(currentGroup);
  }
}

let sortState = null;  // {group, by, faces, metrics}

// loss 角标和文件夹标题共用局部亮度采样与黑白文字判定。
const _badgeCanvas = document.createElement('canvas');
_badgeCanvas.width = 32; _badgeCanvas.height = 32;
function sampleImageContrast(img, label, rightSide) {
  try {
    const ctx = _badgeCanvas.getContext('2d', { willReadFrequently: true });
    const nw = img.naturalWidth, nh = img.naturalHeight;
    if (!nw || !nh) return;
    // loss 取右下，文件夹名取左下；都只看文字实际覆盖的图像区域。
    const sw = Math.max(1, Math.floor(nw * (rightSide ? 0.42 : 0.88)));
    const sh = Math.max(1, Math.floor(nh * (rightSide ? 0.20 : 0.28)));
    ctx.clearRect(0, 0, 32, 16);
    ctx.drawImage(img, rightSide ? nw - sw : 0, nh - sh, sw, sh, 0, 0, 32, 16);
    const d = ctx.getImageData(0, 0, 32, 16).data;
    let total = 0;
    for (let i = 0; i < d.length; i += 4) {
      const r = d[i] / 255, g = d[i + 1] / 255, b = d[i + 2] / 255;
      const lin = (c) => (c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4));
      total += 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
    }
    const L = total / (d.length / 4);
    // WCAG 对比度：白字 vs 深度字，深字要明显更优才切换（避免肤色/中灰上发脏）
    const whiteC = 1.05 / (L + 0.05);
    const blackC = (L + 0.05) / 0.05;
    const useDark = blackC > whiteC * 1.25;
    label.classList.toggle('dark', useDark);
    label.classList.toggle('light', !useDark);
  } catch (err) { /* 解码失败保持默认白字 */ }
}
function sampleBadgeContrast(img, badge) { sampleImageContrast(img, badge, true); }
let refResult = null;  // {group, mismatch:Set}
let refPollTimer = null;

function showSortMenu(e) {
  if (!currentGroup) { flashStatus('先进一个组'); return; }
  e.preventDefault();
  e.stopPropagation();
  const m = document.getElementById('ctxmenu');
  const cur = (sortState && sortState.group === currentGroup) ? sortState.by : 'default';
  const item = (k, label) => `<div class="ctx-item${cur === k ? ' active' : ''}" data-sort="${k}"><span>${label}</span></div>`;
  m.innerHTML = item('default', '默认顺序') + item('blur', '模糊度 ↑ 最糊在前') + item('hist', '直方图相似度 ↑ 最离群在前')
    + item('refcheck', '参考脸相似度 ↓ 最像在前（选中1张=该脸；不选=全夹质心）')
    + `<div class="ctx-item" data-sort="loss"><span>训练 loss ↓ 最大在前（按采样次数加权）</span></div>`;
  m.style.display = 'block';
  const w = m.offsetWidth, hgt = m.offsetHeight;
  let x = e.clientX, y = e.clientY;
  if (x + w > innerWidth - 8) x = innerWidth - w - 8;
  if (y + hgt > innerHeight - 8) y = innerHeight - hgt - 8;
  m.style.left = Math.max(8, x) + 'px';
  m.style.top = Math.max(8, y) + 'px';
  const hide = (ev) => { if (!m.contains(ev.target)) { m.style.display = 'none'; document.removeEventListener('mousedown', hide); } };
  setTimeout(() => document.addEventListener('mousedown', hide), 0);
}

async function applySort(by, setKey) {
  if (!currentGroup) return;
  if (by === 'default') {
    const cleared = await api('/api/sort-view', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({group:currentGroup})});
    if(cleared.error){flashStatus('保存默认顺序失败：'+cleared.error);return;}
    sortState = null;
    await openGroup(currentGroup);
    flashStatus('已恢复默认顺序');
    return;
  }
  const g = currentGroup;
  let refName = '';
  if (by === 'refcheck') {
    if (selected && selected.size === 1) {
      refName = allFaces[Array.from(selected)[0]];
    } else if (selected && selected.size > 1) {
      flashStatus('参考脸只能选 1 张（不选 = 用全夹质心）'); return;
    }
  }
  let chosenSet = setKey || null;
  let setInfo = '';
  if (by === 'loss') {
    const ls = await api(`/api/loss-sets?group=${encodeURIComponent(g)}`);
    const sets = (ls && ls.sets) || [];
    if (!sets.length) { flashStatus('该目录还没有训练 loss 记录（起训练后会自动生成 .train_loss.json）'); return; }
    // 一律取最新那份 set（list_sets 已按 updated 降序），不再弹选择框：
    // 多份 set 只在换模型/换 dst 时短暂出现，旧的对日常挑图没有用处。
    if (!chosenSet) chosenSet = sets[0].set;
    const _pick = sets.find(x => x.set === chosenSet) || sets[0];
    setInfo = ` · ${_pick.set} · iter ${_pick.iter || '?'} · n中位 ${_pick.n_median || 0}`;
    flashStatus('正在按训练 loss 排序…');
  } else {
    flashStatus(by === 'blur' ? '正在按模糊度排序…'
      : (by === 'refcheck' ? '正在按参考脸相似度排序…' : '正在按直方图相似度排序…'));
  }
  // 三种排序（模糊度 / 直方图 / loss）统一用进度弹窗：带进度条和「取消」，
  // 和查重/人脸比对那套是同一个组件，不再只有一行转瞬即逝的 flashStatus。
  const sortLabel = by === 'loss' ? '正在按训练 loss 排序…'
    : (by === 'refcheck' ? '正在按参考脸相似度排序…'
      : (by === 'blur' ? '正在按模糊度排序…' : '正在按直方图相似度排序…'));
  showProgressModal(sortLabel, () => {
    api('/api/sort-cancel', { method: 'POST' }).catch(() => {});
  });
  try {
    const r = await api('/api/sort', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ group: g, by: by, set: chosenSet, ref: refName, model: 'r50' }) });
    if (r && r.error) { flashStatus('排序失败：' + r.error); return; }
    if (r && r.running) {
      let misses = 0;
      while (true) {
        await new Promise(res => setTimeout(res, 600));
        if (currentGroup !== g) return;            // 排序期间用户已离开该组（后台仍在算，回来就有）
        let st = null;
        // 单次轮询失败不算失败：长排序里偶发断连很正常，之前这里一抛异常整段就静默结束，
        // 屏幕上停在"排序中… 80%"，结果明明算完也看不到。
        try { st = await api('/api/sort-status'); } catch (err) { st = null; }
        if (!st) {
          if (++misses > 20) {
            flashStatus('排序还在后台跑，但状态读不到了（连不上后端）；过一会儿重开这个组就能看到结果');
            return;
          }
          continue;
        }
        misses = 0;
        if (st.running) {
          const total = st.total || 0;
          const pct = total ? st.done / total * 100 : 0;
          updateProgressModal(total
            ? `排序中… ${Math.round(pct)}%（${st.done}/${total}）`
            : '正在读取训练 loss…', pct);
          continue;
        }
        if (st.error) {
          flashStatus(st.error === '已取消' ? '已取消排序' : '排序失败：' + st.error);
          return;
        }
        break;
      }
    }
  } finally {
    hideProgressModal();
  }
  // 顺序不靠轮询响应带回来：48k 张的 faces/metrics 太大，一次响应写到一半被掐断就全丢了。
  // 重开一次组，从 /api/group/<组> 读已经落盘的排序（那里本来就有 sort）。
  // anchor:null = 排序后回到顶部看结果（删除才需要"钉住视口"，排序不该钉）。
  await openGroup(g, {anchor: null});
  // 换排序后如果拿回来的还是上一次的 by，说明这次 GET 命中了缓存：带一次性参数再取一次
  if (sortState && sortState.group === g && sortState.by !== by) {
    await openGroup(g, {anchor: null, bust: true});
  }
  if (!sortState || sortState.group !== g || !sortState.faces || !sortState.faces.length) {
    flashStatus('排序没有结果（后台可能仍在算）；过一会儿点「排序」或重开这个组再看');
    return;
  }
  const total_n = sortState.faces.length;
  if (by === 'loss') {
    let _m = '';
    const _merge = sortState.merge;
    if (_merge && _merge.merged_sets > 1 && Array.isArray(_merge.weights)) {
      _m = ' · 合并 ' + _merge.merged_sets + ' 份 set（' +
        _merge.weights.map(x => x[1].toFixed(2)).join('/') + '，τ=' + _merge.tau_days + '天）';
    }
    flashStatus('已按训练 loss 排序（采样次数分层 + 收缩，共 ' + total_n + ' 张' + setInfo + _m + '；角标=评分·采样次数）');
  }
  else if (by === 'blur') flashStatus('已按模糊度排序（最糊在前，共 ' + total_n + ' 张）');
  else if (by === 'refcheck') flashStatus('已按参考脸相似度排序（最像在前，共 ' + total_n + ' 张）');
  else flashStatus('已按直方图相似度排序（最离群在前）');
}

async function refcheckOrMoveMarked() {
  const brc = document.getElementById('btn-refcheck'); if (!brc) return;
  if (!currentGroup) { flashStatus('先进一个组，选中一张图作参考'); return; }
  if (brc && brc.dataset.mode === 'move') {
    const names = Array.from(refResult.mismatch);
    if (!await showConfirm(`把 ${names.length} 张不匹配的脸移到 mismatch/ ？`)) return;
    const r = await api('/api/move-faces', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ group: currentGroup, faces: names, target: 'mismatch' })
    });
    if (r.moved !== undefined) {
      refResult = null;
      await api('/api/refcheck-clear', { method: 'POST' });
      invalidateCaches([currentGroup, 'mismatch']);
      flashStatus(`已移走 ${r.moved} 张到 mismatch/`);
      openGroup(currentGroup);
    }
    return;
  }
  if (selected.size !== 1) { flashStatus('先选中恰好 1 张图作为参考脸'); return; }
  const ref = allFaces[Array.from(selected)[0]];
  if (!await showConfirm(`用「${ref}」作为参考脸，检测组内不匹配的脸？`)) return;
  const r0 = await api('/api/refcheck', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ group: currentGroup, ref: ref }) });
  if (!r0.ok) { flashStatus(r0.error === 'busy' ? '检测已在进行中…' : '启动失败: ' + (r0.error || '')); return; }
  showProgressModal('人脸比对中…');
  pollRefcheck();
}

function pollRefcheck() {
  if (refPollTimer) { clearInterval(refPollTimer); refPollTimer = null; }
  let idleTicks = 0;
  refPollTimer = setInterval(async () => {
    let st;
    try { st = await api('/api/refcheck-status'); } catch (e) { return; }
    if (st.running) { idleTicks = 0; updateProgressModal(`比对 ${st.done}/${st.total}`, st.total ? st.done / st.total * 100 : 0); return; }
    if (!st.result) {
      idleTicks++;
      if (idleTicks < 20) return;
      clearInterval(refPollTimer); refPollTimer = null;
      hideProgressModal();
      await showConfirm('检测失败：服务长时间未返回结果，请重试或看服务日志');
      return;
    }
    clearInterval(refPollTimer); refPollTimer = null;
    hideProgressModal();
    if (st.result.error) { await showConfirm('检测失败: ' + st.result.error); return; }
    applyRefResult(st.result);
    await showConfirm(`检出 ${st.result.mismatch.length} 张不匹配 / ${st.result.matched} 张匹配（阈值 ${st.result.threshold}）。再点一次该按钮把它们移到 mismatch/`);
  }, 500);
}

function applyRefResult(res) {
  const ms = new Set(res.mismatch || []);
  refResult = { group: res.group || currentGroup, mismatch: ms };
  document.querySelectorAll('.face-item').forEach(el => {
    const f = allFaces[Number(el.dataset.idx)];
    el.classList.toggle('mismatch', ms.has(f));
  });
  updateSelUI();
}

async function maybeResumeRefcheck() {
  if (!currentGroup) return;
  let st;
  try { st = await api('/api/refcheck-status'); } catch (e) { return; }
  if (!st) return;
  if (st.running && st.group === currentGroup) { showProgressModal('人脸比对中…'); pollRefcheck(); return; }
  if (st.result && !st.result.error && st.result.group === currentGroup) { applyRefResult(st.result); }
}

async function dedupeOrMoveMarked() {
  const bdd = document.getElementById('btn-dedupe');
  if (bdd && bdd.dataset.mode === 'move') return moveMarkedDupes();
  // 已有结果（内存或落盘）就直接恢复，不重跑
  try {
    const st = await api('/api/dedupe-status');
    if (st && st.running) { flashStatus('查重已在进行中…'); return; }
    if (st && st.result && !st.result.error && st.result.group === currentGroup) { applyDedupeResult(st.result); await openGroup(currentGroup); return; }
  } catch (err) { }
  return startDedupe();
}

async function refreshGroupsSilently() {
  try {
    const d = await api('/api/groups');
    allGroups = (d.groups || []).sort((a, b) => b.count - a.count);
  } catch (err) {}
  refreshShellDirs();
}

async function moveFacesToNew() {
  if (!currentGroup || selected.size === 0) return;
  const group = currentGroup;
  const names = Array.from(selected).map(i => allFaces[i]);
  const target = await showPrompt(`把 ${names.length} 张移到新文件夹，文件夹名：`, 'faceid_group_new');
  if (!target) return;
  const r = await api('/api/move-faces', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ group: group, faces: names, target: target })
  });
  finishFaceMove(group, target, names, r);
}

async function moveFacesToMain() {
  const c = window._ctx;
  if (!c) return;
  const target = mainClusterName();
  if (!target || target === c.group) return;
  const names = selected.size ? Array.from(selected).map(i => allFaces[i]) : [c.face];
  if (!await showConfirm(`将 ${names.length} 张从 ${c.group} 移动到主簇 ${target}/ ？`)) return;
  const r = await api('/api/move-faces', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ group: c.group, faces: names, target: target })
  });
  finishFaceMove(c.group, target, names, r);
}

async function ctxDelete() {
  const c = window._ctx;
  if (!c) return;
  const names = selected.size ? Array.from(selected).map(i => allFaces[i]) : [c.face];
  if (!await showConfirm(`永久删除 ${names.length} 张？（不可恢复）`)) return;
  const r = await api('/api/delete', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ group: c.group, faces: names })
  });
  if (r.deleted === undefined) return;
  if (c.group === currentGroup && r.deleted === names.length) {
    animateDeleteGap(names);                   // 同一个组：就地做删除动画
    invalidateCaches([c.group]);
  } else {
    selected.clear(); invalidateCaches([c.group]); openGroup(c.group);
  }
  if (r.deleted > 0) refreshGroupsSilently();
}

async function mergeGroupTo(target) {
  const sources = contextGroupSources(target);
  if (!sources.length) return;
  const info = sources.reduce((sum, name) => sum + ((allGroups.find(g => g.name === name) || {}).count || 0), 0);
  if (!await showConfirm(`把 ${sources.length} 个组（${sources.join('、')}，共 ${info} 张）并入「${target}」？`)) return;
  const r = await api('/api/merge', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ groups: sources, target: target })
  });
  if (r.moved !== undefined && !r.error) {
    invalidateCaches([...sources, target]);
    window._ctxGroup = null; window._ctxGroups = null;
    loadGroups();
  }
  else flashStatus(`合并失败: ${r.error || ''}`);
}

let stTimer = null;
function flashStatus(msg) {
  const st = document.getElementById('status');
  st.textContent = msg; st.style.display = 'block';
  clearTimeout(stTimer); stTimer = setTimeout(() => { st.style.display = 'none'; }, 4000);
}

// Space：屏幕中央预览悬停中的文件夹；再按/Esc 关闭（输入框内不拦截）
async function undoDelete() {
  const r = await api('/api/undo-delete', { method: 'POST' });
  if (!r.ok) { flashStatus(r.error === 'empty' ? '没有可撤销的删除' : '撤销失败: ' + (r.error || '')); return; }
  flashStatus(`已恢复 ${r.face} → ${r.group}（还可撤销 ${r.left} 张）`);
  invalidateCaches([r.group]);
  if (currentGroup === r.group) { openGroup(currentGroup); }
  else if (!currentGroup) { loadGroups(); }
  refreshGroupsSilently();
}

document.addEventListener('keydown', (e) => {
  const tg = e.target && e.target.tagName;
  if (tg === 'INPUT' || tg === 'TEXTAREA') return;
  if ((physKeys.ctrl || physKeys.meta) && (e.key === 'z' || e.key === 'Z') && !e.shiftKey) {
    if (modalOpen) return;
    e.preventDefault();
    undoDelete();
  }
});

document.addEventListener('keydown', (e) => {
  const tg = e.target && e.target.tagName;
  if (tg === 'INPUT' || tg === 'TEXTAREA') return;
  if (e.key === 'Escape') { endHoverPreview(); return; }
  if (e.code !== 'Space' && e.key !== ' ') return;
  const pv = document.getElementById('hover-preview');
  if (pv && pv.style.display === 'flex') { endHoverPreview(); e.preventDefault(); return; }
  if (currentGroup) return;
  if (!hpHoverGroup) return;
  e.preventDefault();
  showHoverPreview(hpHoverGroup, null);
});

document.getElementById('ctxmenu').onclick = async (e) => {
  const it = e.target.closest('.ctx-item');
  if (!it) return;
  if (it.dataset.sort) { hideCtxMenu(); applySort(it.dataset.sort); return; }
  if (it.dataset.target) { hideCtxMenu(); doMoveFaces(it.dataset.target); return; }
  if (it.dataset.gtarget) { hideCtxMenu(); mergeGroupTo(it.dataset.gtarget); return; }
  const act = it.dataset.act;
  if (!act) return;
  hideCtxMenu();
  if (act === 'reveal') {
    await revealContextFace();
  } else if (act === 'rename') {
    renameGroupAction();
  } else if (act === 'mask-edit') {
    openInMaskEditor();
  } else if (act === 'move-main') {
    moveFacesToMain();
  } else if (act === 'del') {
    ctxDelete();
  } else if (act === 'del-group') {
    deleteGroupAction();
  } else if (act === 'merge-main') {
    const mc = mainClusterName();
    if (mc) mergeGroupTo(mc);
  }
};
document.addEventListener('mousedown', (e) => {
  const m = document.getElementById('ctxmenu');
  if (m.style.display === 'block' && !m.contains(e.target)) hideCtxMenu();
});
document.getElementById('lightbox').onclick = () => closeLightbox();
document.getElementById('zc-minus').onclick = () => stepSize(-1);
document.getElementById('zc-plus').onclick = () => stepSize(1);
document.getElementById('zc-grid').onclick = () => resetAutoSize();
loadGroups();

// ── 共享侧边栏（assets/app-shell.js，与炼得咋样同一份）──
var shellRoots = { src: '', dst: '' };

function updateDistButton() {
  var btn = document.getElementById('btn-dist');
  if (!btn) return;
  var cur = (new URLSearchParams(location.search).get('root') || '').toLowerCase();
  var on = !!cur && (cur === shellRoots.src || cur === shellRoots.dst);
  btn.hidden = !on;
}

function heatmap(d) {
  // 折中方案：DOM 格子（主题色，不吵）+ 次级网格线 + 轴心十字
  var grid = (d && d.grid) || [];
  var rowsN = grid.length || 1, cols = (grid[0] || []).length || 1;
  var COLS = 24, ROWS = 16;                       // 从 36x28 降采到 24x16，DOM 轻量
  var cells = [], peak = 1;
  var acc = [];
  for (var r = 0; r < ROWS; r++) {
    acc.push([]);
    for (var c = 0; c < COLS; c++) {
      var sum = 0, n = 0;
      var r0 = Math.floor(r * rowsN / ROWS), r1 = Math.max(r0 + 1, Math.floor((r + 1) * rowsN / ROWS));
      var c0 = Math.floor(c * cols / COLS), c1 = Math.max(c0 + 1, Math.floor((c + 1) * cols / COLS));
      for (var rr = r0; rr < r1; rr++) for (var cc = c0; cc < c1; cc++) {
        sum += (grid[rr] && grid[rr][cc]) || 0; n++;
      }
      var v = n ? sum / n : 0;
      acc[r].push(v);
      if (v > peak) peak = v;
    }
  }
  for (var rr2 = ROWS - 1; rr2 >= 0; rr2--) {
    for (var cc2 = 0; cc2 < COLS; cc2++) {
      var val = acc[rr2][cc2];
      var k = val > 0 ? Math.pow(val / peak, 0.55) : 0;
      var yawC = Math.round(-45 + 90 * (cc2 + 0.5) / COLS);
      var pitchC = Math.round(-35 + 70 * (rr2 + 0.5) / ROWS);
      cells.push('<span class="heat-cell" style="background:'
        + (k ? 'color-mix(in srgb, var(--accent) ' + Math.round(k * 100) + '%, transparent)' : 'transparent')
        + '" title="yaw ' + yawC + '\\u00b0 \\u00b7 pitch ' + pitchC + '\\u00b0"></span>');
    }
  }
  var lines = '';
  for (var yv = -30; yv <= 30; yv += 15) {         // 每 15\u00b0 一条纵线
    var left = (yv + 45) / 90 * 100;
    lines += '<i class="heat-line heat-line--v" style="left:' + left + '%"></i>';
  }
  for (var pv = -20; pv <= 20; pv += 10) {         // 每 10\u00b0 一条横线
    var top = (35 - pv) / 70 * 100;
    lines += '<i class="heat-line" style="top:' + top + '%"></i>';
  }
  var wrap = document.createElement('div');
  wrap.className = 'heat-wrap';
  wrap.innerHTML = '<div class="heat-box"><div class="heat-grid" style="grid-template-columns:repeat(' + COLS + ',1fr)">'
    + cells.join('') + '</div>' + lines
    + '<i class="heat-cross heat-cross--v"></i><i class="heat-cross heat-cross--h"></i></div>'
    + '<div class="heat-axis"><span>-45\\u00b0</span><span>yaw</span><span>+45\\u00b0</span></div>';
  return wrap;
}

function loadDistData(dir) {
  var body = document.getElementById('dist-pop-body');
  if (!body) return;
  body.innerHTML = '<p class="dist-pop__note">\u6b63\u5728\u8bfb\u53d6\u2026</p>';

  function draw(target) {
    if (!target) {
      body.innerHTML = '<p class="dist-pop__note">\u4e0d\u77e5\u9053\u8981\u770b\u54ea\u4e2a\u76ee\u5f55\uff08URL \u91cc\u6ca1\u6709 root\uff09</p>';
      return;
    }
    fetch('/api/dist/data?dir=' + encodeURIComponent(target), { cache: 'no-store' })
      .then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      })
      .then(function (d) {
        if (!d || !d.count) {
          body.innerHTML = '<p class="dist-pop__note">\u8fd9\u4e2a\u76ee\u5f55\u8fd8\u6ca1\u6709\u89d2\u5ea6\u6570\u636e\u3002</p>';
          var btn = document.createElement('button');
          btn.type = 'button'; btn.className = 'btn btn--quiet'; btn.textContent = '\u626b\u63cf\u8fd9\u4e2a\u76ee\u5f55';
          btn.onclick = function () {
            btn.disabled = true; btn.textContent = '\u626b\u63cf\u4e2d\u2026';
            fetch('/api/dist/scan?dir=' + encodeURIComponent(target)).then(function () { pollDist(target, btn); })
              .catch(function (e) { btn.disabled = false; btn.textContent = '\u91cd\u8bd5\u626b\u63cf'; });
          };
          body.appendChild(btn);
          return;
        }
        // heatmap() 现在返回 DOM 元素，不能拼字符串
        body.replaceChildren();
        body.appendChild(heatmap(d));
      })
      .catch(function (e) {
        body.innerHTML = '<p class="dist-pop__note">\u8bfb\u53d6\u5931\u8d25\uff1a' + (e && e.message ? e.message : e)
          + '<br>\u76ee\u5f55\uff1a' + target + '</p>';
      });
  }

  if (dir) { draw(dir); return; }
  fetch('/api/shell-dirs', { cache: 'no-store' })
    .then(function (r) { return r.json(); })
    .then(function (d) { draw(d && d.current && d.current.path); })
    .catch(function () { draw(''); });
}

function pollDist(dir, btn) {
  fetch('/api/dist/status', { cache: 'no-store' }).then(function (r) { return r.json(); }).then(function (s) {
    if (s.phase === 'scanning') { setTimeout(function () { pollDist(dir, btn); }, 800); return; }
    if (s.phase === 'error') { btn.disabled = false; btn.textContent = '\u91cd\u8bd5\u626b\u63cf'; return; }
    loadDistData(dir);
  }).catch(function () { setTimeout(function () { pollDist(dir, btn); }, 1200); });
}

function closeDistPopover() {
  var pop = document.getElementById('dist-pop');
  var btn = document.getElementById('btn-dist');
  if (!pop || pop.hidden) return;
  pop.hidden = true;
  if (btn) { btn.setAttribute('aria-expanded', 'false'); btn.focus(); }
}

function openDist() {
  var cur = new URLSearchParams(location.search).get('root') || '';
  var pop = document.getElementById('dist-pop');
  var btn = document.getElementById('btn-dist');
  var body = document.getElementById('dist-pop-body');
  if (!pop || !body) return;
  if (!pop.hidden) { closeDistPopover(); return; }          // 再点一次 = 关闭
  var rect = btn.getBoundingClientRect();
  pop.style.left = Math.max(8, Math.min(innerWidth - 348, rect.left)) + 'px';
  pop.style.top = (rect.bottom + 6) + 'px';
  pop.hidden = false;
  btn.setAttribute('aria-expanded', 'true');
  loadDistData(cur);
}

document.addEventListener('keydown', function (e) {
  if (e.key === 'Escape') closeDistPopover();
});
document.addEventListener('pointerdown', function (e) {
  var pop = document.getElementById('dist-pop');
  if (!pop || pop.hidden) return;
  if (pop.contains(e.target) || (e.target.closest && e.target.closest('#btn-dist'))) return;
  closeDistPopover();
});

function refreshShellDirs() {
  if (!window.AppShell) return Promise.resolve();
  // 数量由服务端按实际文件重新统计；删图、删组和撤销后都走同一入口。
  return fetch('/api/shell-dirs', { cache: 'no-store' }).then(function (r) { return r.json(); }).then(function (d) {
    d = d || {};
    if (d.links) { shellLinks = d.links; AppShell.setLinks(d.links); }
    var items = [];
    var seenPath = {};
    function push(k, row, href) {
      if (!row || !row.path) return;
      var key = String(row.path).toLowerCase();
      if (seenPath[key]) return;
      seenPath[key] = true;
      items.push({ key: 'gallery-' + k, label: row.label, caption: row.caption,
                   title: row.title || row.label, count: row.count,
                   href: href, active: k === 'current' });
    }
    push('current', d.current, location.origin + '/');
    push('src', d.src, d.src && location.origin + '/?root=' + encodeURIComponent(d.src.path));
    push('dst', d.dst, d.dst && location.origin + '/?root=' + encodeURIComponent(d.dst.path));
    if (d.src) shellRoots.src = String(d.src.path || '').toLowerCase();
    if (d.dst) shellRoots.dst = String(d.dst.path || '').toLowerCase();
    updateDistButton();
    AppShell.setRoots({ items: items });
    if (AppShell.setRecents && d.recents) {
      AppShell.setRecents(d.recents.map(function (r) {
        return { label: r.label, path: r.path,
                 href: location.origin + '/?root=' + encodeURIComponent(r.path) };
      }));
    }
  }).catch(function () {});
}

(function () {
  if (!window.AppShell) return;
  var qs = new URLSearchParams(location.search);
  var root = qs.get('root') || '';
  var active = 'gallery';
  if (root.indexOf('data_src') >= 0) active = 'gallery-src';
  else if (root.indexOf('data_dst') >= 0) active = 'gallery-dst';
  AppShell.mount({
    active: active,
    mode: 'push',
    monitorBase: 'http://127.0.0.1:6789',
    galleryBase: location.origin,
    buttonHost: '#topbar',
    title: '脸册'
  });
  // src/dst 数量和地址由当前脸册后端提供，删除后也从这里重新读取。
  refreshShellDirs();
})();
</script>
</body>
</html>"""

# ── 设计基座注入 ────────────────────────────────────────────────────────────
# assets/ui-kit.css 是深变三端唯一的 token 与基元文件。必须紧跟 HTML 定义执行，
# 不能放在文件末尾：python -m 直接运行时 main() 会阻塞，文件末尾的语句永远不执行。
def _inject_ui_kit(_html: str) -> str:
    from pathlib import Path as _Path
    _kit = _Path(__file__).resolve().parent.parent / "assets" / "ui-kit.css"
    if not _kit.exists():
        raise RuntimeError("设计基座缺失：" + str(_kit))
    return _html.replace("/*__UI_KIT__*/", _kit.read_text(encoding="utf-8"))


HTML = _inject_ui_kit(HTML)



def resolve_group(root, name):
    """组名→目录；'.'=根目录自身；trash:<名> 映射到 .trash/<名> 子夹"""
    if name == '.':
        return root
    if name.startswith('trash:'):
        sub = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', '_', name[6:]).strip().rstrip(' .')
        return os.path.join(root, '.trash', sub)
    return os.path.join(root, name)


# ── 目录扫描 ────────────────────────────────────────────────────────────────
# 大目录（dst 根有 4.8 万张）上 os.listdir + 逐个 os.path.isfile 要 1.97 s，
# 而 os.scandir + entry.is_file() 只要 0.06 s：Windows 的目录枚举本身已经带回
# 了「是文件还是目录」，再逐个 stat 一遍纯属白花 30 倍时间。
IMAGE_EXTS = ('.png', '.jpg', '.jpeg')


def _is_image(name):
    return name.lower().endswith(IMAGE_EXTS)


def _scan_files(path):
    """一趟 scandir 取目录里的图片名（不含子目录里那些叫 *.png 的文件夹）。"""
    try:
        with os.scandir(path) as it:
            return [e.name for e in it if e.is_file() and _is_image(e.name)]
    except OSError:
        return []


def _scan_dirs(path):
    """一趟 scandir 取子目录条目（跳过 . 开头的隐藏目录）。"""
    try:
        with os.scandir(path) as it:
            return [e for e in it if e.is_dir() and not e.name.startswith('.')]
    except OSError:
        return []


_GROUPS_CACHE = {'key': None, 'data': None}
_GROUPS_LOCK = threading.Lock()


def _groups_signature(root):
    """root + 各子组目录的 mtime：增删改名都会改 mtime，缓存自己就失效了。

    这样不用在每个 /api/delete、/api/move-faces … 分支里手写失效调用，
    也不会出现「界面说删了 3 张，目录里还是旧计数」。
    """
    sig = []
    try:
        sig.append(os.stat(root).st_mtime_ns)
    except OSError:
        sig.append(0)
    for entry in _scan_dirs(root):
        sig.append(entry.name)
        try:
            sig.append(entry.stat().st_mtime_ns)
        except OSError:
            pass
    return (os.path.normcase(os.path.abspath(root)), tuple(sig))


_COVER_CACHE = {'key': None, 'name': ''}


def cover_name(gd):
    """组的封面图：优先用排序结果的第一张（= 打开后网格里的第一张）。

    否则"排过序的相册"封面还是默认顺序的第一张，从封面飞进网格的过渡就会
    从 A 图飞到 B 图（用户 2026-10-21 报的"第一张图会变 / 过渡不顺"）。
    """
    faces = sorted(_scan_files(gd))
    if not faces:
        return ''
    try:
        st = os.stat(os.path.join(gd, '.gallery-sort.json'))
        sig = '%d|%d' % (st.st_mtime_ns, st.st_size)
    except OSError:
        return faces[0]
    key = os.path.normcase(os.path.abspath(gd)) + '|' + sig
    if _COVER_CACHE['key'] == key:
        return _COVER_CACHE['name']
    data = load_sort(gd) or {}
    pool = set(faces)
    for name in (data.get('faces') or []):
        if name in pool:
            _COVER_CACHE.update(key=key, name=name)
            return name
    return faces[0]


def groups_payload(root):
    """/api/groups 的响应体，按 root 的 mtime 签名缓存一份。"""
    key = _groups_signature(root)
    with _GROUPS_LOCK:
        if _GROUPS_CACHE['data'] is not None and _GROUPS_CACHE['key'] == key:
            return _GROUPS_CACHE['data']
    groups = []
    for entry in sorted(_scan_dirs(root), key=lambda e: e.name):
        gd = os.path.join(root, entry.name)
        n = len(_scan_files(gd))
        if n:
            groups.append({'name': entry.name, 'count': n, 'cover': cover_name(gd)})
    root_files = _scan_files(root)
    if root_files:
        groups.insert(0, {'name': '.', 'count': len(root_files), 'root': True,
                          'cover': cover_name(root)})
    trash_dir = os.path.join(root, '.trash')
    if os.path.isdir(trash_dir):
        for entry in sorted(_scan_dirs(trash_dir), key=lambda e: e.name):
            n = len(_scan_files(os.path.join(trash_dir, entry.name)))
            if n:
                groups.append({'name': 'trash:' + entry.name, 'count': n})
    data = {'groups': groups}
    with _GROUPS_LOCK:
        _GROUPS_CACHE['key'] = key
        _GROUPS_CACHE['data'] = data
    return data


_DIST_CACHE = {}
_DIST_STATE = {'phase': 'idle', 'done': 0, 'total': 0, 'error': '', 'metadata': '', 'cancel': False}


def _start_dist_scan(folder, limit=0):
    """后台扫描一个脸集，写 metadata.h5；状态全局可查。"""
    import threading
    _DIST_STATE.update(phase='scanning', done=0, total=0, error='', metadata='', cancel=False)

    def work():
        try:
            from tools.face_dist_scan import scan
        except ImportError:
            from face_dist_scan import scan
        def progress(i, n, name):
            _DIST_STATE.update(done=i, total=n, phase='scanning')
        try:
            stats = scan(folder, limit or None, progress=progress,
                         stop=lambda: _DIST_STATE.get('cancel'))
            _DIST_STATE.update(phase='done', done=stats['done'], total=stats['total'],
                               metadata=stats['metadata'])
        except Exception as exc:
            _DIST_STATE.update(phase='error', error=f'{type(exc).__name__}: {exc}')

    threading.Thread(target=work, daemon=True).start()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _switch_root(self, want: str):
        """把当前浏览根切到 want（只允许 workspace 下的目录）。

        侧边栏「相册 → src/dst」用它直接根到训练用的 aligned 人脸集。
        限制在 workspace 内是必要的：否则 ?root= 就成了任意目录读取。
        """
        try:
            # 只用 abspath，不跟穿 junction：data_src/aligned、data_dst/aligned
            # 本身就是指向 D 盘的 junction，realpath 会把它们变成 D:\... 从而被白名单误拒。
            cand = os.path.abspath(want)
            base = os.path.abspath(
                os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'workspace'))
            allowed = cand == base or cand.startswith(base + os.sep)
            if not allowed:
                # 也放行"最近用过的根"：它们是用户先前真的用 --root 打开过的目录，
                # 放进白名单是为了让侧边栏「最近」里那些条目点得动（不是任意路径读取）。
                key = os.path.normcase(cand)
                for item in recent_roots(8):
                    if os.path.normcase(os.path.abspath(item['path'])) == key:
                        allowed = True
                        break
            if not allowed:
                return False
            if not os.path.isdir(cand):
                return False
            if os.path.normcase(cand) != os.path.normcase(os.path.abspath(self.server.root)):
                self.server.root = cand
                try:
                    _start_thumbs_maintenance(cand)
                except Exception:
                    pass
            remember_root(cand)          # 切过去就记进「最近」
            return True
        except Exception:
            return False

    def _html(self, markup, code=200):
        b = markup.encode('utf-8') if isinstance(markup, str) else markup
        self.send_response(code)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(b)))
        self.send_header('Cache-Control', 'no-store, must-revalidate')
        self.end_headers()
        self.wfile.write(b)

    def _j(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(b)))
        # 接口一律不缓存：缺这个头时浏览器会按启发式规则复用 /api/group 的旧 JSON，
        # 于是「先按 loss 排、再切模糊度」拿到的还是上一次的顺序 —— 看起来就是"切不过去"。
        self.send_header('Cache-Control', 'no-store, must-revalidate')
        self.end_headers()
        self.wfile.write(b)

    def _lan_denied(self):
        """局域网白名单：本机永远可以；远程是否放行看 DFL_UI_LAN_ALLOW。"""
        try:
            from WebUI import lan_access
        except ImportError:
            return False
        if lan_access.allowed(self.client_address[0]):
            return False
        body = lan_access.deny_page(self.client_address[0])
        self.send_response(403)
        self.send_header('Content-Type', 'text/plain; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        return True

    def do_GET(self):
        if self._lan_denied():
            return
        parsed = urlparse(self.path)
        p = unquote(parsed.path)
        want_thumb = 't' in parse_qs(parsed.query)

        if p == '/api/ui-status':
            # 侧边栏自己判断谁在跑（不需要控制中心）
            from WebUI import service_launcher as _launcher
            code, payload = _launcher.http_route(p, 'GET', self.headers)
            return self._j(payload, code)

        if p == '/app-shell.js':
            # 三端共用的侧边栏，只有一份源码（assets/app-shell.js）
            fp = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               'assets', 'app-shell.js')
            try:
                with open(fp, 'rb') as f:
                    b = f.read()
            except OSError as e:
                self.send_response(500)
                self.end_headers()
                self.wfile.write(f'app-shell.js: {e}'.encode())
                return
            self.send_response(200)
            self.send_header('Content-Type', 'application/javascript; charset=utf-8')
            self.send_header('Content-Length', str(len(b)))
            self.send_header('Cache-Control', 'no-cache, must-revalidate')
            self.end_headers()
            self.wfile.write(b)
            return

        if p == '/' or p == '/index.html':
            # ?root= 用于侧边栏「相册」的 src/dst 子项直接根到对应人脸集。
            # 只允许 workspace 下的目录，避免变成任意路径读取。
            _q = parse_qs(parsed.query)
            _want_root = (_q.get('root') or [''])[0].strip()
            if _want_root:
                self._switch_root(_want_root)
            b = HTML.encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        elif p == '/api/sidebar-context':
            _project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            if _project_root not in sys.path:
                sys.path.insert(0, _project_root)
            from WebUI.training_launcher import resume_info, gallery_context, ROOT
            try:
                info = resume_info(ROOT / 'workspace/model')[0]
                self._j(gallery_context(self.server.root, info))
            except (OSError, ValueError):
                self._j({'title':'Face id groups','mode':'groups'})
        elif p == '/api/dist/data':
            directory = parse_qs(urlsplit(self.path).query).get('dir', [''])[0]
            if not directory:
                return self._j({'error': 'missing dir'}, 400)
            from pathlib import Path as _P
            folder = _P(os.path.abspath(directory))
            meta = folder / 'metadata.h5'
            # 优先用扫描时写下的分箱缓存（几百字节），免得每次读 300MB h5
            bins_file = folder / '.dist-bins.json'
            if bins_file.is_file() and meta.is_file():
                try:
                    import json as _json
                    payload = _json.loads(bins_file.read_text('utf-8'))
                    src = payload.get('source') or {}
                    st = meta.stat()
                    if int(src.get('mtime_ns', -1)) == int(st.st_mtime_ns) and int(src.get('size', -1)) == int(st.st_size):
                        payload['dir'] = str(folder)
                        return self._j(payload)
                except (OSError, ValueError):
                    pass
            key = None
            if meta.is_file():
                try:
                    st = meta.stat()
                    key = (str(folder).lower(), int(st.st_mtime_ns), int(st.st_size))
                except OSError:
                    key = None
            if key and key in _DIST_CACHE:
                return self._j(_DIST_CACHE[key])
            from samplelib import page_sample_viz as viz
            cache = viz._load_cache(meta) if meta.is_file() else {}
            # 只返回分箱统计：4 万条明细 = 4MB，弹窗用不着
            ny, np_ = 36, 28
            yaw_bins = [0] * ny
            pitch_bins = [0] * np_
            grid = [[0] * ny for _ in range(np_) ]
            for _name, (yaw, pitch) in cache.items():
                yi = int((max(-45.0, min(45.0, float(yaw))) + 45.0) / 90.0 * ny)
                pi = int((max(-35.0, min(35.0, float(pitch))) + 35.0) / 70.0 * np_)
                yi = min(ny - 1, max(0, yi)); pi = min(np_ - 1, max(0, pi))
                yaw_bins[yi] += 1
                pitch_bins[pi] += 1
                grid[pi][yi] += 1
            payload = {'dir': str(folder), 'count': len(cache),
                       'yaw': {'min': -45, 'max': 45, 'bins': yaw_bins},
                       'pitch': {'min': -35, 'max': 35, 'bins': pitch_bins},
                       'grid': grid}
            if key:
                if len(_DIST_CACHE) >= 8:
                    _DIST_CACHE.clear()
                _DIST_CACHE[key] = payload
            return self._j(payload)
        elif p == '/api/dist/status':
            return self._j(dict(_DIST_STATE))
        elif p == '/api/dist/cancel':
            _DIST_STATE['cancel'] = True
            return self._j({'ok': True})
        elif p == '/api/dist/scan':
            query = parse_qs(urlsplit(self.path).query)
            folder = (query.get('dir', [''])[0] or '').strip()
            limit = query.get('limit', ['0'])[0]
            if not folder:
                return self._j({'error': 'missing dir'}, 400)
            if _DIST_STATE.get('phase') == 'scanning':
                return self._j({'error': '已有扫描在进行'}, 409)
            _start_dist_scan(folder, int(limit or 0))
            return self._j({'started': True, 'dir': folder})
        elif p == '/api/shell-dirs':
            # 侧边栏「相册 → src/dst」用。直接按本文件的上级目录推 workspace，
            # 不跨域去问 monitor（跨域会被浏览器拦掉）。
            ws = os.path.abspath(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'workspace'))
            out = {}
            # 当前这个相册根：侧边栏第一项，和右边网格显示的必须是同一个目录
            here = os.path.abspath(self.server.root)
            here_count = album_stats(here)['images']
            here_label, here_caption = root_parts(here)
            out['current'] = {'path': here, 'label': here_label, 'caption': here_caption,
                              'title': root_label(here), 'count': here_count}
            # src/dst 只在"当前根就在 workspace 里"时才有意义；否则它们和右边显示的完全是两回事，
            # 列出来只会误导（用户 2026-10-21 报的就是这个）。
            if here == ws or here.startswith(ws + os.sep):
                for key, sub in (('src', ('data_src', 'aligned')), ('dst', ('data_dst', 'aligned'))):
                    d = os.path.join(ws, sub[0], sub[1])
                    if not os.path.isdir(d):
                        continue
                    n = album_stats(d)['images']
                    label, caption = root_parts(d)
                    out[key] = {'path': d, 'label': label, 'caption': caption,
                                'title': root_label(d), 'count': n}
            # 各界面实际地址（侧边栏跳转用；端口来自登记表，不写死）
            try:
                from WebUI import service_registry as _services
                out['links'] = _services.links()
            except Exception:
                pass
            # 最近用过的目录（侧边栏「最近」子项）；当前这个根不用重复列
            try:
                remember_root(self.server.root)
                current = os.path.normcase(os.path.abspath(self.server.root))
                recents = []
                for item in recent_roots(8):
                    if os.path.normcase(os.path.abspath(item['path'])) == current:
                        continue
                    recents.append(item)
                    if len(recents) >= 6:
                        break
                out['recents'] = recents
            except Exception:
                out['recents'] = []
            self._j(out)
        elif p == '/api/groups':
            # 一趟 scandir + mtime 签名缓存：4.8 万张的根目录从 4.0 s 降到几十毫秒
            self._j(groups_payload(self.server.root))
        elif p.startswith('/api/thumb/'):
            # 返回该组第一张图的缩略图（缓存到 <root>/.thumbs/）
            group = p.split('/')[-1]
            gd = resolve_group(self.server.root, group)
            if os.path.isdir(gd):
                first = cover_name(gd)      # 排序后第一张 = 封面，和网格首格一致
                if first:
                    fp = os.path.join(gd, first)
                    try:
                        data = thumb_bytes(fp, self.server.root, 'thumb_' + group)
                        self.send_response(200)
                        self.send_header('Content-Type', 'image/jpeg')
                        self.send_header('Content-Length', str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                        return
                    except Exception:
                        pass
            self.send_response(404)
            self.end_headers()
        elif p.startswith('/api/group/'):
            group = p.split('/')[-1]
            gd = resolve_group(self.server.root, group)
            faces = sorted(_scan_files(gd))
            sort = load_sort(gd)
            # 只有 loss 排序会随时间过期：训练一直在往 .train_loss.json 写新分数。
            # 模糊度/直方图看的是图片本身，图没换，旧顺序就仍然成立。
            # （JSON 里 sig 存成 list，这里统一转 tuple 再比。）
            stale = bool(sort) and sort.get('by') == 'loss' \
                and tuple(sort.get('sig') or ()) != () \
                and tuple(sort.get('sig')) != _loss_sig(gd)
            try:
                group_dir = os.path.abspath(resolve_group(self.server.root, group))
            except Exception:
                group_dir = ''
            self._j({'faces': faces, 'sort': sort, 'sort_stale': stale, 'dir': group_dir})
        elif p.startswith('/api/mask'):
            qs = parse_qs(urlparse(self.path).query)
            group = qs.get('g', [''])[0]
            face = qs.get('f', [''])[0]
            fp = os.path.join(resolve_group(self.server.root, group), face)
            root_real = os.path.realpath(self.server.root)
            fp_real = os.path.realpath(fp)
            if not fp_real.startswith(root_real) or not os.path.isfile(fp_real):
                self._j({'ok': False})
                return
            b64 = _read_xseg_mask_png(fp_real)
            self._j({'ok': bool(b64), 'mask': b64})
        elif p.startswith('/api/landmarks'):
            qs = parse_qs(urlparse(self.path).query)
            group = qs.get('g', [''])[0]
            face = qs.get('f', [''])[0]
            fp = os.path.join(resolve_group(self.server.root, group), face)
            root_real = os.path.realpath(self.server.root)
            fp_real = os.path.realpath(fp)
            if not fp_real.startswith(root_real) or not os.path.isfile(fp_real):
                self._j({'ok': False})
                return
            res = _read_dfld_landmarks(fp_real)
            src = 'dfld'
            if res is None:
                res = _fan_landmarks(fp_real)
                src = 'fan'
            if res is None:
                self._j({'ok': False, 'landmarks': [], 'w': 0, 'h': 0})
            else:
                self._j({'ok': True, 'landmarks': res[0], 'w': res[1], 'h': res[2], 'source': src})
        elif p == '/api/refcheck-status':
            self._j(dict(_ref_state))
        elif p == '/api/loss-sets':
            qs = parse_qs(parsed.query)
            group = (qs.get('group') or [''])[0]
            try:
                gd = resolve_group(self.server.root, group)
                _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                if _root not in sys.path:
                    sys.path.insert(0, _root)
                from core.per_image_loss import list_sets
                self._j({'sets': list_sets(gd)})
            except Exception as e:
                self._j({'sets': [], 'error': str(e)})
        elif p == '/api/sort-status':
            self._j(_sort_progress())
        elif p == '/api/sort-cancel':
            _cancel_sort(self)
        elif p == '/api/dedupe-status':
            st = dict(_dedupe_state)
            if not st.get('running') and st.get('result') is None:
                try:
                    fp = os.path.join(self.server.root, '.dedupe_result.json')
                    if os.path.isfile(fp):
                        with open(fp, 'r', encoding='utf-8') as fh:
                            st['result'] = json.load(fh)
                except Exception:
                    pass
            self._j(st)
        elif p.startswith('/api/face/'):
            parts = p.split('/')
            group = parts[3]
            face = '/'.join(parts[4:])
            fp = os.path.join(resolve_group(self.server.root, group), face)
            if os.path.isfile(fp):
                if want_thumb:
                    try:
                        import hashlib
                        key = 'face_' + hashlib.md5((group + '/' + face).encode('utf-8', 'surrogatepass')).hexdigest()
                        data = thumb_bytes(fp, self.server.root, key)
                        self.send_response(200)
                        self.send_header('Content-Type', 'image/jpeg')
                        self.send_header('Content-Length', str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                        return
                    except Exception:
                        pass
                with open(fp, 'rb') as f:
                    data = f.read()
                ct = 'image/png' if fp.endswith('.png') else 'image/jpeg'
                self.send_response(200)
                self.send_header('Content-Type', ct)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            else:
                self.send_response(404)
                self.end_headers()
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self._lan_denied():
            return
        p = unquote(urlparse(self.path).path)
        if p.startswith('/api/ui-launch/'):
            # 侧边栏从本页直接拉起别的界面（同源，不经过控制中心）
            from WebUI import service_launcher as _launcher
            try:
                cl = int(self.headers.get('Content-Length', 0))
                body = self.rfile.read(cl) if 0 <= cl <= 65536 else b''
            except (TypeError, ValueError, OSError):
                body = b''
            code, payload = _launcher.http_route(p, 'POST', self.headers, body)
            return self._j(payload, code)
        if p == '/api/delete':
            cl = int(self.headers.get('Content-Length', 0))
            data = json.loads(self.rfile.read(cl))
            group = data.get('group', '')
            faces = data.get('faces', [])
            n = 0
            for f in faces:
                src = os.path.join(resolve_group(self.server.root, group), f)
                if os.path.isfile(src):
                    _remember_deleted(group, f, src)
                    os.remove(src)
                    n += 1
            self._j({'deleted': n})
        elif p == '/api/delete-groups':
            cl = int(self.headers.get('Content-Length', 0))
            data = json.loads(self.rfile.read(cl))
            groups = [g for g in data.get('groups', []) if g != '.']
            n = 0
            for g in groups:
                gd = resolve_group(self.server.root, g)
                if not os.path.isdir(gd):
                    continue
                for f in os.listdir(gd):
                    fp = os.path.join(gd, f)
                    if os.path.isfile(fp):
                        _remember_deleted(g, f, fp)
                        os.remove(fp)
                        n += 1
                try:
                    os.rmdir(gd)
                except OSError:
                    pass
            self._j({'deleted': n})
        elif p == '/api/undo-delete':
            if not _undo_buf:
                self._j({'ok': False, 'error': 'empty'})
                return
            item = _undo_buf.pop()
            gd = resolve_group(self.server.root, item['group'])
            try:
                os.makedirs(gd, exist_ok=True)
                dst = os.path.join(gd, item['face'])
                if os.path.exists(dst):
                    stem, ext = os.path.splitext(item['face'])
                    dst = os.path.join(gd, f"{stem}_restored{ext}")
                with open(dst, 'wb') as f:
                    f.write(item['data'])
                self._j({'ok': True, 'group': item['group'], 'face': os.path.basename(dst), 'left': len(_undo_buf)})
            except OSError as e:
                self._j({'ok': False, 'error': str(e)})
        elif p == '/api/reveal':
            cl = int(self.headers.get('Content-Length', 0))
            data = json.loads(self.rfile.read(cl))
            group = data.get('group', '')
            face = data.get('face', '')
            fp = os.path.join(resolve_group(self.server.root, group), face)
            root_real = os.path.realpath(self.server.root)
            fp_real = os.path.realpath(fp)
            try:
                inside = os.path.normcase(os.path.commonpath([root_real, fp_real])) == os.path.normcase(root_real)
            except ValueError:
                inside = False
            if not inside:
                self._j({'ok': False, 'error': '文件不在当前相册目录内'}, 403)
                return
            if not os.path.isfile(fp_real):
                self._j({'ok': False, 'error': '文件不存在，可能已移动或删除'}, 404)
                return
            try:
                reveal_file_in_explorer(fp_real)
                self._j({'ok': True})
            except Exception as e:
                self._j({'ok': False, 'error': str(e)}, 500)
        elif p == '/api/refcheck':
            cl = int(self.headers.get('Content-Length', 0))
            data = json.loads(self.rfile.read(cl))
            if _ref_state.get('running'):
                self._j({'ok': False, 'error': 'busy'})
                return
            group = data.get('group', '')
            ref = data.get('ref', '')
            threshold = float(data.get('threshold', 0.4))
            gd = resolve_group(self.server.root, group)
            if not os.path.isdir(gd) or not os.path.isfile(os.path.join(gd, ref)):
                self._j({'ok': False, 'error': 'no ref'})
                return
            _ref_state.update(running=True, phase='starting', done=0, total=0, result=None, group=group)
            threading.Thread(target=_refcheck_worker, args=(self.server.root, group, ref, threshold), daemon=True).start()
            self._j({'ok': True})
        elif p == '/api/refcheck-status':
            self._j(dict(_ref_state))
        elif p == '/api/refcheck-clear':
            _ref_state.update(running=False, phase='', done=0, total=0, result=None, group=None)
            self._j({'ok': True})
        elif p == '/api/sort-view':
            cl = int(self.headers.get('Content-Length', 0))
            data = json.loads(self.rfile.read(cl))
            try:
                save_sort(resolve_group(self.server.root, data.get('group', '')), None)
                self._j({'ok':True})
            except (OSError, ValueError) as error:
                self._j({'error':str(error)})
        elif p == '/api/sort':
            cl = int(self.headers.get('Content-Length', 0))
            data = json.loads(self.rfile.read(cl))
            group = data.get('group', '')
            by = data.get('by', 'blur')
            set_key = data.get('set') or ''
            ref = data.get('ref') or ''
            model = data.get('model') or 'r50'
            gd = resolve_group(self.server.root, group)
            sig = _loss_sig(gd) if by == 'loss' else _group_sig(gd)
            ck = (os.path.normcase(os.path.realpath(gd)), by, set_key, ref, model)
            cached = _sort_cache.get(ck)
            # 删图会改目录 mtime → 签名变化；但只要当前文件都在缓存里
            # （即只是少了几张），就沿用原顺序，不重算模糊度/直方图。
            if cached and cached['sig'] != sig:
                try:
                    names_now = [x for x in os.listdir(gd)
                                 if x.lower().endswith(('.png', '.jpg', '.jpeg'))]
                except OSError:
                    names_now = []
                if _sort_covers(cached, names_now):
                    pruned = _sort_prune(cached, names_now)
                    if pruned is not None:
                        pruned['sig'] = sig
                        _sort_cache[ck] = pruned
                        try:
                            save_sort(gd, pruned)
                        except Exception:
                            pass
                        cached = pruned
            if cached and cached['sig'] == sig:
                # 磁盘上已经是这一份就不要再写：落盘会改目录 mtime，
                # 每命中一次就重写一次等于把 blur/直方图的签名自己弄脏（还白写 7MB）。
                disk = load_sort(gd) or {}
                if disk.get('by') != by or (disk.get('set') or '') != set_key:
                    save_sort(gd, dict(cached, by=by, set=set_key))
                    # 写完目录 mtime 变了，缓存签名要跟着刷新，否则下一次必然误判失效
                    cached['sig'] = _loss_sig(gd) if by == 'loss' else _group_sig(gd)
                self._j({'faces': cached['faces'], 'metrics': cached['metrics'],
                         'ns': cached.get('ns'), 'raw': cached.get('raw'),
                         'ema': cached.get('ema'), 'merge': cached.get('merge'),
                         'by': by, 'set': set_key, 'cached': True})
                return
            if (_sort_state.get('running') and _sort_state.get('group') == group
                    and _sort_state.get('by') == by and _sort_state.get('set') == set_key
                    and _sort_state.get('ref') == ref):
                self._j({'running': True, 'by': by})
                return
            _sort_gen[0] += 1                        # 顶掉正在跑的那一个（它会看到代数变了自行退出）
            gen = _sort_gen[0]
            _sort_state.update(running=True, group=group, by=by, set=set_key, ref=ref, done=0,
                               total=(0 if by == 'loss' else sig[0]),
                               faces=[], metrics=[], error=None)
            threading.Thread(target=_sort_worker, args=(self.server.root, group, by, set_key, gen, ref, model),
                             daemon=True).start()
            self._j({'running': True, 'by': by, 'total': sig[0]})
        elif p == '/api/sort-status':
            self._j(_sort_progress())
        elif p == '/api/sort-cancel':
            _cancel_sort(self)
        elif p == '/api/invalidate':
            cl = int(self.headers.get('Content-Length', 0))
            data = json.loads(self.rfile.read(cl))
            groups = data.get('groups', [])
            td = os.path.join(self.server.root, '.thumbs')
            n = 0
            if os.path.isdir(td):
                targets = {'thumb_' + g + '.jpg' for g in groups}
                for fn in os.listdir(td):
                    if fn in targets:
                        try:
                            os.remove(os.path.join(td, fn))
                            n += 1
                        except OSError:
                            pass
            self._j({'invalidated': n})
        elif p == '/api/dedupe':
            cl = int(self.headers.get('Content-Length', 0))
            data = json.loads(self.rfile.read(cl))
            if _dedupe_state.get('running'):
                self._j({'ok': False, 'error': 'busy'})
                return
            group = data.get('group', '')
            threshold = float(data.get('threshold', 0.98))
            gd = resolve_group(self.server.root, group)
            if not os.path.isdir(gd):
                self._j({'ok': False, 'error': 'no dir'})
                return
            threading.Thread(target=_dedupe_worker, args=(self.server.root, group, threshold), daemon=True).start()
            self._j({'ok': True})
        elif p == '/api/dedupe-clear':
            _dedupe_state.update(running=False, phase='', done=0, total=0, result=None)
            try:
                fp = os.path.join(self.server.root, '.dedupe_result.json')
                if os.path.isfile(fp):
                    os.remove(fp)
            except Exception:
                pass
            self._j({'ok': True})
        elif p == '/api/rename-group':
            cl = int(self.headers.get('Content-Length', 0))
            data = json.loads(self.rfile.read(cl))
            group = data.get('group', '')
            import re as _re3
            new = _re3.sub(r'[<>:"/\\|?*\x00-\x1f]+', '_', data.get('new', '')).strip().rstrip(' .')
            if not new or new.startswith('.') or ':' in group or group.startswith('.'):
                self._j({'ok': False, 'error': 'invalid name'})
                return
            src = resolve_group(self.server.root, group)
            dst = os.path.join(self.server.root, new)
            if not os.path.isdir(src) or os.path.exists(dst):
                self._j({'ok': False, 'error': 'invalid'})
                return
            try:
                os.rename(src, dst)
                self._j({'ok': True})
            except OSError as e2:
                self._j({'ok': False, 'error': str(e2)})
        elif p == '/api/move-faces':
            cl = int(self.headers.get('Content-Length', 0))
            data = json.loads(self.rfile.read(cl))
            group = data.get('group', '')
            faces = data.get('faces', [])
            import re as _re
            target = _re.sub(r'[<>:"/\\|?*\x00-\x1f]+', '_', data.get('target', '')).strip().rstrip(' .')
            if not target or target.startswith('.'):
                self._j({'moved': 0, 'error': 'invalid name'})
                return
            td = os.path.join(self.server.root, target)
            os.makedirs(td, exist_ok=True)
            n = 0
            for f in faces:
                src = os.path.join(resolve_group(self.server.root, group), f)
                dst = os.path.join(td, f)
                if os.path.isfile(src):
                    if os.path.exists(dst):
                        stem, ext = os.path.splitext(f)
                        dst = os.path.join(td, f"{stem}_{n}{ext}")
                    shutil.move(src, dst)
                    n += 1
            self._j({'moved': n, 'target': target})
        elif p == '/api/merge':
            cl = int(self.headers.get('Content-Length', 0))
            data = json.loads(self.rfile.read(cl))
            src_groups = [g for g in data.get('groups', []) if g != '.']
            target = data.get('target', '')
            import re as _re2
            target = _re2.sub(r'[<>:"/\\|?*\x00-\x1f]+', '_', target).strip().rstrip(' .')
            if not target or target.startswith('.'):
                self._j({'moved': 0, 'error': 'invalid name'})
                return
            # 合并：把 src_groups 的全部图片移到 target 目录
            moved = 0
            for sg in src_groups:
                if sg == target:
                    continue
                sd = resolve_group(self.server.root, sg)
                if not os.path.isdir(sd):
                    continue
                td = os.path.join(self.server.root, target)
                os.makedirs(td, exist_ok=True)
                for f in os.listdir(sd):
                    src = os.path.join(sd, f)
                    dst = os.path.join(td, f)
                    if os.path.exists(dst):
                        stem, ext = os.path.splitext(f)
                        dst = os.path.join(td, f"{stem}_{sg[:8]}{ext}")
                        suffix = 1
                        while os.path.exists(dst):
                            dst = os.path.join(td, f"{stem}_{sg[:8]}_{suffix}{ext}")
                            suffix += 1
                    shutil.move(src, dst)
                    moved += 1
                # 删空源夹
                try:
                    os.rmdir(sd)
                except OSError:
                    pass
            self._j({'moved': moved, 'target': target})


import shutil


_undo_buf = collections.deque(maxlen=10)


def _remember_deleted(group, face, fp):
    """删除前内存缓存文件内容（最多 10 张，进程内存，不落盘）"""
    try:
        with open(fp, 'rb') as f:
            data = f.read()
        _undo_buf.append({'group': group, 'face': face, 'data': data})
    except OSError:
        pass


_dedupe_state = {'running': False, 'phase': '', 'done': 0, 'total': 0, 'result': None}

_sort_state = {'running': False, 'group': '', 'by': '', 'done': 0, 'total': 0,
               'faces': [], 'metrics': [], 'error': None}
_sort_cache = {}   # (group, by) -> {'sig': ..., 'faces': [...], 'metrics': [...]}
_sort_gen = [0]     # 当前排序代数；被新排序顶掉的旧 worker 看到代数变了就自己退出（不落盘、不改状态）


# ── 最近用过的相册目录（侧边栏「最近」子项） ────────────────────────────────
# 存在 logs/ui-services/gallery-roots.json（运行时状态，不污染 workspace）。
# src/dst/aligned 这种"三元组"目录显示成「模型名 · src/dst」，方便一眼认出是哪个模型。

def _recents_path():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, 'logs', 'ui-services', 'gallery-roots.json')


def _model_name(workspace):
    """模型名：`workspace/model/<名字>_data.dat` 的主干（多份取最近改动的）。

    不能靠"model 下的子目录名"：那里放的是 `_pre-restart-*`、`*_autobackups`、`XSeg` 这些备份/子模型，
    模型本体是直接摊在 model 目录里的 `<名字>_<类型>_data.dat` + 若干 .pth。
    """
    model_dir = os.path.join(workspace, 'model')
    try:
        names = [f for f in os.listdir(model_dir)
                 if f.endswith('_data.dat') and not f.startswith('.')]
    except OSError:
        return ''
    if not names:
        return ''
    names.sort(key=lambda n: os.path.getmtime(os.path.join(model_dir, n)), reverse=True)
    return names[0][:-len('_data.dat')]


def album_stats(path):
    """相册根目录的统计：总张数 / 组数 / 顶层张数。

    侧边栏那个数字用 **总张数**（含各组），和用户的直觉一致：
    `data_src/aligned` 里即使残留一个空的 `faceid_group_new` 子夹，也是 2974 张、不是 1 组。
    是否标「· 分组」只看有没有**非空**子组。
    """
    try:
        top = len(_scan_files(path))
        subdirs = [e.name for e in _scan_dirs(path)]
    except OSError:
        return {'images': 0, 'top': 0, 'groups': 0, 'cards': 0}
    total, groups = top, 0
    for name in subdirs:
        if name.startswith('.'):            # .thumbs / .trash 之类不算组
            continue
        n = len(_scan_files(os.path.join(path, name)))
        if n:
            groups += 1
            total += n
    return {'images': total, 'top': top, 'groups': groups,
            'cards': groups + (1 if top else 0)}


def root_label(path):
    """目录的显示名。`.../<data_src|data_dst>/aligned` → 「模型名 · src/dst」。"""
    path = os.path.abspath(str(path))
    parts = path.replace('\\', '/').rstrip('/').split('/')
    if len(parts) >= 3 and parts[-1].lower() == 'aligned' and parts[-2].lower() in ('data_src', 'data_dst'):
        workspace = os.path.dirname(os.path.dirname(path))
        side = 'src' if parts[-2].lower() == 'data_src' else 'dst'
        model = _model_name(workspace)
        return '%s · %s' % (model, side) if model else '%s · %s' % (os.path.basename(workspace) or 'workspace', side)
    base = os.path.basename(path.rstrip('\\/')) or path
    if album_stats(path)['groups'] > 0:
        return base + ' · 分组'
    return base


def root_parts(path):
    """侧栏条目用的短标签：三元组返回 (条目名, 小标题)。

    例如 `.../Shenbian/data_dst/aligned` → ('dst', '身份B_SAEHD')：
    模型名提到小标题里，条目只写 src/dst，避免「身份B_SAEHD · dst」在 232px 侧栏里折成两行。
    非三元组照旧用 root_label()，不带小标题。
    """
    path = os.path.abspath(str(path))
    parts = path.replace('\\', '/').rstrip('/').split('/')
    if len(parts) >= 3 and parts[-1].lower() == 'aligned' and parts[-2].lower() in ('data_src', 'data_dst'):
        workspace = os.path.dirname(os.path.dirname(path))
        side = 'src' if parts[-2].lower() == 'data_src' else 'dst'
        caption = _model_name(workspace) or os.path.basename(workspace) or 'workspace'
        return side, caption
    return root_label(path), ''


def recent_roots(limit=6):
    try:
        with open(_recents_path(), encoding='utf-8') as f:
            items = json.load(f)
    except (OSError, ValueError):
        return []
    out = []
    for it in items if isinstance(items, list) else []:
        path = (it or {}).get('path') if isinstance(it, dict) else None
        if not path or not os.path.isdir(path):
            continue
        out.append({'path': path, 'label': root_label(path) or it.get('label') or path, 'ts': it.get('ts')})
        if len(out) >= limit:
            break
    return out


def remember_root(path, keep=8):
    """把这次打开的根目录插到最前面（去重、限量、原子写）。"""
    try:
        path = os.path.abspath(str(path))
        if not os.path.isdir(path):
            return
        try:
            with open(_recents_path(), encoding='utf-8') as f:
                items = json.load(f)
        except (OSError, ValueError):
            items = []
        key = os.path.normcase(path)
        items = [it for it in items if isinstance(it, dict)
                 and os.path.normcase(it.get('path') or '') != key]
        items.insert(0, {'path': path, 'label': root_label(path),
                     'ts': datetime.datetime.now().strftime('%Y-%m-%dT%H:%M:%S')})
        items = items[:keep]
        target = _recents_path()
        os.makedirs(os.path.dirname(target), exist_ok=True)
        tmp = target + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(items, f, ensure_ascii=False)
        os.replace(tmp, target)
    except (OSError, ValueError):
        pass


def _cancel_sort(handler):
    """取消正在跑的排序：换一代，worker 看到代数变了就自己退出（不落盘、不改状态）。"""
    if _sort_state.get('running'):
        _sort_gen[0] += 1
        _sort_state.update(running=False, error='已取消', done=0)
        handler._j({'cancelled': True})
    else:
        handler._j({'cancelled': False})


def _sort_progress():
    """`/api/sort-status` 只回进度，不回 48k 张的 faces/metrics。

    带着整份结果回的话，这次轮询会变成 1MB+ 的响应：写得慢一点、或者浏览器把这条
    长响应掐断，前端就永远停在"排序中… 80%"那一屏，结果明明已经算完也看不到。
    真正的顺序由前端重开一次组（`/api/group/<组>`）去读，那里本来就带持久化的 sort。
    """
    out = {key: value for key, value in _sort_state.items()
           if key in ('running', 'group', 'by', 'done', 'total', 'error')}
    out['ready'] = (not _sort_state.get('running') and not _sort_state.get('error')
                    and bool(_sort_state.get('faces')))
    out['count'] = len(_sort_state.get('faces') or [])
    return out


def _cfg_sig(cfg):
    """set 的配置指纹：只有指纹相同的 set 才允许合并（开/关 eyes_mouth 这类会整体平移尺度）。"""
    if not isinstance(cfg, dict):
        return '{}'
    try:
        return json.dumps({k: cfg[k] for k in sorted(cfg)}, ensure_ascii=False, sort_keys=True)
    except Exception:
        return '{}'


def _load_merged_loss(gd, tau_days=2.0, max_sets=5, prefer_set=None, allow_unknown_cfg=False):
    """读该目录的 set，按「时间衰减加权」合并成一张表。

    - 只合并 cfg 相同的 set；`allow_unknown_cfg=True` 时把没有 cfg 的旧 v1 set 也并进来
      （本项目的 v1 只跑了两三天，且会在 meta 里如实报出并了几份）。
    - 权重 w = exp(-age/τ)，age 取 set 的 updated（天），τ 默认 7 天：上周的数据权重 ~0.37，
      两天前 ~0.75，几小时前 ~0.98。
    - 合并是纯算术（每张图的所有聚合量都自带计数）：
        n    = Σ n_i
        m    = Σ(n_i·m_i)/Σn_i           历史均值，按样本数加权
        ema  = Σ(w_i·ema_i)/Σw_i         近期均值，按 set 时间加权
        it   = max(it_i)                 最近一次被采样
        ds/em/mk = Σ(w_i·sum_i)/Σ(w_i·cnt_i)
    - `prefer_set` 给了且存在时，只用那一份（不合并），保持 API 语义可预测。

    返回 (newest_set_key, {name: {n,m,ema,it,ds,em,mk}}, meta)。
    """
    import time as _t
    import math as _m
    fp = os.path.join(gd, '.train_loss.json')
    try:
        with open(fp, encoding='utf-8') as f:
            doc = json.load(f)
    except Exception:
        return None, {}, {}
    sets = doc.get('sets') or {}
    if not sets:
        return None, {}, {}

    ordered = sorted(sets.items(), key=lambda kv: (kv[1].get('updated') or ''), reverse=True)[:max_sets]
    if prefer_set:
        if prefer_set not in sets:
            return None, {}, {}
        chosen = [(prefer_set, sets[prefer_set])]
    else:
        sig0 = _cfg_sig(ordered[0][1].get('cfg'))
        chosen = []
        for k, s in ordered:
            sig = _cfg_sig(s.get('cfg'))
            if sig == sig0 or (allow_unknown_cfg and sig == '{}'):
                chosen.append((k, s))

    now = _t.time()

    def _ts(sec):
        u = (sec or {}).get('updated') or ''
        for fmt in ('%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M:%S'):
            try:
                return _t.mktime(_t.strptime(u, fmt))
            except Exception:
                pass
        return None

    weighted = []
    for k, s in chosen:
        ts = _ts(s)
        age_d = ((now - ts) / 86400.0) if ts else 0.0
        w = _m.exp(-max(0.0, age_d) / max(0.1, tau_days))
        weighted.append((k, s.get('loss') or {}, w, int(s.get('iter') or 0)))
    if not weighted:
        return None, {}, {}
    W = sum(w for _, _, w, _ in weighted) or 1.0

    acc = {}
    for k, loss, w, _it in weighted:
        for name, rec in loss.items():
            if not isinstance(rec, dict):
                continue
            try:
                n = float(rec.get('n', 0) or 0)
            except Exception:
                n = 0.0
            if n <= 0:
                continue
            try:
                ema = float(rec['ema']) if rec.get('ema') is not None else float(rec.get('m', 0.0))
            except Exception:
                ema = 0.0
            try:
                m = float(rec.get('m', ema))
            except Exception:
                m = ema
            row = acc.get(name)
            if row is None:
                row = acc[name] = {'n': 0.0, 'mnum': 0.0, 'ea': 0.0, 'ew': 0.0, 'it': 0, 'parts': {}}
            row['n'] += n
            row['mnum'] += n * m
            row['ea'] += w * ema
            row['ew'] += w
            try:
                row['it'] = max(row['it'], int(rec.get('it', 0) or 0))
            except Exception:
                pass
            for key in ('ds', 'em', 'mk'):
                pr = rec.get(key)
                if not (isinstance(pr, (list, tuple)) and len(pr) == 2):
                    continue
                try:
                    cnt = float(pr[1])
                    tot = float(pr[0]) * cnt
                except Exception:
                    continue
                if cnt <= 0:
                    continue
                slot = row['parts'].setdefault(key, [0.0, 0.0])
                slot[0] += w * tot
                slot[1] += w * cnt

    out = {}
    for name, row in acc.items():
        n = row['n']
        rec = {'n': int(round(n)),
               'm': round(row['mnum'] / n if n else 0.0, 6),
               'ema': round(row['ea'] / row['ew'] if row['ew'] else 0.0, 6),
               'it': row['it']}
        for key, (s_, c_) in row['parts'].items():
            if c_ > 0:
                rec[key] = [round(s_ / c_, 6), int(round(c_))]
        out[name] = rec

    meta = {
        'merged_sets': len(weighted),
        'weights': [(k, round(w / W, 3)) for k, _, w, _ in weighted],
        'newest': weighted[0][0],
        'updated': (chosen[0][1].get('updated') if chosen else None),
        'iter': max([i for _, _, _, i in weighted] or [0]),
        'tau_days': tau_days,
    }
    return weighted[0][0], out, meta


def _loss_sig(gd):
    """loss 排序的缓存签名：用 .train_loss.json 的 mtime/size（目录 mtime 不会因文件内容变化）。"""
    try:
        import os as _os
        st = _os.stat(_os.path.join(gd, '.train_loss.json'))
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return (0, 0)


def _sort_prune(state, keep_names):
    """把缓存的排序状态限制到 keep_names（保序不变）。

    state 里的 faces / metrics / ns / raw / ema 是并行数组，不能只删 faces。
    返回新状态；如果没有任何条目被删，返回 None。
    """
    faces = state.get('faces') or []
    if not faces:
        return None
    keep = set(keep_names)
    idx = [i for i, name in enumerate(faces) if name in keep]
    if len(idx) == len(faces):
        return None
    out = dict(state)
    out['faces'] = [faces[i] for i in idx]
    for key in ('metrics', 'ns', 'raw', 'ema'):
        seq = state.get(key)
        if not isinstance(seq, list):
            continue
        if len(seq) == len(faces):
            out[key] = [seq[i] for i in idx]
        else:
            out.pop(key, None)      # 长度对不上就别留错位数据，宁可没有 metric
    return out


def _sort_covers(state, names):
    """当前文件集合是否仍被缓存覆盖（只有删除，没有新增）。"""
    cached = set(state.get('faces') or [])
    return bool(cached) and set(names) <= cached


def _group_sig(gd):
    """组内容签名：文件数 + 目录 mtime（增删文件即失效）"""
    try:
        st = os.stat(gd)
        n = sum(1 for x in os.listdir(gd) if x.lower().endswith(('.png', '.jpg', '.jpeg')))
        return (n, st.st_mtime_ns)
    except OSError:
        return (0, 0)


def _sort_worker(root, group, by, set_key='', gen=0, ref='', model='r50'):
    try:
        _sort_worker_inner(root, group, by, set_key, gen, ref, model)
    except Exception as e:
        # 兜底：连"列目录/import cv2"这种前置步骤失败也要收尾。否则 _sort_state 停在
        # running=True，前端永远转「正在读取训练 loss…」，连错误都看不到（2026-10-21 实测过）。
        if gen == _sort_gen[0]:
            _sort_state.update(running=False, error=str(e))


def _sort_worker_inner(root, group, by, set_key='', gen=0, ref='', model='r50'):
    import numpy as _np
    import cv2 as _cv2
    gd = resolve_group(root, group)
    faces = sorted(x for x in os.listdir(gd) if x.lower().endswith(('.png', '.jpg', '.jpeg')))
    if gen != _sort_gen[0]:
        return
    if not faces:
        # 目录里一张图都没有（常见于把相册根指到"grouped 目录"后又去排它的根）：
        # 以前会算出一个空顺序写进 .gallery-sort.json，界面看起来就是"点了没反应"。
        raise RuntimeError('这个目录里没有图片，没得排')
    _sort_state.update(group=group, by=by, set=set_key, total=len(faces))
    try:
        vals = []
        loss_mode = False
        merge_info = None
        if by == 'loss':
            _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            if _root not in sys.path:
                sys.path.insert(0, _root)
            _k, table, _meta2 = _load_merged_loss(gd, prefer_set=(set_key or None))
            if not table:
                raise RuntimeError('该目录没有可用的 .train_loss.json（训练记录未生成或为空）')
            merge_info = _meta2
            # ── loss 排序口径 ────────────────────────────────────────────────
            # 直接按 raw m 排会被「只抽到过一两次」的图污染：DST 上 n 中位数 = 2，
            # 榜前 1000 名里 98% 是 n<=3 的一次性抽样，榜首能到 2.29 而正常水平 0.35。
            # 两份修正（不丢信息，raw m 照旧给前端）：
            #   1) 收缩均值 score = (n*m + K*m0) / (n + K)   —— n 越小越向全局均值收敛
            #   2) 采样次数分层：n >= MIN_N 进 A 层排前面，n < MIN_N 垫后（层内仍按 score）
            # 想看原始值：前端角标显示 score，hover 里给 m/n。
            K = 5.0
            MIN_N = 5
            recs = []
            for fn in faces:
                rec = table.get(fn)
                if isinstance(rec, dict):
                    try:
                        m = float(rec.get('m', -1.0))
                        n = int(rec.get('n', 0) or 0)
                        ema = rec.get('ema')
                        ema = float(ema) if ema is not None else m
                    except Exception:
                        m, n, ema = -1.0, 0, -1.0
                else:
                    m, n, ema = -1.0, 0, -1.0
                recs.append((fn, m, n, ema))
            _valid = [m for _, m, _, _ in recs if m >= 0]
            m0 = (sum(_valid) / len(_valid)) if _valid else 0.0
            for fn, m, n, ema in recs:
                if m < 0:
                    vals.append((fn, -1.0, n, m, 1, m))
                else:
                    # 排序信号用 ema（「现在多难」）；老记录没有 ema 时回落 m
                    sig = ema if ema >= 0 else m
                    vals.append((fn, (n * sig + K * m0) / (n + K), n, m,
                                 0 if n >= MIN_N else 1, sig))
            vals.sort(key=lambda t: (t[4], -t[1]))
            loss_mode = True
            _sort_state['done'] = len(faces)
        elif by == 'refcheck':
            # 参考脸/质心相似度：复用 ArcFace（同 faceid 一套口径），最像的排前面。
            # ref 为空 = 用整组迭代截尾质心（比单张参考稳，实测中位分高 0.14）。
            _ref = (ref or '').strip()
            embs = _arc_dir_embeddings(gd, model, lambda n: _sort_state.__setitem__('done', n))
            if not embs:
                raise RuntimeError('没有可用的 embedding（图片读取失败）')
            names = list(embs)
            M = _np.stack([embs[n] for n in names])
            if _ref and _ref in embs:
                ref_emb = embs[_ref]
            elif _ref:
                ref_emb = _arc_embed(os.path.join(gd, _ref), model)
            else:
                c = M.mean(axis=0)
                c = c / (_np.linalg.norm(c) + 1e-8)
                for _ in range(3):
                    s0 = M @ c
                    sel = s0 >= _np.percentile(s0, 15)
                    if sel.sum() < 8:
                        break
                    c = M[sel].mean(axis=0)
                    c = c / (_np.linalg.norm(c) + 1e-8)
                ref_emb = c
            if ref_emb is None:
                raise RuntimeError('参考图读取失败')
            sims = M @ ref_emb
            vals = [(n, float(s)) for n, s in zip(names, sims)]
            have = set(names)
            # 读不出 embedding 的脸不丢，垫在最后
            vals += [(f, -1.0) for f in faces if f not in have]
            _sort_state['done'] = len(faces)
        elif by == 'hist':
            hists = []
            for i, fn in enumerate(faces):
                if gen != _sort_gen[0]:
                    return                                   # 被新的排序顶掉了
                try:
                    img = _cv2.imdecode(_np.fromfile(os.path.join(gd, fn), dtype=_np.uint8), _cv2.IMREAD_GRAYSCALE)
                except Exception:
                    img = None
                if img is None:
                    hists.append((fn, None))
                else:
                    hh = _cv2.calcHist([img], [0], None, [64], [0, 256]).flatten()
                    hists.append((fn, hh / (hh.sum() + 1e-8)))
                _sort_state['done'] = i + 1
            valid = [hh for _, hh in hists if hh is not None]
            # 一次算完所有图与"平均直方图"的相关系数：原来每张图调一次 np.corrcoef，
            # 48k 张光这一圈就要 2 分钟（这是直方图排序比模糊度慢一倍的主因）。
            corr = None
            if valid:
                H = _np.asarray(valid, dtype=_np.float64)          # N × 64
                mean = H.mean(0)
                Hc = H - H.mean(1, keepdims=True)
                mc = mean - mean.mean()
                den = _np.linalg.norm(Hc, axis=1) * _np.linalg.norm(mc)
                with _np.errstate(invalid='ignore', divide='ignore'):
                    corr = (Hc @ mc) / _np.where(den > 0.0, den, 1.0)
            seq = iter(corr) if corr is not None else None
            for fn, hh in hists:
                if hh is None or seq is None:
                    vals.append((fn, 0.0))
                    continue
                c = float(next(seq))
                vals.append((fn, 0.0 if _np.isnan(c) else c))
        else:
            for i, fn in enumerate(faces):
                if gen != _sort_gen[0]:
                    return
                try:
                    img = _cv2.imdecode(_np.fromfile(os.path.join(gd, fn), dtype=_np.uint8), _cv2.IMREAD_GRAYSCALE)
                except Exception:
                    img = None
                vals.append((fn, 0.0 if img is None else float(_cv2.Laplacian(img, _cv2.CV_64F).var())))
                _sort_state['done'] = i + 1
        if by == 'refcheck':
            vals.sort(key=lambda x: -x[1])  # 参考脸相似度：最像的在前
            faces_out = [x for x, _ in vals]
            metrics_out = [round(v, 4) for _, v in vals]
            ns_out = raw_out = ema_out = None
        elif not loss_mode:
            vals.sort(key=lambda x: x[1])   # blur/hist 小的在前
            faces_out = [x for x, _ in vals]
            metrics_out = [round(v, 4) for _, v in vals]
            ns_out = raw_out = ema_out = None
        else:
            faces_out = [t[0] for t in vals]
            metrics_out = [round(t[1], 4) for t in vals]
            ns_out = [t[2] for t in vals]
            raw_out = [round(t[3], 4) for t in vals]
            ema_out = [round(t[5], 4) for t in vals]
        # 先落盘、再取签名：写 .gallery-sort.json 会改目录 mtime，而模糊度/直方图的
        # 签名用的正是目录 mtime——顺序反了，缓存下一次必然判自己失效（实测会重算 15 分钟）。
        if gen != _sort_gen[0]:
            return                                   # 算完但已被顶掉：不落盘、不改状态
        state = dict(by=by, set=set_key, faces=faces_out, metrics=metrics_out,
                     ns=ns_out, raw=raw_out, ema=ema_out, merge=merge_info,
                     sig=(_loss_sig(gd) if by == 'loss' else None))
        save_sort(gd, state)
        if state['sig'] is None:
            state['sig'] = _group_sig(gd)       # 取写盘之后的目录 mtime
        _sort_cache[(os.path.normcase(os.path.realpath(gd)), by, set_key, ref, model)] = state
        if gen != _sort_gen[0]:
            return
        _sort_state.update(running=False, faces=faces_out, metrics=metrics_out,
                           ns=ns_out, raw=raw_out, ema=ema_out, merge=merge_info)
    except Exception as e:
        _sort_state.update(running=False, error=str(e))



_ref_state = {'running': False, 'phase': '', 'done': 0, 'total': 0, 'result': None}
_arc_sess = [None]
_fan_sess = [None]
_lm_cache = {}


def _fan_landmarks(fp):
    """无 dFLd 时的兑底：FAN onnx 现场检测 68 点（返回 (pts, w, h, 'fan') 或 None）"""
    import numpy as _np
    import cv2 as _cv2
    try:
        buf = _np.fromfile(fp, dtype=_np.uint8)
        img = _cv2.imdecode(buf, _cv2.IMREAD_COLOR)
    except Exception:
        return None
    if img is None:
        return None
    h, w = img.shape[:2]
    import hashlib as _hl
    try:
        ck = 'lm_' + _hl.md5(fp.encode('utf-8', 'surrogatepass')).hexdigest() + f'_{w}x{h}_{int(os.path.getmtime(fp))}'
        if ck in _lm_cache:
            return _lm_cache[ck]
    except OSError:
        ck = None
    try:
        if _fan_sess[0] is None:
            import onnxruntime as _ort
            mp = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'modelhub', 'onnx', 'FAN', '2DFAN.onnx')
            _fan_sess[0] = _ort.InferenceSession(mp, providers=['CPUExecutionProvider'])
        center = _np.array([w / 2.0, h / 2.0], dtype=_np.float32)
        scale = max(w, h) / 195.0
        h2 = 200.0 * scale
        sx = 256.0 / h2
        tx = 256.0 * (-center[0] / h2 + 0.5)
        ty = 256.0 * (-center[1] / h2 + 0.5)
        m = _np.array([[sx, 0, tx], [0, sx, ty]], dtype=_np.float32)
        crop = _cv2.warpAffine(img, m, (256, 256), flags=_cv2.INTER_LINEAR)
        rgb = _cv2.cvtColor(crop, _cv2.COLOR_BGR2RGB)
        x = (rgb.astype(_np.float32) / 255.0).transpose(2, 0, 1)[None]
        s = _fan_sess[0]
        pred = s.run(None, {s.get_inputs()[0].name: x})[0]
        a = pred[0]
        ch, ah, aw = a.shape
        flat = a.reshape((ch, ah * aw))
        idx = flat.argmax(1)
        # heatmap 是 64×64 网格，反变换用 heatmap 分辨率（不是 256）
        sx64 = float(aw) / h2
        tx64 = float(aw) * (-center[0] / h2 + 0.5)
        ty64 = float(aw) * (-center[1] / h2 + 0.5)
        pts = []
        for i in range(ch):
            pX = int(idx[i] % aw)
            pY = int(idx[i] // aw)
            cx = pX + 0.5
            cy = pY + 0.5
            ox = float((cx - tx64) / sx64)
            oy = float((cy - ty64) / sx64)
            pts.append([ox, oy])
        res = (pts, w, h, 'fan')
        if ck:
            if len(_lm_cache) > 4000:
                _lm_cache.clear()
            _lm_cache[ck] = res
        return res
    except Exception:
        return None


_ARC_MODELS = {'r50': 'w600k_r50.onnx', 'mbf': 'w600k_mbf.onnx'}
_ARC_SESSIONS = {}
_ARC_EMB_CACHE = {}


def _arc_session(model='r50'):
    """按模型取 ONNX session（CPU 推理：小模型上 GPU 反而慢，也不抢训练显存）"""
    if model not in _ARC_SESSIONS:
        import onnxruntime as _ort
        fn = _ARC_MODELS.get(model, _ARC_MODELS['r50'])
        mp = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          'modelhub', 'onnx', 'ArcFace', fn)
        so = _ort.SessionOptions()
        so.intra_op_num_threads = 10
        _ort.set_default_logger_severity(3)
        _ARC_SESSIONS[model] = _ort.InferenceSession(mp, so, providers=['CPUExecutionProvider'])
    return _ARC_SESSIONS[model]


def _arc_embed(fp, model='r50'):
    """ArcFace 512 维归一化 embedding（模型可选，进程内缓存）"""
    import numpy as _np
    import cv2 as _cv2
    key = (model, fp)
    if key in _ARC_EMB_CACHE:
        return _ARC_EMB_CACHE[key]
    try:
        buf = _np.fromfile(fp, dtype=_np.uint8)
        img = _cv2.imdecode(buf, _cv2.IMREAD_COLOR)
    except Exception:
        return None
    if img is None:
        return None
    rs = _cv2.resize(img, (112, 112))
    rgb = _cv2.cvtColor(rs, _cv2.COLOR_BGR2RGB)
    x = (rgb.astype(_np.float32) / 255.0 - 0.5) / 0.5
    x = _np.transpose(x, (2, 0, 1))[None]
    s = _arc_session(model)
    emb = s.run(None, {s.get_inputs()[0].name: x})[0].flatten()
    v = emb / (_np.linalg.norm(emb) + 1e-8)
    _ARC_EMB_CACHE[key] = v
    return v


def _arc_dir_embeddings(gd, model='r50', on_progress=None):
    """整目录 embedding：.arcemb_<模型>.npz 增量缓存（第二次排序秒出）"""
    import numpy as _np
    faces = sorted(f for f in os.listdir(gd) if f.lower().endswith(('.png', '.jpg', '.jpeg')))
    cache_path = os.path.join(gd, '.arcemb_%s.npz' % model)
    cache = {}
    if os.path.exists(cache_path):
        try:
            with _np.load(cache_path) as z:
                cache = {k: z[k] for k in z.files}
        except Exception:
            cache = {}
    embs = {}
    added = 0
    for i, fn in enumerate(faces):
        e = cache.get(fn)
        if e is None:
            e = _arc_embed(os.path.join(gd, fn), model)
            if e is not None:
                added += 1
        if e is not None:
            embs[fn] = e
        if on_progress:
            on_progress(i + 1)
    if added:
        try:
            _np.savez_compressed(cache_path, **embs)
        except Exception:
            pass
    return embs


def _refcheck_worker(root, group, ref_face, threshold):
    try:
        import numpy as _np
        gd = resolve_group(root, group)
        ref_emb = _arc_embed(os.path.join(gd, ref_face))
        if ref_emb is None:
            _ref_state.update(running=False, phase='error', result={'error': '参考图读取失败'})
            return
        faces = sorted(f for f in os.listdir(gd) if f.lower().endswith(('.png', '.jpg', '.jpeg')))
        _ref_state.update(running=True, phase='checking', done=0, total=len(faces), result=None)
        mismatch = []
        matched = 0
        for i, fn in enumerate(faces):
            emb = _arc_embed(os.path.join(gd, fn))
            if emb is not None:
                sim = float(_np.dot(ref_emb, emb))
                if sim < threshold:
                    mismatch.append(fn)
                else:
                    matched += 1
            _ref_state['done'] = i + 1
        _ref_state.update(running=False, phase='done', result={
            'mismatch': mismatch, 'matched': matched, 'ref': ref_face, 'threshold': threshold, 'group': group})
    except Exception as e:
        _ref_state.update(running=False, phase='error', result={'error': str(e)})


def _dedupe_worker(root, group, threshold):
    import cv2 as _cv2
    import numpy as _np
    try:
        gd = resolve_group(root, group)
        faces = sorted(f for f in os.listdir(gd) if f.lower().endswith(('.png', '.jpg', '.jpeg')))
        total = len(faces)
        _dedupe_state.update(running=True, phase='hashing', done=0, total=total, result=None)
        hs = []
        for i, fn in enumerate(faces):
            fp = os.path.join(gd, fn)
            img = None
            try:
                buf = _np.fromfile(fp, dtype=_np.uint8)
                img = _cv2.imdecode(buf, _cv2.IMREAD_COLOR)
            except Exception:
                img = None
            h = None
            if img is not None:
                gray = _cv2.cvtColor(img, _cv2.COLOR_BGR2GRAY)
                rs = _cv2.resize(gray, (32, 32), interpolation=_cv2.INTER_AREA)
                low = _cv2.dct(_np.float32(rs))[:8, :8]
                h = (low > _np.mean(low)).astype(int).flatten()
            hs.append((fn, h))
            _dedupe_state['done'] = i + 1
        _dedupe_state['phase'] = 'comparing'
        parent = list(range(len(hs)))

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for i in range(len(hs)):
            if hs[i][1] is None:
                continue
            for j in range(i + 1, len(hs)):
                if hs[j][1] is None:
                    continue
                dist = int(_np.sum(hs[i][1] != hs[j][1]))
                if (64 - dist) / 64.0 >= threshold:
                    ri, rj = find(i), find(j)
                    if ri != rj:
                        parent[ri] = rj
            _dedupe_state['done'] = i + 1
        clusters = {}
        for i in range(len(hs)):
            if hs[i][1] is None:
                continue
            clusters.setdefault(find(i), []).append(hs[i][0])
        dupes = []
        out_groups = []
        for members in clusters.values():
            if len(members) > 1:
                out_groups.append({'keep': members[0], 'dupes': members[1:]})
                dupes.extend(members[1:])
        _dedupe_state.update(running=False, phase='done', result={
            'group': group, 'total_images': total, 'dupes_total': len(dupes),
            'dupe_groups': len(out_groups), 'groups': out_groups})
        try:
            with open(os.path.join(root, '.dedupe_result.json'), 'w', encoding='utf-8') as fh:
                json.dump(_dedupe_state['result'], fh, ensure_ascii=False)
        except Exception:
            pass
    except Exception as e:
        _dedupe_state.update(running=False, phase='error', result={'error': str(e)})


def _jpg_size(data, start=2):
    """从 JPEG 头解析 (宽, 高)，失败返回 None。"""
    import struct as _struct
    pos = start
    while pos + 9 <= len(data):
        if data[pos] != 0xFF:
            pos += 1
            continue
        m = data[pos + 1]
        if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h = _struct.unpack('>H', data[pos + 5:pos + 7])[0]
            w = _struct.unpack('>H', data[pos + 7:pos + 9])[0]
            return (w, h)
        if m in (0xD8, 0xD9):
            pos += 2
            continue
        if pos + 4 > len(data):
            return None
        seg_len = _struct.unpack('>H', data[pos + 2:pos + 4])[0]
        pos += 2 + seg_len
    return None


_MASK_PNG_CACHE = {'key': None, 'b64': ''}


def _read_xseg_mask_png(path, size=192):
    """把对齐图内嵌的 xseg 遮罩压成 size×size 的灰度 PNG（base64）。

    相册缩略图只有一两百像素，没必要回传 512² 的原图；
    按 (mtime, size) 缓存一份，翻页时不会重复解码。
    """
    try:
        st = os.stat(path)
        key = (path, st.st_mtime_ns, st.st_size, size)
    except OSError:
        return ''
    if _MASK_PNG_CACHE['key'] == key:
        return _MASK_PNG_CACHE['b64']
    try:
        import base64
        import numpy as _np
        import cv2 as _cv2
        from DFLIMG import DFLIMG
        img = DFLIMG.load(path)
        if img is None or not getattr(img, 'has_xseg_mask', lambda: False)():
            return ''
        mask = img.get_xseg_mask()
        arr = _np.asarray(mask, dtype=_np.float32)
        if arr.ndim == 3:
            arr = arr[:, :, 0]
        arr = (_np.clip(arr, 0.0, 1.0) * 255.0).astype(_np.uint8)
        if arr.size == 0:
            return ''
        arr = _cv2.resize(arr, (int(size), int(size)), interpolation=_cv2.INTER_AREA)
        ok, buf = _cv2.imencode('.png', arr)
        if not ok:
            return ''
        b64 = base64.b64encode(buf.tobytes()).decode('ascii')
    except Exception:
        return ''
    _MASK_PNG_CACHE['key'] = key
    _MASK_PNG_CACHE['b64'] = b64
    return b64


def _read_dfld_landmarks(fp):
    """读取已嵌入图片的人脸标记点，返回 (landmarks, 原图宽, 原图高) 或 None。

    两种容器，同一份 pickle 结构（dict 里带 landmarks / 宽高）：
      · PNG —— 私有块 dFLd
      · JPG —— APP15 段（0xEF），JFIF APP0 之后
    都是存好的数据，不需要重新推理。
    """
    import pickle as _pickle
    import struct as _struct
    try:
        with open(fp, 'rb') as f:
            data = f.read()

        # ---- JPG：APP15 段 ----
        if data[:2] == b'\xff\xd8':
            pos = 2
            while pos + 4 <= len(data):
                if data[pos] != 0xFF:
                    break
                marker = data[pos + 1]
                if marker in (0xD8, 0xD9):
                    pos += 2
                    continue
                if marker == 0xDA:      # SOS，之后是扫描数据
                    break
                seg_len = _struct.unpack('>H', data[pos + 2:pos + 4])[0]
                if marker == 0xEF:
                    seg = data[pos + 4:pos + 2 + seg_len]
                    try:
                        d = _pickle.loads(seg)
                    except Exception:
                        return None
                    lms = d.get('landmarks') if isinstance(d, dict) else None
                    if lms is None:
                        return None
                    if hasattr(lms, 'tolist'):
                        lms = lms.tolist()
                    # 原图宽高：优先用 dict 里记录的，缺失则取图片自身
                    ow = d.get('w') or d.get('width') or 0
                    oh = d.get('h') or d.get('height') or 0
                    if not ow or not oh:
                        ow, oh = _jpg_size(data, pos + 2 + seg_len) or (0, 0)
                    return (lms, int(ow), int(oh))
                pos += 2 + seg_len
            return None

        # ---- PNG：dFLd 块 ----
        if not data.startswith(b'\x89PNG\r\n\x1a\n'):
            return None
        ow = _struct.unpack('>I', data[16:20])[0]
        oh = _struct.unpack('>I', data[20:24])[0]
        pos = 8
        while pos + 8 <= len(data):
            ln = _struct.unpack('>I', data[pos:pos + 4])[0]
            ctype = data[pos + 4:pos + 8]
            if ctype == b'IDAT':
                return None
            if ctype == b'dFLd':
                d = _pickle.loads(data[pos + 8:pos + 8 + ln])
                lms = d.get('landmarks')
                if lms is None:
                    return None
                if hasattr(lms, 'tolist'):
                    lms = lms.tolist()
                return (lms, ow, oh)
            pos += 12 + ln
    except Exception:
        return None
    return None


def thumb_bytes(fp, root, key, size=320):
    """读取或生成 320px JPEG 缩略图，原子缓存到 <root>/.thumbs/<key>.jpg"""
    cache_dir = os.path.join(root, '.thumbs')
    cp = os.path.join(cache_dir, key + '.jpg')
    if os.path.isfile(cp):
        try:
            os.utime(cp, None)
        except OSError:
            pass
        with open(cp, 'rb') as f:
            return f.read()
    import io
    from PIL import Image
    with Image.open(fp) as im:
        im = im.convert('RGB')
        im.thumbnail((size, size))
        buf = io.BytesIO()
        im.save(buf, 'JPEG', quality=82)
        data = buf.getvalue()
    os.makedirs(cache_dir, exist_ok=True)
    tmp = cp + f'.{os.getpid()}.tmp'
    with open(tmp, 'wb') as f:
        f.write(data)
    os.replace(tmp, cp)
    return data


def _cleanup_thumbs(root, max_bytes=200 * 1024 * 1024, ttl_days=7):
    """缓存维护：删超期未访问 + 超配额时按最旧淘汰"""
    import time as _time
    td = os.path.join(root, '.thumbs')
    if not os.path.isdir(td):
        return
    now = _time.time()
    removed = 0
    freed = 0
    entries = []
    for fn in os.listdir(td):
        fp = os.path.join(td, fn)
        if not os.path.isfile(fp):
            continue
        try:
            st = os.stat(fp)
        except OSError:
            continue
        if now - st.st_mtime > ttl_days * 86400:
            try:
                os.remove(fp)
                removed += 1
                freed += st.st_size
            except OSError:
                pass
        else:
            entries.append((st.st_mtime, st.st_size, fp))
    total = sum(e[1] for e in entries)
    if total > max_bytes:
        entries.sort()
        for mt, sz, fp in entries:
            if total <= max_bytes:
                break
            try:
                os.remove(fp)
                removed += 1
                freed += sz
                total -= sz
            except OSError:
                pass
    if removed:
        print(f'[thumbs] 清理 {removed} 个缓存，释放 {freed / 1048576:.1f} MB', flush=True)


def _start_thumbs_maintenance(root):
    def _loop():
        import time as _time
        while True:
            try:
                _cleanup_thumbs(root)
            except Exception:
                pass
            _time.sleep(24 * 3600)
    threading.Thread(target=_loop, daemon=True).start()


def _prebuild_one(args):
    fp, root, key = args
    try:
        thumb_bytes(fp, root, key)
        return 1
    except Exception:
        return 0


def prebuild_thumbs(root, workers=None):
    """批量生成 .thumbs 缓存（key 与 /api/face|thumb 完全一致）。"""
    import hashlib
    from multiprocessing import Pool
    jobs = []
    groups = []
    for name in sorted(os.listdir(root)):
        gd = os.path.join(root, name)
        if os.path.isdir(gd) and not name.startswith('.'):
            groups.append((name, gd))
    root_imgs = [x for x in os.listdir(root)
                 if x.lower().endswith(('.png', '.jpg', '.jpeg')) and os.path.isfile(os.path.join(root, x))]
    if root_imgs:
        groups.insert(0, ('.', root))
    for gname, gd in groups:
        imgs = sorted(x for x in os.listdir(gd) if x.lower().endswith(('.png', '.jpg', '.jpeg')))
        if not imgs:
            continue
        jobs.append((os.path.join(gd, imgs[0]), root, 'thumb_' + gname))
        for fn in imgs:
            key = 'face_' + hashlib.md5((gname + '/' + fn).encode('utf-8', 'surrogatepass')).hexdigest()
            jobs.append((os.path.join(gd, fn), root, key))
    if not jobs:
        print('[prebuild] 没有图片')
        return 0
    workers = workers or max(2, (os.cpu_count() or 4) - 1)
    print(f'[prebuild] {len(jobs)} 张缩略图，{workers} 进程 …', flush=True)
    import time as _time
    t0 = _time.time()
    done = 0
    with Pool(processes=workers) as pool:
        for i, n in enumerate(pool.imap_unordered(_prebuild_one, jobs, chunksize=32), 1):
            done += n
            if i % 500 == 0 or i == len(jobs):
                el = _time.time() - t0
                rate = i / el if el else 0
                print(f'[prebuild] {i}/{len(jobs)}  成功 {done}  {rate:.0f} 张/s  剩余约 {max(0,(len(jobs)-i)/rate):.0f}s', flush=True)
    print(f'[prebuild] 完成，用时 {_time.time()-t0:.1f}s', flush=True)
    return done


def _kill_existing_instances():
    """杀掉已存在的 faceid_browser 实例（固定单实例，防多服务并存）"""
    import subprocess as _sp
    me = os.getpid()
    try:
        out = _sp.check_output(
            ['powershell', '-NoProfile', '-Command',
             "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
             "Where-Object { $_.CommandLine -match 'faceid_browser' } | "
             "ForEach-Object { $_.ProcessId }"],
            timeout=15).decode()
        pids = [int(x) for x in out.split() if x.isdigit()]
    except Exception:
        pids = []
    for pid in pids:
        if pid == me:
            continue
        try:
            _sp.run(['taskkill', '/PID', str(pid), '/T', '/F'], capture_output=True)
        except Exception:
            pass
    if pids:
        import time as _t
        _t.sleep(1.5)


def main():
    ap = argparse.ArgumentParser(description='FaceID 分组浏览器')
    ap.add_argument('--root', required=True, help='含 faceid_group_xxx 子夹的目录')
    ap.add_argument('--port', type=int, default=8104)
    ap.add_argument('--prebuild-thumbs', action='store_true', help='启动前批量预热缩略图缓存（大库首刷更快）')
    ap.add_argument('--no-register', action='store_true',
                    help='测试/临时实例：不写服务登记表、不杀其它实例、不开浏览器')
    ap.add_argument('--workers', type=int, default=None, help='预热进程数（默认 CPU-1）')
    a = ap.parse_args()

    root = os.path.abspath(a.root)
    if not os.path.isdir(root):
        sys.exit(f'目录不存在: {root}')

    if getattr(a, 'prebuild_thumbs', False):
        prebuild_thumbs(root, a.workers)
    if not getattr(a, 'no_register', False):
        _kill_existing_instances()

    if not getattr(a, 'no_register', False):
        try:
            from WebUI import service_registry as _reg
            if _reg.port_open(a.port):
                raise SystemExit(f'端口 {a.port} 已被占用（大概率是另一个相册实例）；用 --port 换一个')
        except SystemExit:
            raise
        except Exception:
            pass
    from WebUI import lan_access
    server = ThreadingHTTPServer((lan_access.listen_host(), a.port), Handler)
    server.root = root
    # 登记真实端口：其它界面的侧边栏从这里跳到相册（端口不写死）。
    # 临时实例（--no-register）不登记：否则它退出后会留下一条死记录，
    # 把真正在跑的那个从登记表里挤掉（实测网关因此回 503「启动后没有登记端口」）。
    if not getattr(a, 'no_register', False):
        try:
            import sys as _sys
            _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            if _root not in _sys.path:
                _sys.path.insert(0, _root)
            from WebUI import service_registry as _services
            _services.record('gallery', server.server_port, os.getpid(), source='faceid_browser')
        except Exception:
            pass
        try:
            remember_root(root)      # 侧边栏「最近」用：启动即登记（--no-register 的临时实例不记）
        except Exception:
            pass
    _start_thumbs_maintenance(root)
    print(f'[faceid_browser] http://127.0.0.1:{a.port}  root={root}')
    if not getattr(a, 'no_register', False):
        import webbrowser
        threading.Timer(1.0, lambda: webbrowser.open(f'http://127.0.0.1:{a.port}')).start()
    server.serve_forever()


if __name__ == '__main__':
    import sys
    main()
