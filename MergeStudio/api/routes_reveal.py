"""在资源管理器中定位导出结果或登记过的视频。

安全约束：本机同源。导出定位限制路径，视频定位通过库中 ID 查找。
"""
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

router = APIRouter()


class RevealRequest(BaseModel):
    path: str


def _workspace_root() -> Path:
    try:
        from MergeStudio.api.routes_preview import _get_cache_dir
        # cache_dir 在 MergeStudio/workspace 下，项目根是它的上两级
        return Path(_get_cache_dir()).parents[1]
    except Exception:
        return Path(__file__).resolve().parents[2] / "workspace"


def _require_local(request: Request):
    from WebUI.service_launcher import _trusted
    if not _trusted(request.headers):
        raise HTTPException(403, '仅允许本机同源打开文件夹')


def _select_in_explorer(path: Path):
    from tools.faceid_browser import reveal_file_in_explorer
    reveal_file_in_explorer(str(path))


def _reveal_file(path: Path):
    if not path.is_file():
        raise HTTPException(404, '文件已移动或不存在')
    try:
        _select_in_explorer(path.resolve())
    except OSError as error:
        raise HTTPException(500, '无法打开资源管理器') from error
    return {"status": "ok"}


@router.post("/project-index/videos/{video_id}/reveal")
def video_reveal(video_id: str, request: Request):
    from MergeStudio.core import project_index
    _require_local(request)
    video = project_index.catalogue(project_index.read()).get(video_id)
    if video is None:
        raise HTTPException(404, '资源库中没有这个视频')
    return _reveal_file(Path(video['path']))


@router.post("/export/reveal")
def export_reveal(req: RevealRequest, request: Request):
    _require_local(request)
    target = Path(req.path)
    root = _workspace_root().resolve()
    try:
        target_resolved = target.resolve()
    except OSError:
        return {"status": "error", "message": "invalid path"}

    from MergeStudio.api.routes_export import completed_output
    try:
        current_result = completed_output() == target_resolved
    except HTTPException:
        current_result = False
    if not current_result and root not in target_resolved.parents and target_resolved != root:
        return {"status": "error", "message": "path outside workspace"}

    if not target_resolved.exists():
        return {"status": "error", "message": "file not found"}

    try:
        _select_in_explorer(target_resolved)
    except OSError:
        return {"status": "error", "message": "unable to reveal file"}
    return {"status": "ok"}
