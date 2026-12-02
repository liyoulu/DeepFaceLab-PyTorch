#!/usr/bin/env python3
"""
page_FlitGame - 样本筛选页面（模块）
提供后端函数和 HTML 模板，供 page_trainer 导入使用。
也可独立运行（python -m WebUI.page_flit_game）。
"""
import argparse
import base64
import json
import time
import cv2
import numpy as np
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
from urllib.parse import urlparse, parse_qs

# ------------------------------------------------------------------
# 后端逻辑（公开接口，page_trainer 导入使用）
# ------------------------------------------------------------------

WORKSPACE = 'workspace'


def scan_aligned_dirs(workspace=None):
    """扫描 workspace 下所有 aligned 目录，返回 [{path, name, count}]"""
    ws = Path(workspace or WORKSPACE).resolve()
    dirs = []
    if not ws.exists():
        return dirs
    for p in ws.rglob('aligned'):
        if p.is_dir() and p.parent.parent == ws:
            files = sorted([f for f in p.iterdir()
                           if f.suffix.lower() in ('.jpg', '.jpeg', '.png')])
            dirs.append({
                'path': str(p),
                'name': str(p.relative_to(ws)),
                'count': len(files),
            })
    return dirs


def list_samples(dir_path, offset, count):
    """返回从 offset 开始的 count 个样本（base64 512x512 JPEG）。"""
    p = Path(dir_path)
    files = sorted([f for f in p.iterdir()
                    if f.suffix.lower() in ('.jpg', '.jpeg', '.png')])
    total = len(files)
    selected = files[offset:offset + count]

    samples = []
    for f in selected:
        try:
            img_array = np.fromfile(str(f), dtype=np.uint8)
            img = cv2.imdecode(img_array, cv2.IMREAD_COLOR)
            if img is None:
                continue
            if img.shape[0] != 512 or img.shape[1] != 512:
                img = cv2.resize(img, (512, 512))
            ok, jpg = cv2.imencode('.jpg', img, [cv2.IMWRITE_JPEG_QUALITY, 85])
            if ok:
                samples.append({
                    'filename': f.name,
                    'path': str(f),
                    'data': base64.b64encode(jpg.tobytes()).decode(),
                })
        except Exception:
            continue

    return samples, total


def move_to_trash(file_paths):
    """移动文件到 aligned_trash 目录，返回成功移动的数量。"""
    moved = 0
    for fp_str in file_paths:
        fp = Path(fp_str)
        if not fp.exists():
            continue
        trash_dir = fp.parent.parent / (fp.parent.name + '_trash')
        trash_dir.mkdir(parents=True, exist_ok=True)
        dst = trash_dir / fp.name
        try:
            fp.rename(dst)
            moved += 1
        except Exception:
            pass
    return moved


def count_files(dir_path):
    """统计目录中图片文件总数。"""
    p = Path(dir_path)
    if not p.exists():
        return 0
    return len([f for f in p.iterdir()
                if f.suffix.lower() in ('.jpg', '.jpeg', '.png')])


# ------------------------------------------------------------------
# HTML / CSS / JS 前端
# ------------------------------------------------------------------

HTML = r"""<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>DFL 样本筛选</title>
	<style>
/*__UI_KIT__*/
		/* font: system geometric stack (minimalist, no remote fetch) */
		*{box-sizing:border-box;margin:0;padding:0}
		::-webkit-scrollbar{width:6px;height:6px}
		::-webkit-scrollbar-track{background:transparent}
		::-webkit-scrollbar-thumb{background:var(--hairline);border-radius:var(--r-1);transition:background .15s}
		::-webkit-scrollbar-thumb:hover{background:var(--hairline-strong)}
		*{scrollbar-width:thin;scrollbar-color:var(--hairline) transparent}
		::selection{background:var(--act-soft);color:var(--ink)}
		body{background:var(--page);color:var(--ink);font-family:'SF Pro Display', 'Segoe UI Variable', 'Segoe UI',-apple-system,sans-serif;font-size:var(--fs-1);font-weight:450;height:100vh;overflow:hidden;display:flex;flex-direction:column;-webkit-font-smoothing:antialiased}
		header{display:flex;align-items:center;gap:10px;height:40px;padding:0 14px;background:var(--card);border-bottom:1px solid var(--hover);flex-shrink:0}
		header select,header input,header button{font-size:var(--fs-1);font-family:inherit}
		header label{display:flex;align-items:center;gap:4px;font-size:var(--fs-1);color:var(--ink-3)}
		.back-btn{display:inline-flex;align-items:center;gap:4px;padding:4px 10px;background:var(--hover);border:1px solid var(--hover);border-radius:var(--r-1);color:var(--ink-2);text-decoration:none;font-size:var(--fs-1);font-weight:500;transition:all .12s}
		.back-btn:hover{background:var(--hover-strong);color:var(--ink)}
		select{padding:3px 8px;background:var(--card);border:1px solid var(--hairline);border-radius:var(--r-1);color:var(--ink);font-size:var(--fs-1);font-family:inherit;outline:none;transition:border-color .12s}
		select:focus{border-color:var(--act)}
		input[type=number]{padding:3px 6px;width:56px;background:var(--card);border:1px solid var(--hairline);border-radius:var(--r-1);color:var(--ink);font-size:var(--fs-1);font-family:inherit;outline:none;transition:border-color .12s;text-align:center}
		input[type=number]:focus{border-color:var(--act)}
		button{padding:4px 10px;background:var(--hover);border:1px solid var(--hairline);border-radius:var(--r-1);color:var(--ramp-3);cursor:pointer;font-size:var(--fs-1);font-family:inherit;font-weight:500;transition:all .12s}
		button:hover{background:var(--hover-strong);color:var(--ink)}
		button:disabled{opacity:.3;cursor:default;background:var(--hover)}
		#gallery{flex:1;overflow-y:auto;display:flex;flex-wrap:wrap;gap:10px;padding:14px;align-content:flex-start}
		.img-card{position:relative;width:calc(50% - 5px);border-radius:var(--r-2);overflow:hidden;border:2px solid transparent;cursor:pointer;transition:all .15s;background:var(--card)}
		.img-card:hover{border-color:var(--hairline)}
		.img-card.marked{border-color:var(--act);box-shadow:0 0 12px var(--act-soft)}
		.img-card img{width:100%;height:auto;display:block}
		.img-card .overlay{position:absolute;inset:0;background:var(--act);backdrop-filter:blur(2px);-webkit-backdrop-filter:blur(2px);display:none;align-items:center;justify-content:center}
		.img-card.marked .overlay{display:flex}
		.img-card .overlay span{color:var(--ink);font-size:var(--fs-1);font-weight:500;background:var(--shadow-toast);padding:4px 12px;border-radius:var(--r-1)}
		.img-card .label{position:absolute;bottom:0;left:0;right:0;padding:4px 8px;background:linear-gradient(transparent,var(--shadow-float));color:var(--ink);font-size:var(--fs-1);font-weight:500;pointer-events:none} /*scrim*/
		.empty-msg{width:100%;text-align:center;padding:40px 20px;color:var(--ink-3);font-size:var(--fs-1)}
		#footer{display:flex;align-items:center;gap:12px;height:36px;padding:0 14px;background:var(--card);border-top:1px solid var(--hover);flex-shrink:0}
		#stats{display:flex;gap:16px;font-size:var(--fs-1);color:var(--ink-3)}
		#stats b{color:var(--ink-2);font-weight:500}
		#settle-btn{padding:5px 14px;background:var(--act);border:none;border-radius:var(--r-1);color:var(--ink);font-size:var(--fs-1);font-weight:500;cursor:pointer;margin-left:auto;transition:opacity .12s}
		#settle-btn:hover{opacity:.9;box-shadow:0 2px 8px var(--act)}
		#settle-btn:disabled{opacity:.3;cursor:default;box-shadow:none}
		.modal-overlay{position:fixed;inset:0;background:var(--shadow-float);backdrop-filter:blur(4px);-webkit-backdrop-filter:blur(4px);z-index:1000;display:none;align-items:center;justify-content:center}
		.modal-overlay.open{display:flex}
		.modal-box{min-width:320px;max-width:420px;background:var(--card);border:1px solid var(--hairline);border-radius:var(--r-2);box-shadow:0 16px 48px var(--shadow-toast);padding:20px;text-align:center}
		.modal-box h2{font-size:var(--fs-1);font-weight:550;color:var(--ink);margin-bottom:8px}
		.modal-box p{font-size:var(--fs-1);color:var(--ink-2);margin-bottom:16px}
		.modal-box input{width:100%;padding:8px 12px;background:var(--hover);border:1px solid var(--hairline);border-radius:var(--r-1);color:var(--ink);font-size:var(--fs-1);font-family:inherit;text-align:center;outline:none;transition:border-color .12s}
		.modal-box input:focus{border-color:var(--act);box-shadow:0 0 0 2px var(--act-soft)}
		.modal-box .modal-err{font-size:var(--fs-1);color:var(--error);margin-top:8px;display:none}
		.modal-box .modal-actions{display:flex;gap:8px;margin-top:16px}
		.modal-box .modal-actions button{flex:1;padding:7px 12px;border-radius:var(--r-1);cursor:pointer;font-size:var(--fs-1);font-weight:500;font-family:inherit;border:none;transition:opacity .12s}
		.btn-apply{background:var(--act);color:var(--ink)}
		.btn-apply:hover{opacity:.9;box-shadow:0 2px 8px var(--act)}
		.btn-reset{background:var(--hover);color:var(--ink-2)}
		.btn-reset:hover{background:var(--hover-strong);color:var(--ink)}
		@media(max-width:600px){header{padding:0 10px;gap:6px}}
	</style>
</head>
<body>
<header>
  <a href="/Trainer" class="back-btn">&larr; 返回训练</a>
  <select id="dir-select"><option value="">-- 选择目录 --</option></select>
  <label>每批
    <select id="count-select">
      <option value="2">2</option>
      <option value="4" selected>4</option>
      <option value="6">6</option>
      <option value="8">8</option>
    </select>
  </label>
  <label>跳至 <input type="number" id="jump-input" value="0" min="0"></label>
  <button class="back-btn" id="jump-btn">跳转</button>
</header>
<div id="gallery"><div class="empty-msg">请选择目录</div></div>
<div id="footer">
  <div id="stats">
    <span>已处理: <b id="s-done">0</b></span>
    <span>剩余: <b id="s-remain">0</b></span>
    <span>已移动: <b id="s-trashed">0</b></span>
  </div>
  <button id="settle-btn" disabled> 结算本批</button>
</div>
<script>
var _dir = '';
var _offset = 0;
var _count = 4;
var _total = 0;
var _trashed = 0;
var _marked = {};
var _currentFiles = [];

// ---- 目录列表 ----
fetch('/FlitGame/api/dirs').then(function(r){return r.json()}).then(function(dirs){
  var sel = document.getElementById('dir-select');
  dirs.forEach(function(d){
    var opt = document.createElement('option');
    opt.value = d.path;
    opt.textContent = d.name + ' (' + d.count + ')';
    sel.appendChild(opt);
  });
});

// ---- 事件绑定 ----
// 密码保护已关闭：选目录直接生效，不再弹密码框
var _authenticated = true;

document.getElementById('dir-select').addEventListener('change', function(){
  _dir = this.value;
  _offset = 0;
  _marked = {};
  if(_dir) loadSamples();
  else document.getElementById('gallery').innerHTML = '<div class="empty-msg">请选择目录</div>';
});

document.getElementById('count-select').addEventListener('change', function(){
  _count = parseInt(this.value);
  _offset = 0;
  _marked = {};
  if(_dir) loadSamples();
});

document.getElementById('jump-btn').addEventListener('click', function(){
  var v = parseInt(document.getElementById('jump-input').value);
  if(v >= 0 && v !== _offset){
    _offset = v;
    _marked = {};
    if(_dir) loadSamples();
  }
});
document.getElementById('jump-input').addEventListener('keydown', function(e){
  if(e.key === 'Enter') document.getElementById('jump-btn').click();
});

// ---- 加载样本 ----
function loadSamples(){
  var gallery = document.getElementById('gallery');
  gallery.innerHTML = '<div class="empty-msg">加载中...</div>';
  document.getElementById('settle-btn').disabled = true;

  fetch('/FlitGame/api/samples?dir=' + encodeURIComponent(_dir) + '&offset=' + _offset + '&count=' + _count)
    .then(function(r){return r.json()})
    .then(function(data){
      _total = data.total;
      _currentFiles = data.samples;
      renderGallery();
      updateStats();
      document.getElementById('settle-btn').disabled = data.samples.length === 0;
    })
    .catch(function(){
      gallery.innerHTML = '<div class="empty-msg">加载失败，请重试</div>';
    });
}

// ---- 渲染图片网格 ----
function renderGallery(){
  var gallery = document.getElementById('gallery');
  gallery.innerHTML = '';
  if(!_currentFiles || !_currentFiles.length){
    gallery.innerHTML = '<div class="empty-msg">没有更多样本了</div>';
    return;
  }
  _currentFiles.forEach(function(item, idx){
    var card = document.createElement('div');
    card.className = 'img-card' + (_marked[item.path] ? ' marked' : '');
    card.dataset.idx = idx;

    var img = document.createElement('img');
    img.src = 'data:image/jpeg;base64,' + item.data;
    img.alt = item.filename;

    var overlay = document.createElement('div');
    overlay.className = 'overlay';
    var span = document.createElement('span');
    span.textContent = '注意 即将排除这个样本';
    overlay.appendChild(span);

    var label = document.createElement('div');
    label.className = 'label';
    label.textContent = item.filename;

    card.appendChild(img);
    card.appendChild(overlay);
    card.appendChild(label);

    card.addEventListener('click', function(){
      var path = _currentFiles[parseInt(this.dataset.idx)].path;
      if(_marked[path]){
        delete _marked[path];
        this.classList.remove('marked');
      } else {
        _marked[path] = true;
        this.classList.add('marked');
      }
    });

    gallery.appendChild(card);
  });
}

// ---- 更新统计 ----
function updateStats(){
  var done = _offset;
  var remain = Math.max(0, _total - _offset);
  document.getElementById('s-done').textContent = done;
  document.getElementById('s-remain').textContent = remain;
  document.getElementById('s-trashed').textContent = _trashed;
}

// ---- 结算按钮 ----
// 密码保护已关闭：结算前只做一次确认，不再要求密码
var _pendingMarked = null;
var _pendingDir = null;
function confirmSettle(marked) {
  var n = Object.keys(marked).length;
  if (!n) return;
  if (!window.confirm('将选中的 ' + n + ' 张图片移入回收站？')) return;
  doSettle(marked, '');
}
function doSettle(markedPaths, pwd) {
  var btn = document.getElementById('settle-btn');
  btn.disabled = true;
  btn.textContent = '处理中…';
  fetch('/FlitGame/api/trash', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({paths: markedPaths, password: pwd})
  })
  .then(function(r){return r.json()})
  .then(function(result){
    _trashed += result.moved;
    _offset += _count;
    _marked = {};
    loadSamples();
    btn.textContent = '▶ 结算本批';
  })
  .catch(function(){
    btn.disabled = false;
    btn.textContent = '▶ 结算本批';
  });
}

document.getElementById('settle-btn').addEventListener('click', function(){
  var markedPaths = Object.keys(_marked);
  if(markedPaths.length === 0){
    _offset += _count;
    _marked = {};
    loadSamples();
    return;
  }
  confirmSettle(markedPaths);
});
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



# ------------------------------------------------------------------
# 独立 HTTP 服务（仅 __main__ 使用）
# ------------------------------------------------------------------

class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True


class _Handler(BaseHTTPRequestHandler):
    """独立模式下的 HTTP handler（集成模式下由 page_trainer 接管）"""
    def log_message(self, *a): pass

    def _json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        params = parse_qs(parsed.query)

        if path == '/api/dirs':
            self._json(scan_aligned_dirs())
        elif path == '/api/samples':
            dir_path = params.get('dir', [None])[0]
            if not dir_path:
                self._json({'samples': [], 'total': 0})
                return
            offset = int(params.get('offset', ['0'])[0])
            count = int(params.get('count', ['4'])[0])
            samples, total = list_samples(dir_path, offset, count)
            self._json({'samples': samples, 'total': total})
        elif path == '/api/stats':
            dir_path = params.get('dir', [None])[0]
            if not dir_path:
                self._json({'total': 0})
                return
            total = count_files(dir_path)
            trash_dir = Path(dir_path).parent / (Path(dir_path).name + '_trash')
            trashed = count_files(str(trash_dir)) if trash_dir.exists() else 0
            self._json({'total': total, 'trashed': trashed})
        else:
            body = HTML.encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def do_POST(self):
        if self.path == '/api/trash':
            try:
                content_len = int(self.headers.get('Content-Length', 0))
                raw = self.rfile.read(content_len)
                data = json.loads(raw)
                moved = move_to_trash(data.get('paths', []))
                self._json({'moved': moved})
            except Exception as e:
                self._json({'error': str(e)}, 400)
        else:
            self._json({'error': 'not found'}, 404)


def start_standalone_server(port=6790):
    """启动独立 HTTP 服务器（自测用）。"""
    ip = '127.0.0.1'
    try:
        import socket
        ip = socket.gethostbyname(socket.gethostname())
    except Exception:
        pass
    print(f'[FlitGame] 样本筛选: http://{ip}:{port}')
    server = ThreadingHTTPServer(('0.0.0.0', port), _Handler)
    import threading
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='DFL 样本筛选页面')
    parser.add_argument('--workspace', default='workspace',
                        help='workspace 目录路径')
    parser.add_argument('--port', type=int, default=6790,
                        help='HTTP 端口 (默认 6790)')
    args = parser.parse_args()
    WORKSPACE = args.workspace

    server = start_standalone_server(port=args.port)
    print(f'[FlitGame] 按 Ctrl+C 停止')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()
        print('[FlitGame] 已停止')
