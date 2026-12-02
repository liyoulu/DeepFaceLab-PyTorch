from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware

from MaskProcessor.api.routes_project import router as project_router
from MaskProcessor.api.routes_image import router as image_router
from MaskProcessor.api.routes_mask import router as mask_router
from MaskProcessor.api.routes_xseg import router as xseg_router
from MaskProcessor.api.routes_progress import router as progress_router

app = FastAPI(title="Mask Processor", version="2.0.0")

app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


# Middleware: disable caching for all static UI files
class NoCacheMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        path = request.url.path
        if path.startswith("/api") or path.startswith("/ws"):
            return response
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
        return response


app.add_middleware(NoCacheMiddleware)

app.include_router(project_router, prefix="/api")
app.include_router(image_router, prefix="/api")
app.include_router(mask_router, prefix="/api")
app.include_router(xseg_router, prefix="/api")
app.include_router(progress_router, prefix="/api")

# 与训练监控/相册/变脸共用一份侧边栏（assets/app-shell.js）和设计基座。
# 必须在下方 StaticFiles 挂载 "/" 之前定义，否则会被静态根吞掉。
_assets = Path(__file__).resolve().parents[2] / "assets"


@app.get("/app-shell.js")
async def serve_app_shell():
    return FileResponse(str(_assets / "app-shell.js"), media_type="application/javascript")


@app.get("/ui-kit.css")
async def serve_ui_kit():
    return FileResponse(str(_assets / "ui-kit.css"), media_type="text/css")


@app.get("/app-links.json")
async def serve_app_links():
    """各界面现在的真实地址（端口不写死，见 WebUI/service_registry）。"""
    try:
        from WebUI import service_registry as _services
        return JSONResponse(_services.links())
    except Exception:
        return JSONResponse({})


# 侧边栏自己拉起别的界面（同源，不经过控制中心）
@app.get("/api/ui-status")
async def ui_status(request: Request):
    from WebUI import service_launcher
    code, payload = service_launcher.http_route("/api/ui-status", "GET", request.headers)
    return JSONResponse(payload, status_code=code)


@app.post("/api/ui-launch/{key}")
async def ui_launch(key: str, request: Request):
    from WebUI import service_launcher
    body = await request.body()
    code, payload = service_launcher.http_route("/api/ui-launch/" + key, "POST", request.headers, body)
    return JSONResponse(payload, status_code=code)


# Mount static UI files if ui/ directory exists
ui_dir = Path(__file__).parent.parent / "ui"
if ui_dir.exists():
    app.mount("/", StaticFiles(directory=str(ui_dir), html=True), name="ui")
