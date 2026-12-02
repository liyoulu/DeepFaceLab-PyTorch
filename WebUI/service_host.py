"""Managed service adapters: no port takeover, no implicit browser, graceful stop."""
import argparse
from contextlib import asynccontextmanager
import os
from pathlib import Path
import secrets
import threading
import time

from WebUI.monitor_protocol import VERSION
from WebUI import service_registry as registry
from WebUI import lan_access
from WebUI import service_launcher as launcher


def register(key, port):
    """启动即登记：不管是谁拉起来的，页面侧边栏都能找到真实端口。"""
    try:
        registry.record(key, port, os.getpid(), source='service_host')
    except Exception:
        pass


def _require_free_port(port):
    """手动指定端口时先确认没被占：Windows 的 allow_reuse_address 会让两个进程同时 listen 同一端口，
    结果请求随机落到其中一个（实测：手动起的相册和网关拉起的同时挂在 8104，看到的根目录忽左忽右）。"""
    try:
        from WebUI import service_registry as _registry
        busy = _registry.port_open(port)
    except Exception:
        busy = False
    if busy:
        raise SystemExit(f'端口 {port} 已被占用（大概率是另一个界面实例）。'
                         f'先关掉它，或用 --port 换一个端口；单端口模式下请从侧边栏切换目录。')


def run_gallery(port, root):
    from http.server import ThreadingHTTPServer
    from tools import faceid_browser as gallery
    token = os.environ.get('DFL_UI_CONTROL_TOKEN', '')
    _require_free_port(port)
    register('gallery', port)
    try:
        gallery.remember_root(root)      # 侧边栏「最近」：网关拉起的相册也登记
    except Exception:
        pass
    seen = {'t': time.time()}          # 最近一次真实请求：闲置判定用，SSE/轮询都会刷新

    class Handler(gallery.Handler):
        def _guard(self):
            """局域网白名单：本机永远可以，其余看 DFL_UI_LAN_ALLOW。"""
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
            if self._guard():
                return
            if self.path == '/api/ui-service':
                busy = any(x.get('running') for x in (gallery._dedupe_state, gallery._sort_state, gallery._ref_state))
                return self._j({'service_id': 'gallery', 'version': VERSION,
                                'activity': 'busy' if busy else 'idle', 'stop_supported': True,
                                'last_request': seen['t']})
            seen['t'] = time.time()
            return super().do_GET()

        def do_POST(self):
            if self._guard():
                return
            if self.path == '/api/ui-shutdown':
                if not token or not secrets.compare_digest(token, self.headers.get('X-Control-Token', '')):
                    return self._j({'error': '管理会话不匹配'}, 403)
                if any(x.get('running') for x in (gallery._dedupe_state, gallery._sort_state, gallery._ref_state)):
                    return self._j({'error': '相册正在排序/查重/检测，请完成后停止'}, 409)
                self._j({'accepted': True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            seen['t'] = time.time()
            return super().do_POST()

    server = ThreadingHTTPServer((lan_access.listen_host(), port), Handler)
    server.daemon_threads = True
    server.root = str(Path(root).absolute())
    # 没人用了就自己退出（不靠常驻进程盯着）：排序/查重/检测在跑时绝不停
    launcher.idle_reaper(
        seen,
        lambda: any(x.get('running') for x in (gallery._dedupe_state, gallery._sort_state, gallery._ref_state)),
        lambda: threading.Thread(target=server.shutdown, daemon=True).start(),
        'gallery',
        logger=lambda message: print(f'[gallery] {message}', flush=True))
    try:
        server.serve_forever()
    finally:
        server.server_close()


def merge_has_work():
    from MergeStudio.api import routes_export
    from MergeStudio.core import analysis_jobs, no_face_scan, project_analysis, sequence_preview

    return (routes_export._job_alive() or bool(routes_export._export_job.get('running'))
            or analysis_jobs.has_active_work() or no_face_scan.scanner.running()
            or project_analysis.scanner.running() or sequence_preview.preview_busy())


def run_asgi(kind, port):
    _require_free_port(port)
    import uvicorn
    from fastapi import FastAPI, HTTPException, Request
    # FastAPI evaluates forward references against module globals.
    globals()['Request'] = Request
    register(kind, port)
    if kind == 'merge':
        from MergeStudio.api.server import create_app
        child = create_app()
        busy = merge_has_work
    else:
        from MaskProcessor.api.server import app as child
        def busy():
            return False
    @asynccontextmanager
    async def lifespan(_app):
        async with child.router.lifespan_context(child):
            yield

    app = FastAPI(lifespan=lifespan)
    token = os.environ.get('DFL_UI_CONTROL_TOKEN', '')
    active = 0
    seen = {'t': time.time()}          # 最近一次真实请求：闲置判定用（轮询/预览都会刷新）

    @app.middleware('http')
    async def guard(request, call_next):
        """局域网白名单（merge/mask 走 ASGI，没法和相册共用那套 Handler）。"""
        client = request.client.host if request.client else ''
        if lan_access.allowed(client):
            return await call_next(request)
        from starlette.responses import PlainTextResponse
        return PlainTextResponse(lan_access.deny_page(client).decode('utf-8'), status_code=403)

    @app.middleware('http')
    async def count_requests(request, call_next):
        nonlocal active
        track = not request.url.path.startswith('/api/ui-')
        if track:
            active += 1
            seen['t'] = time.time()
        try:
            return await call_next(request)
        finally:
            if track:
                active -= 1

    @app.get('/api/ui-service')
    async def info():
        return {'service_id': kind, 'version': VERSION,
                'activity': 'busy' if busy() or active else 'idle',
                'stop_supported': kind == 'merge',
                'last_request': seen['t'],
                'stop_reason': '' if kind == 'merge' else '遮罩页尚未提供未保存标注状态，暂不从中心停止'}

    @app.post('/api/ui-shutdown')
    async def shutdown(request: Request):
        if not token or not secrets.compare_digest(token, request.headers.get('X-Control-Token', '')):
            raise HTTPException(403, '管理会话不匹配')
        if kind != 'merge':
            raise HTTPException(409, '请先在遮罩页完成标注保存；该服务暂未提供安全停止协议')
        if busy() or active:
            raise HTTPException(409, '服务正在处理任务，请完成后停止')
        server.should_exit = True
        return {'accepted': True}

    app.mount('/', child)
    server = uvicorn.Server(uvicorn.Config(app, host=lan_access.listen_host(), port=port, access_log=False))
    if kind == 'merge':
        # 合成/导出界面闲置自停；遮罩页不参与（怕丢未保存的标注）
        def stop_idle_merge():
            # Unregister before Uvicorn stops listening. Shutdown can still be
            # draining sockets, and a live PID alone does not mean it is starting.
            registry.forget('merge', owner_pid=os.getpid())
            server.should_exit = True

        launcher.idle_reaper(seen, lambda: busy() or active, stop_idle_merge, 'merge',
                             logger=lambda message: print(f'[merge] {message}', flush=True))
    server.run()


def main():
    p = argparse.ArgumentParser()
    p.add_argument('service', choices=['merge', 'mask', 'gallery'])
    p.add_argument('--port', type=int, required=True)
    p.add_argument('--root')
    args = p.parse_args()
    if args.service == 'gallery':
        if not args.root or not Path(args.root).is_dir():
            p.error('相册需要一个存在的 --root 目录')
        run_gallery(args.port, args.root)
    else:
        run_asgi(args.service, args.port)


if __name__ == '__main__':
    main()
