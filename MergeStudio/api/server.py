"""
FastAPI app factory with CORS, API routes, and SPA fallback.
"""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse


def create_app(*, preview_people=True) -> FastAPI:
    # ★ nan/inf 洗成 null（上游 744d601+ef02fae）：Starlette 的 JSONResponse 用
    #   json.dumps(allow_nan=False)，分析/预览指标算出 nan 时接口整个 500，前端
    #   每轮询一次炸一次。序列化前递归把 nan/inf 换成 None（正常值逐字不动），
    #   并按 60s 节流打出字段路径，方便定位是哪个接口哪个字段。
    import time as _time
    _nan_hits, _nan_last = [], [0.0]

    def _log_nan_path(path):
        _nan_hits.append(path)
        now = _time.time()
        if now - _nan_last[0] >= 60.0:
            _nan_last[0] = now
            print('[api] nan/inf 字段（60s 汇总，已换 null）：%s' % ', '.join(_nan_hits[:8]),
                  flush=True)
            _nan_hits.clear()

    def _json_safe(v, _path='root'):
        if isinstance(v, float):
            if v != v or v in (float('inf'), float('-inf')):
                _log_nan_path(_path)
                return None
            return v
        if isinstance(v, dict):
            return {k: _json_safe(x, f'{_path}.{k}') for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [_json_safe(x, f'{_path}[{i}]') for i, x in enumerate(v)]
        return v

    class _NaNSafeJSONResponse(JSONResponse):
        def render(self, content):
            return super().render(_json_safe(content))

    # ★ 吞掉前端拖进度条 abort 引发的 ConnectionResetError 噪音（上游 83ddc62）：
    #   Windows ProactorEventLoop 在 socket 被对端 RST 时把它当未处理异常打整套
    #   traceback，真问题被淹掉。必须装在 uvicorn 实际用的 loop 上（startup 钩子），
    #   只吞连接重置一族，其余照旧走默认处理。
    @asynccontextmanager
    async def lifespan(_app):
        loop = asyncio.get_running_loop()
        previous_handler = loop.get_exception_handler()

        def _handler(_loop, context):
            exc = context.get('exception')
            if isinstance(exc, (ConnectionResetError, ConnectionAbortedError,
                                BrokenPipeError, TimeoutError)):
                return
            if previous_handler is None:
                _loop.default_exception_handler(context)
            else:
                previous_handler(_loop, context)

        loop.set_exception_handler(_handler)
        try:
            yield
        finally:
            loop.set_exception_handler(previous_handler)
            await cleanup_cache()

    app = FastAPI(title="MergeStudio", version="1.0.0",
                  default_response_class=_NaNSafeJSONResponse, lifespan=lifespan)

    @app.get('/api/preview-people/availability')
    async def preview_people_availability():
        return {'enabled': preview_people}

    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^https?://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def _csrf_origin_guard(request: Request, call_next):
        if request.method in ("POST", "PUT", "DELETE", "PATCH"):
            if request.headers.get("sec-fetch-site", "").lower() == "cross-site":
                return JSONResponse({"detail": "仅允许本机同源请求"}, status_code=403)
            origin = request.headers.get("origin")
            if origin:
                host = request.headers.get("host", "")
                allowed = (f"http://{host}", f"https://{host}")
                hostname = host.rsplit(":", 1)[0].lower() if ":" in host and not host.endswith("]") else host.lower()
                is_local = hostname in ("127.0.0.1", "localhost", "[::1]") or hostname.endswith(".localhost")
                if not is_local or origin not in allowed:
                    return JSONResponse({"detail": "仅允许本机同源请求"}, status_code=403)
        return await call_next(request)

    from MergeStudio.api.routes_analysis import router as analysis_router
    app.include_router(analysis_router, prefix='/api')

    # Register API routes FIRST (takes precedence)
    from MergeStudio.api.routes_project import router as project_router
    from MergeStudio.api.routes_preview import router as preview_router
    from MergeStudio.api.routes_timeline import router as timeline_router
    from MergeStudio.api.routes_export import router as export_router
    from MergeStudio.api.routes_reveal import router as reveal_router
    from MergeStudio.api.media_library import router as library_router
    from MergeStudio.api.routes_alignment import router as alignment_router
    from MergeStudio.api.routes_sequence import router as sequence_router
    from MergeStudio.api.routes_project_archive import router as project_archive_router

    app.include_router(project_router, prefix="/api")
    app.include_router(preview_router, prefix="/api")
    app.include_router(timeline_router, prefix="/api")
    app.include_router(export_router, prefix="/api")
    app.include_router(reveal_router, prefix="/api")
    app.include_router(library_router, prefix="/api")
    app.include_router(alignment_router, prefix="/api")
    app.include_router(sequence_router, prefix="/api")
    app.include_router(project_archive_router, prefix="/api")

    # Serve static UI files (catch-all for non-API paths)
    ui_dir = Path(__file__).parent.parent / "ui"
    _no_cache_headers = {"Cache-Control": "no-cache"}

    # 设计基座：深变三端唯一的 token / 基元文件（assets/ui-kit.css）。
    # 放在 ui 目录之外，三端共用同一份；这里显式路由，不走 ui_dir 静态根。
    _ui_kit = Path(__file__).resolve().parent.parent.parent / "assets" / "ui-kit.css"

    @app.get("/ui-kit.css")
    async def serve_ui_kit():
        if not _ui_kit.exists():
            raise HTTPException(status_code=500, detail=f"ui-kit.css 缺失：{_ui_kit}")
        return FileResponse(str(_ui_kit), media_type="text/css", headers=_no_cache_headers)

    @app.get("/app-shell.js")
    async def serve_app_shell():
        source = _ui_kit.parent / 'app-shell.js'
        return FileResponse(str(source), media_type='application/javascript', headers=_no_cache_headers)

    @app.get("/app-links.json")
    async def serve_app_links():
        """各界面现在的真实地址（端口不写死，见 WebUI/service_registry）。"""
        try:
            from WebUI import service_registry as _services
            return _services.links()
        except Exception:
            return {}

    # 侧边栏自己拉起别的界面（同源，不经过控制中心）
    @app.get('/api/ui-status')
    def ui_status(request: Request):
        # 扩展件场景下可能没有 WebUI（独立安装/精简部署）：降级成「只有自己」，
        # 不要 500——侧边栏只是少几个跨界面跳转，合成功能不受影响。
        try:
            from WebUI import service_launcher
        except Exception:
            return JSONResponse({'ok': True, 'services': {}, 'degraded': 'no-WebUI'},
                                status_code=200)
        code, payload = service_launcher.http_route('/api/ui-status', 'GET', request.headers)
        return JSONResponse(payload, status_code=code)

    @app.post('/api/ui-launch/{key}')
    async def ui_launch(key: str, request: Request):
        body = await request.body()
        try:
            from WebUI import service_launcher
        except Exception:
            return JSONResponse({'ok': False, 'error': '此环境没有 WebUI，无法跨界面启动'},
                                status_code=200)
        code, payload = await asyncio.to_thread(
            service_launcher.http_route, '/api/ui-launch/' + key, 'POST', request.headers, body
        )
        return JSONResponse(payload, status_code=code)

    @app.get('/editor.html')
    async def retired_editor():
        # One supported editing workspace; keep old bookmarks usable.
        return RedirectResponse('/', status_code=307, headers=_no_cache_headers)

    ui_root = ui_dir.resolve()

    @app.get("/{full_path:path}")
    async def serve_ui(full_path: str):
        if not full_path:
            return FileResponse(str(ui_root / 'index.html'), headers=_no_cache_headers)
        if "\x00" in full_path or full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="not found")
        file_path = (ui_root / full_path).resolve()
        if ui_root not in file_path.parents and file_path != ui_root:
            raise HTTPException(status_code=404, detail="not found")
        if file_path.is_file():
            return FileResponse(str(file_path), headers=_no_cache_headers)
        # Fallback to index.html (SPA)
        index = ui_root / "index.html"
        if index.is_file():
            return FileResponse(str(index), headers=_no_cache_headers)
        raise HTTPException(status_code=404, detail="not found")


    async def cleanup_cache():
        try:
            from MergeStudio.api.routes_preview import _cache_dir
            if _cache_dir is not None and _cache_dir.exists():
                import shutil
                shutil.rmtree(str(_cache_dir), ignore_errors=True)
                print("[MergeStudio] Preview cache cleaned up")
        except Exception as e:
            print(f"[MergeStudio] Cache cleanup: {e}")

    return app
