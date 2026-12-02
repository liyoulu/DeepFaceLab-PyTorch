"""一个端口装下所有自建界面：靠主机名分流，前端一行都不用改。

    http://127.0.0.1:8080/                入口页（列出四个界面 + 状态）
    http://trainer.localhost:8080/        训练内嵌看板（6789，训练没跑就没有）
    http://monitor.localhost:8080/        独立看板（6791，按需拉起）
    http://gallery.localhost:8080/        相册（8104，按需拉起）
    http://merge.localhost:8080/          变脸（8002，按需拉起）
    http://mask.localhost:8080/           遮罩（8000，按需拉起）

为什么是主机名而不是路径前缀：四个界面的前端都写死绝对路径（`/api/groups`、`/events`、
`/ui-kit.css`），路径前缀要改每一个 fetch 和每一个 redirect；而 `*.localhost` 在浏览器里
天然解析到 127.0.0.1（RFC 6761），各界面在自己的主机名下仍然是"根路径"，一行不用改。

后端端口依旧存在（进程还是分开的，崩一个不带崩别的），这里只把"人需要记的地址"收敛成一个。
"""
from __future__ import annotations

import argparse
import html
import http.client
import os
import re
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from WebUI import lan_access
from WebUI import service_registry as registry
from WebUI.monitor_protocol import VERSION

DEFAULT_PORT = 8080
SUFFIX = '.localhost'
# 主机名 → 登记表里的服务键
ROUTES = {
    'trainer': 'trainer',
    'monitor': 'monitor',
    'gallery': 'gallery',
    'merge': 'merge',
    'mask': 'mask',
    'center': 'center',
}
# 这些可以按需拉起；trainer 是训练进程的一部分，起不了
AUTO_START = ('monitor', 'gallery', 'merge', 'mask', 'center')
# 入口页上的名字（「独立看板」是前端调试工具，不作为日常入口，见 landing() 的页脚说明）
NAMES = {'monitor': '启动训练', 'gallery': '相册', 'merge': '换脸',
         'mask': '遮罩编辑器', 'center': '服务管理'}

# 卡片图标：由 tools/sync_ui_icons.py 生成（开始）—— 别手改
_CARD_ICONS = {
    "layout-dashboard": "<svg width=\"17\" height=\"17\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\" data-icon=\"lucide:layout-dashboard\" aria-hidden=\"true\"><rect width=\"7\" height=\"9\" x=\"3\" y=\"3\" rx=\"1\" /> <rect width=\"7\" height=\"5\" x=\"14\" y=\"3\" rx=\"1\" /> <rect width=\"7\" height=\"9\" x=\"14\" y=\"12\" rx=\"1\" /> <rect width=\"7\" height=\"5\" x=\"3\" y=\"16\" rx=\"1\" /></svg>",
    "book-user": "<svg width=\"17\" height=\"17\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\" data-icon=\"lucide:book-user\" aria-hidden=\"true\"><path d=\"M15 13a3 3 0 1 0-6 0\"/><path d=\"M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H19a1 1 0 0 1 1 1v18a1 1 0 0 1-1 1H6.5a1 1 0 0 1 0-5H20\"/><circle cx=\"12\" cy=\"8\" r=\"2\"/></svg>",
    "drama": "<svg width=\"17\" height=\"17\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\" data-icon=\"lucide:drama\" aria-hidden=\"true\"><path d=\"M10 11h.01M14 6h.01M18 6h.01M6.5 13.1h.01M22 5c0 9-4 12-6 12s-6-3-6-12q0-3 6-3c6 0 6 1 6 3\"/><path d=\"M17.4 9.9c-.8.8-2 .8-2.8 0m-4.5-2.8C9 7.2 7.7 7.7 6 8.6c-3.5 2-4.7 3.9-3.7 5.6c4.5 7.8 9.5 8.4 11.2 7.4c.9-.5 1.9-2.1 1.9-4.7\"/><path d=\"M9.1 16.5c.3-1.1 1.4-1.7 2.4-1.4\"/></svg>",
    "venetian-mask": "<svg width=\"17\" height=\"17\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\" data-icon=\"lucide:venetian-mask\" aria-hidden=\"true\"><path d=\"M18 11c-1.5 0-2.5.5-3 2\"/><path d=\"M4 6a2 2 0 0 0-2 2v4a5 5 0 0 0 5 5a8 8 0 0 1 5 2a8 8 0 0 1 5-2a5 5 0 0 0 5-5V8a2 2 0 0 0-2-2h-3a8 8 0 0 0-5 2a8 8 0 0 0-5-2z\"/><path d=\"M6 11c1.5 0 2.5.5 3 2\"/></svg>",
    "chart-scatter": "<svg width=\"17\" height=\"17\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\" data-icon=\"lucide:chart-scatter\" aria-hidden=\"true\"><circle cx=\"7.5\" cy=\"7.5\" r=\".5\" fill=\"currentColor\" /> <circle cx=\"18.5\" cy=\"5.5\" r=\".5\" fill=\"currentColor\" /> <circle cx=\"11.5\" cy=\"11.5\" r=\".5\" fill=\"currentColor\" /> <circle cx=\"7.5\" cy=\"16.5\" r=\".5\" fill=\"currentColor\" /> <circle cx=\"17.5\" cy=\"14.5\" r=\".5\" fill=\"currentColor\" /> <path d=\"M3 3v16a2 2 0 0 0 2 2h16\" /></svg>",
    "sliders-horizontal": "<svg width=\"17\" height=\"17\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\" data-icon=\"lucide:sliders-horizontal\" aria-hidden=\"true\"><path d=\"M10 5H3\" /> <path d=\"M12 19H3\" /> <path d=\"M14 3v4\" /> <path d=\"M16 17v4\" /> <path d=\"M21 12h-9\" /> <path d=\"M21 19h-5\" /> <path d=\"M21 5h-7\" /> <path d=\"M8 10v4\" /> <path d=\"M8 12H3\" /></svg>"
}

# 卡片图标：由 tools/sync_ui_icons.py 生成（结束）

HOP_BY_HOP = {
    'connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization',
    'te', 'trailers', 'transfer-encoding', 'upgrade', 'content-length', 'host',
}

# 上传上限：和 MergeStudio 的视频导入上限（20 GB）对齐。
# 网关只做转发，不落盘、不攒内存，所以这里只挡明显异常的长度。
MAX_REQUEST_BODY = 20 * 1024 ** 3
CHUNK = 256 * 1024


def route_label(host: str) -> str:
    """把 Host 头解析成路由标签：'gallery.localhost:8080' → 'gallery'；本地直连 → ''。"""
    name = (host or '').split(':')[0].strip().lower()
    if name in ('127.0.0.1', 'localhost', '[::1]', '::1'):
        return ''
    if not name.endswith(SUFFIX):
        return ''
    label = name[:-len(SUFFIX)]
    return label if label in ROUTES else ''


def backend_port(key: str):
    """后端的真实端口。登记表优先；登记丢了但默认端口上确实有人服务，也认。

    2026-10-21 踩过：临时起的相册把自己写进登记表后退出，留下一条死记录；
    真正在跑的相册（8104）反而没有登记，网关于是拿不到端口、回 503「启动后没有登记端口」。
    """
    entry = registry.read().get(key) or {}
    if entry.get('port'):
        return entry['port']
    default = registry.DEFAULT_PORTS.get(key)
    if default and registry.port_open(default):
        if key == 'merge':
            from WebUI.service_launcher import _service_ready
            return default if _service_ready(key, default) else None
        return default
    return None


def upstream_for(key: str):
    """拿到后端端口；没跑就按需拉起（trainer 除外）。返回 (port, error)。"""
    port = backend_port(key)
    if port:
        return port, None
    if key not in AUTO_START:
        # 进程还在、只是端口不应答（看板监听被 GC / 卡死）时不能说“没有在运行”
        stale = registry.read(require_port=False).get(key) or {}
        if stale.get('port') and not stale.get('port_ok'):
            return None, (f"{key} 的进程还在（PID={stale.get('pid')}），"
                          f"但端口 {stale.get('port')} 没有响应：控制通道已失效，"
                          f"无法从这里保存/退出。需要重启训练。")
        return None, f'{key} 没有在运行（训练内嵌界面要先把训练起来）'
    try:
        from WebUI import service_launcher
        result = service_launcher.ensure(key)
    except Exception as error:              # 拉起失败要让页面看到原因，不要静默
        return None, f'拉起 {key} 失败：{error}'
    # ensure() 已经把后端端口算出来了（登记表缺失时它也会退回默认端口），优先用它
    port = (result or {}).get('port') or registry.read().get(key, {}).get('port')
    if not port:
        return None, f'{key} 启动后没有登记端口'
    return port, None


def rewrite_location(value: str, port: int, public_host: str) -> str:
    """后端给的绝对跳转（如 /FaceID → 127.0.0.1:8104）改回公共主机名。"""
    parts = urlsplit(value)
    if parts.scheme not in ('http', 'https'):
        return value
    if parts.hostname not in ('127.0.0.1', 'localhost', '::1'):
        return value
    if parts.port != port:
        return value
    tail = parts.path or '/'
    if parts.query:
        tail += '?' + parts.query
    return 'http://' + public_host + tail


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server_version = 'dfl-gateway'
    sys_version = ''

    def log_message(self, *args):
        pass

    def public_host(self):
        return self.headers.get('Host') or f'127.0.0.1:{self.server.server_port}'

    def send_text(self, text, status=200, kind='text/plain; charset=utf-8'):
        body = text.encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionError):
            pass

    def send_raw(self, status, body: bytes):
        self.send_response(status)
        self.send_header('Content-Type', 'text/plain; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionError):
            pass

    def do_GET(self):
        self.handle_any('GET')

    def do_HEAD(self):
        self.handle_any('HEAD')

    def do_POST(self):
        self.handle_any('POST')

    def do_PUT(self):
        self.handle_any('PUT')

    def do_DELETE(self):
        self.handle_any('DELETE')

    def training_resume_info(self):
        """Match the target used by the currently running or next monitor."""
        monitor_port = backend_port('monitor')
        if monitor_port:
            try:
                from WebUI.monitor_server import fetch_json
                info = fetch_json(f'http://127.0.0.1:{monitor_port}', '/api/training/resume', timeout=1)
                if isinstance(info, dict) and 'running' in info:
                    return info
            except (OSError, ValueError):
                pass
        try:
            from core.checkpoint_stats import pick_active_model_dir
            from WebUI import training_launcher
            directory = pick_active_model_dir(registry.ROOT / 'workspace' / 'model')
            return training_launcher.resume_info(directory)[0]
        except Exception:
            return {}

    def card_state(self, card, training_info=None):
        """卡片副标题＝"现在什么状态 + 点下去会发生什么"。

        标题固定用界面名（看板就是看板），状态不进标题——否则要么写成
        "看板并启动训练"这种拗口的长句，要么标题跳来跳去。
        """
        key = card.get('service')
        if card.get('state') == 'training':
            if backend_port('trainer'):
                return '训练中'
            info = training_info if training_info is not None else self.training_resume_info()
            if not info:
                return '训练状态未知'
            if info.get('running'):
                return '训练中'
            return '未开始训练'
        if card.get('state') == 'static':
            return '读 aligned 的 metadata 现算，训练没跑也能看'
        return {'gallery': '浏览和整理人脸', 'merge': '合成与导出视频',
                'mask': '标注和编辑遮罩'}.get(key, '')

    def landing(self):
        port = self.server.server_port
        # 日常入口；服务管理和独立看板仍可通过各自的地址访问。
        cards = [
            {'service': 'monitor', 'icon': 'layout-dashboard', 'name': '看板',
             'path': '/', 'state': 'training'},
            {'service': 'gallery', 'icon': 'book-user', 'name': '脸册', 'path': '/'},
            {'service': 'merge', 'icon': 'drama', 'name': '换脸', 'path': '/'},
            {'service': 'mask', 'icon': 'venetian-mask', 'name': '遮罩', 'path': '/'},
        ]
        items = []
        for card in cards:
            if lan_access.enabled():
                # 局域网里没有 <key>.localhost，也不能指望服务已经起来：点卡片先过网关的
                # /go/<key>，由网关按需拉起再 302 到它自己的端口。
                href = '/go/%s%s' % (card['service'], card['path'])
            else:
                href = 'http://%s%s:%d%s' % (card['service'], SUFFIX, port, card['path'])
            if card['service'] == 'monitor':
                training_info = self.training_resume_info()
                items.append(
                    f'<section class="card training-card"><div class="training-summary"><span class="ic">{_CARD_ICONS[card["icon"]]}</span>'
                    f'<b>看板</b><span class="meta training-status">{self.card_state(card, training_info)}</span></div>'
                    '<div class="training-actions"><label for="training-model">最近训练</label>'
                    '<select id="training-model" class="select--quiet" aria-label="最近训练" disabled><option>正在读取模型…</option></select>'
                    f'<button id="training-start" class="btn" type="button" data-board-url="{html.escape(href)}" disabled>启动训练和看板</button></div>'
                    '<span id="training-message" class="meta" role="status" aria-live="polite"></span></section>')
            else:
                items.append(
                    f'<a class="card" href="{href}">'
                    f'<span class="head"><span class="ic">{_CARD_ICONS.get(card["icon"], "")}</span></span>'
                    f'<b>{card["name"]}</b><span class="meta">{self.card_state(card)}</span></a>')
        page = ('<!doctype html><html lang="zh"><head><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width,initial-scale=1">'
                '<title>BIGSHIFT</title><link rel="stylesheet" href="/ui-kit.css"><style>'
                '*{box-sizing:border-box}body{font-family:var(--font);background:var(--page);color:var(--ink);margin:0;min-height:100vh;padding:clamp(24px,5vw,72px)}'
                '.shell{width:min(100%,724px);margin:auto}header{margin-bottom:32px}'
                'h1{font-size:32px;margin:0}'
                'main,.card-row{display:grid;gap:16px}'
                '.card-row{grid-template-columns:repeat(2,minmax(0,1fr))}'
                '.card-row--training{grid-template-columns:minmax(0,1.565fr) minmax(0,1fr)}'
                '.card{display:flex;flex-direction:column;gap:6px;min-width:0;min-height:208px;padding:24px;background:var(--card);'
                'border:1px solid transparent;border-radius:var(--r-4);color:var(--ink);text-decoration:none;transition:background .15s,border-color .15s}'
                'a.card:hover{background:var(--inset);border-color:var(--ink-3)}.card:focus-visible{outline:2px solid var(--accent);outline-offset:4px}'
                '.card .head{display:flex;align-items:center;justify-content:space-between}'
                '.card .ic{display:flex;color:var(--accent)}.card .ic svg{width:clamp(30px,2.5vw,38px);height:clamp(30px,2.5vw,38px)}'
                '.card b{font-size:23px;font-weight:var(--w-med);margin-top:auto}'
                '.card .meta{color:var(--ink-2);font-size:var(--fs-1);line-height:1.5}'
                '.training-card{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,218px);gap:14px}'
                '.training-summary{display:flex;flex-direction:column;gap:6px;min-width:0}'
                '.training-actions{display:grid;align-content:end;gap:8px;min-width:0}'
                '.training-actions label{color:var(--ink-2);font-size:var(--fs-1)}'
                '.training-actions>select,.training-actions .sm{width:100%;max-width:100%;min-width:0}'
                '.training-actions .select--quiet{height:34px;text-align:left;color:var(--ink);background-color:var(--inset);'
                'background-position:right 7px center;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}'
                '#training-start{height:auto;min-height:34px;padding:6px 8px;border-radius:var(--r-1);white-space:normal;line-height:1.35}'
                '#training-message{grid-column:1/-1;overflow-wrap:anywhere}#training-message:empty{display:none}'
                '.sm__menu{max-height:60vh;overflow:auto;max-width:calc(100vw - 16px)}'
                '.sm__menu .menu__item{white-space:normal;overflow-wrap:anywhere}'
                '@media(max-width:700px){main,.card-row{gap:12px}.card{padding:16px;min-height:146px}'
                '.training-card{grid-template-columns:minmax(0,1fr) minmax(0,1.55fr);gap:12px}}'
                '@media(max-width:390px){body{padding-inline:12px}.card{padding:12px}.training-card{gap:8px}'
                '#training-start{padding-inline:4px}}'
                '@media(prefers-reduced-motion:reduce){.card{transition:none}}'
                '</style></head><body><div class="shell"><header><h1>BIGSHIFT</h1></header>'
                '<main><div class="card-row card-row--training">' + ''.join(items[:2]) + '</div>'
                '<div class="card-row">' + ''.join(items[2:]) + '</div></main>'
                '</div><script src="/selectmenu.js"></script><script src="/gateway-training.js"></script></body></html>')
        self.send_html(page)

    def merge_startup(self):
        self.send_html('''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>启动换脸编辑器</title>
<style>
body{margin:0;overflow:hidden;background:#050505;color-scheme:dark}
main{position:fixed;inset:0;display:grid;place-items:center;padding:24px;background:#050505;color:#c7c7cc;font:14px/20px system-ui,sans-serif}
.boot-panel{--spinner-size:64px;--spinner-gap:14px;position:relative;display:grid;justify-items:center;gap:var(--spinner-gap);text-align:center;translate:0 calc((var(--spinner-size) + var(--spinner-gap)) / -2)}
#status{margin:0}
.boot-spinner{width:var(--spinner-size);height:var(--spinner-size);border-radius:50%;background:conic-gradient(transparent 15%,currentColor);mask:radial-gradient(farthest-side,transparent calc(100% - 6px),#000 0);animation:boot-spin .85s linear infinite}
.boot-spinner[hidden]{display:block;visibility:hidden;animation:none}
#retry{position:absolute;top:calc(100% + 12px);justify-self:center;padding:8px 16px;white-space:nowrap}
@keyframes boot-spin{to{transform:rotate(1turn)}}
@media(prefers-reduced-motion:reduce){.boot-spinner{animation:none}}
</style>
<main><div class="boot-panel"><span id="spinner" class="boot-spinner" aria-hidden="true"></span><p id="status" role="status">正在启动换脸编辑器…</p><button id="retry" type="button" hidden>重新加载</button></div></main>
<script>
const status = document.getElementById('status');
const retry = document.getElementById('retry');
retry.onclick = () => location.reload();
fetch('/_gateway/merge-ready', {cache: 'no-store'}).then(async response => {
  if (!response.ok) throw Error(await response.text());
  location.reload();
}).catch(error => {
  document.getElementById('spinner').hidden = true;
  status.textContent = error.message || '换脸编辑器启动失败。';
  retry.hidden = false;
});
</script></html>''')

    def send_html(self, page):
        body = page.encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionError):
            pass

    def send_json(self, payload, status=200):
        import json
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionError):
            pass

    def handle_any(self, method):
        host = self.headers.get('Host', '')
        if not lan_access.allowed(self.client_address[0]):
            return self.send_raw(403, lan_access.deny_page(self.client_address[0]))
        label = route_label(host)
        path = self.path or '/'
        if not label:
            route = urlsplit(path).path
            if method == 'GET' and route in ('/selectmenu.js', '/gateway-training.js'):
                script = (registry.ROOT / ('MergeStudio/ui/js/selectmenu.js' if route == '/selectmenu.js' else 'WebUI/gateway-training.js'))
                try:
                    return self.send_text(script.read_text(encoding='utf-8'), kind='application/javascript; charset=utf-8')
                except OSError:
                    return self.send_text('脚本不可用', 404)
            if route == '/api/training/models' and method == 'GET':
                from WebUI import training_launcher
                models = training_launcher.recent_models()
                target = self.training_resume_info().get('dat') if len(models) > 1 else None
                if target:
                    models = sorted(models, key=lambda model: model['id'] != target)
                return self.send_json({'models': models})
            if route == '/api/training/start-selected' and method == 'POST':
                import json
                origin = self.headers.get('Origin', '')
                if origin and urlsplit(origin).netloc.lower() != host.lower():
                    return self.send_json({'error': '请求来源不匹配'}, 403)
                try:
                    length = self.request_body_length(4096)
                    body = json.loads(self.rfile.read(length))
                    selected = body.get('model')
                    from WebUI import training_launcher
                    match = next((item for item in training_launcher.recent_models() if item['id'] == selected), None)
                    if match is None:
                        raise ValueError('模型已不存在，请刷新列表')
                    result = training_launcher.resume(os.path.dirname(selected), selected_dat=selected)
                    return self.send_json({'started': result['started']})
                except (ValueError, TypeError, AttributeError, OSError) as error:
                    self.close_connection = True
                    return self.send_json({'error': str(error)}, 400)
            if urlsplit(path).path == '/':
                return self.landing()
            if urlsplit(path).path == '/ui-kit.css':
                return self.serve_kit()
            if urlsplit(path).path == '/api/health':
                return self.send_json({'service_id': 'dfl-gateway', 'version': VERSION,
                                       'port': self.server.server_port,
                                       'lan': lan_access.enabled()})
            go = re.match(r'^/go/([a-z]+)(/.*)?$', urlsplit(path).path)
            if go:
                return self.go_to(go.group(1), go.group(2) or '/', urlsplit(path).query)
            return self.send_text('没有这个地址。用 trainer/gallery/merge/mask.localhost 或 / 进。', 404)

        key = ROUTES[label]
        if key == 'merge' and method == 'GET':
            route = urlsplit(path).path
            if route == '/_gateway/merge-ready':
                _, error = upstream_for(key)
                return self.send_text(error, 503) if error else self.send_json({'ready': True})
            if route == '/' and 'text/html' in self.headers.get('Accept', '') and not backend_port(key):
                return self.merge_startup()
        if key == 'trainer' and not backend_port('trainer') and method in ('GET', 'HEAD'):
            # 训练没跑的时候"内嵌看板"不存在：把人送到看板，并让它顺手把训练拉起来，
            # 而不是甩一句"trainer 没有在运行"。
            return self.redirect(lan_access.url_for('monitor', self.server.server_port, '/?autostart=1'))
        port, error = upstream_for(key)
        if error:
            return self.send_text(error, 503)
        return self.proxy(method, port, host)

    def redirect(self, location):
        self.send_response(302)
        self.send_header('Location', location)
        self.send_header('Content-Length', '0')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()

    def go_to(self, key, subpath='/', query=''):
        """`/go/<key>[/子路径]`：按需把界面拉起来，再 302 到它自己的端口。

        局域网模式没有 `<key>.localhost`，卡片和书签都用这条路径，so "点开时自动拉起"
        在别的设备上也成立。
        """
        from WebUI import service_launcher
        try:
            result = service_launcher.ensure(key)
        except Exception as error:                     # noqa: BLE001 —— 原因要原样给人看
            return self.send_text(f'{key} 没法启动：{error}', 503)
        target = result.get('url') or ''
        if not target:
            return self.send_text(f'{key} 起来了但拿不到地址', 503)
        base_url = target.rstrip('/')
        parts = urlsplit(base_url)
        if subpath and subpath not in ('', '/'):
            # 带子路径时从主机根算（看板的公开地址带 /Trainer，但 /SampleViz 在根上）
            target = f'{parts.scheme}://{parts.netloc}{subpath}'
        elif parts.path in ('', '/'):
            target = base_url + '/'                      # 界面根（脸册/换脸/遮罩）
        else:
            target = base_url                            # 已经带路径（看板的 /Trainer）
        if query:
            target += ('&' if '?' in target else '?') + query
        return self.redirect(target)

    def serve_kit(self):
        try:
            body = (registry.ROOT / 'assets' / 'ui-kit.css').read_bytes()
        except OSError:
            return self.send_text('ui-kit.css 缺失', 500)
        self.send_response(200)
        self.send_header('Content-Type', 'text/css; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-cache, must-revalidate')
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionError):
            pass

    def request_body_length(self, limit=None):
        """只读出 Content-Length，不读 body —— 上传要边收边转，不能先攒满内存。"""
        limit = MAX_REQUEST_BODY if limit is None else limit
        if self.headers.get('Transfer-Encoding', '').lower() == 'chunked':
            raise ValueError('暂不支持分块上传（本机上没有这种调用）')
        try:
            length = int(self.headers.get('Content-Length', 0) or 0)
        except ValueError:
            raise ValueError('Content-Length 不合法')
        if length < 0:
            raise ValueError('Content-Length 不合法')
        if length > limit:
            raise ValueError('请求体过大')
        return length

    def proxy_headers(self, port):
        """转给后端时把 Host/Origin/Referer 改回后端自己的 origin：

        看板、控制中心仍按"Host 必须是 127.0.0.1:<自己端口>"校验，不改就会被拒；
        这层网关自己已经做过主机名校验，安全边界没有变松。
        """
        out = []
        own = f'http://127.0.0.1:{port}'
        for name, value in self.headers.items():
            low = name.lower()
            if low in HOP_BY_HOP:
                continue
            if low == 'origin':
                value = own
            elif low == 'referer':
                parts = urlsplit(value)
                value = own + (parts.path or '/') + (('?' + parts.query) if parts.query else '')
            out.append((name, value))
        out.append(('Host', f'127.0.0.1:{port}'))
        return out

    def proxy(self, method, port, public_host):
        # 上传（视频导入）动辄几百 MB：边收边转，内存只占一个 CHUNK。
        # 旧实现先把 body 整个读进内存、且硬限 64 MB —— 285 MB 的视频在网关就被 400 掉了，
        # 前端只看到 "Failed to fetch"，于是「拖进去还是未导入」。
        try:
            length = self.request_body_length() if method in ('POST', 'PUT') else 0
        except ValueError as error:
            # 拒收时客户端可能还在灌 body：断开这条连接，别让它写进下一条请求
            self.close_connection = True
            return self.send_text(str(error), 400)
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=1200)
        try:
            try:
                conn.putrequest(method, self.path, skip_host=True, skip_accept_encoding=True)
                for name, value in self.proxy_headers(port):
                    conn.putheader(name, value)
                if length:
                    conn.putheader('Content-Length', str(length))
                conn.endheaders()
            except (OSError, http.client.HTTPException) as error:
                return self.send_text(f'后端 {port} 连不上：{error}', 502)

            if length:
                # 后端可能先给响应再收完 body（比如名字不合法直接 400）：
                # 发送失败不算错误，照样把后端那条响应读出来给前端。
                remaining = length
                try:
                    while remaining > 0:
                        chunk = self.rfile.read(min(CHUNK, remaining))
                        if not chunk:
                            raise ConnectionError('上传中断：请求体没有收满')
                        conn.send(chunk)
                        remaining -= len(chunk)
                except (OSError, http.client.HTTPException):
                    self.close_connection = True

            try:
                response = conn.getresponse()
            except (OSError, http.client.HTTPException) as error:
                return self.send_text(f'后端 {port} 连不上：{error}', 502)

            headers = [(n, v) for n, v in response.getheaders() if n.lower() not in HOP_BY_HOP]
            rewritten = []
            for name, value in headers:
                if name.lower() == 'location':
                    value = rewrite_location(value, port, public_host)
                rewritten.append((name, value))

            self.send_response(response.status, response.reason)
            for name, value in rewritten:
                self.send_header(name, value)
            self.send_header('Connection', 'close')       # 每个请求一条连接：SSE/大文件都不怕
            self.end_headers()
            self.close_connection = True
            self.stream(response)
        finally:
            conn.close()

    def stream(self, response):
        """原样搬运响应体：SSE 逐块 flush，导出/预览那种大文件也不占内存。"""
        try:
            while True:
                chunk = response.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionError, OSError):
            pass


class GatewayServer(ThreadingHTTPServer):
    # A single editor load opens several connections at once. Rapid reloads
    # can overlap those batches before Windows accepts the previous sockets.
    request_queue_size = 128


def make_server(port=DEFAULT_PORT):
    server = GatewayServer((lan_access.listen_host(), port), Handler)
    server.daemon_threads = True
    return server


def main():
    parser = argparse.ArgumentParser(description='深变单端口入口：按主机名分流到各界面')
    parser.add_argument('--port', type=int, default=DEFAULT_PORT)
    parser.add_argument('--open', action='store_true', help='启动后打开入口页')
    parser.add_argument('--lan', action='store_true',
                        help='监听所有网卡，允许局域网访问（白名单见 DFL_UI_LAN_ALLOW）')
    args = parser.parse_args()
    if args.lan:
        os.environ['DFL_UI_LAN'] = '1'
    try:
        server = make_server(args.port)
    except OSError as error:
        raise SystemExit(f'端口 {args.port} 被占用：{error}')
    try:
        registry.record('gateway', server.server_port, os.getpid(), source='gateway')
    except Exception:
        pass
    base = f'http://{lan_access.lan_ip() if lan_access.enabled() else "127.0.0.1"}:{server.server_port}/'
    if args.open:
        import webbrowser
        threading.Timer(.4, lambda: webbrowser.open(base)).start()
    print(f'[gateway] {base}', flush=True)
    if lan_access.enabled():
        allow = ', '.join(str(net) for net in lan_access.allowlist()) or '（空：只允许本机）'
        print(f'[gateway] 局域网已开：监听 0.0.0.0，白名单 {allow}', flush=True)
        print('[gateway] 注意：同网段的人拿到白名单里的 IP 就能看相册人脸、停服务、点启动训练。', flush=True)
    else:
        print(f'[gateway] （trainer/monitor/gallery/merge/mask.localhost:{server.server_port}）', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        try:
            registry.forget('gateway', owner_pid=os.getpid())
        except Exception:
            pass


if __name__ == '__main__':
    main()
