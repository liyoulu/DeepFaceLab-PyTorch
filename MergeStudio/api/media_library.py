"""Local DFM catalogue and streaming video import; no model is loaded by listing."""
import asyncio
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import time
import uuid
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from MergeStudio.core import library_directories
from MergeStudio.core.model_metadata import model_parameters

ROOT = Path(__file__).resolve().parents[2]
MODEL_ROOTS = [Path('D:/Deepfake/模型/DFM'),Path('D:/Deepfake/模型/工作区/Shenbian'),ROOT/'workspace/model',ROOT/'workspace/dfm']
IMPORTS = ROOT/'workspace/merge_imports'
MODEL_FACES = ROOT/'workspace/merge_model_faces'
MAX_MODEL_FACE_BYTES = 12 * 1024**2
EXTERNAL = IMPORTS/'.external.json'   # 按路径引用的片子（不复制）
VIDEO_EXTS = library_directories.VIDEO_EXTS
MAX_VIDEO_BYTES = 20 * 1024**3
STALL_SECONDS = 90          # 这么久没收到一个字节就认为连接已死
ORPHAN_SECONDS = 3600       # 没人认领的 .part 超过一小时就清掉
_cache = (0, [])
_cache_roots = None
router = APIRouter()


def sweep_orphans(now=None, keep=()):
    """删掉被遗弃的 .part：半开连接会让请求永远挂着，句柄和GB级半成品一起泄漏。

    只删一小时以上没再被写过的，正在上传的一定在持续写，不会误伤。
    """
    now = time.time() if now is None else now
    removed = 0
    if not IMPORTS.is_dir():
        return removed
    for path in IMPORTS.glob('*.part'):
        if str(path) in keep:
            continue
        try:
            if now - path.stat().st_mtime < ORPHAN_SECONDS:
                continue
            path.unlink()
            removed += 1
        except OSError:
            continue                      # 还被别的进程占着：下次再说
    return removed



def catalogue(roots=None, *, rescan=False):
    global _cache, _cache_roots
    enabled = library_directories.enabled_models(MODEL_ROOTS) if roots is None else tuple(roots)
    if roots is None and _cache_roots == enabled and not rescan and time.monotonic()-_cache[0] < 10:
        return _cache[1]
    found={}
    for root in enabled:
        root=Path(root)
        if not root.is_dir():continue
        for path in root.rglob('*'):
            suffix=path.suffix.lower()
            if suffix not in ('.dfm','.pth') or not path.is_file():continue
            # .pth 只收完整模型检查点（<name>_SAEHD/_AMP.pth）；encoder/decoder 等组件权重
            # 和 autobackups 里的备份不是可转换模型，列出来只会误导。
            if suffix=='.pth':
                if any(part.lower()=='autobackups' for part in path.parts):continue
                if not re.search(r'_(SAEHD|AMP)\.pth$', path.name, re.I):continue
            real=os.path.normcase(os.path.realpath(path))
            if real in found:continue
            try:
                info = path.stat()
            except OSError:
                continue
            found[real]={'id':hashlib.sha256(real.encode()).hexdigest()[:20],
                'name':path.stem,'path':str(path.resolve()),'label':path.stem,
                'source':root.name,'format':'dfm' if suffix=='.dfm' else 'dfl',
                'size_mb':round(info.st_size/1024**2,1),'modifiedNs':str(info.st_mtime_ns)}
    # 同名 .dfm 已存在时不再列出 .pth：能直接用的优先，避免菜单里出现无意义的转换项。
    dfm_stems={os.path.normcase(row['path'])[:-4] for row in found.values() if row['format']=='dfm'}
    found={real:row for real,row in found.items()
           if row['format']=='dfm' or os.path.normcase(row['path'])[:-4] not in dfm_stems}
    rows=sorted(found.values(),key=lambda row:(row['name'].casefold(),row['path']))
    counts={name:sum(row['name']==name for row in rows) for name in {row['name'] for row in rows}}
    for row in rows:
        if counts[row['name']]>1:row['label']=row['name']+' · '+str(Path(row['path']).parent)
    if roots is None:
        _cache_roots, _cache = enabled, (time.monotonic(), rows)
    return rows


def resolve_model(key):
    match = next((Path(row['path']) for row in catalogue() if row['id']==key),None)
    if match is not None or not re.fullmatch(r'[a-f0-9]{20}', key):
        return match
    enabled = set(library_directories.enabled_models(MODEL_ROOTS))
    previous = [root for root in library_directories.previous_model_roots(MODEL_ROOTS) if root not in enabled]
    return next((Path(row['path']) for row in catalogue(previous) if row['id']==key),None) if previous else None


def trusted(request):
    if request.headers.get('sec-fetch-site', '').lower() == 'cross-site':
        raise HTTPException(403, '仅允许本机同源导入')
    host = request.headers.get('host', '')
    hostname = host.rsplit(':', 1)[0].lower() if ':' in host and not host.endswith(']') else host.lower()
    local = hostname in ('127.0.0.1', 'localhost', '[::1]') or hostname.endswith('.localhost')
    allowed = (f'http://{host}', f'https://{host}')
    origin = request.headers.get('origin')
    if not local or (origin is not None and origin not in allowed):
        raise HTTPException(403, '仅允许本机同源导入')
    referer = request.headers.get('referer')
    if origin is None and referer and not any(referer.startswith(prefix + '/') or referer == prefix for prefix in allowed):
        raise HTTPException(403, '仅允许本机同源导入')


def validate_video_path(raw_path: str) -> Path:
    if not raw_path or '\x00' in raw_path:
        raise HTTPException(400, '素材路径无效')
    source = Path(raw_path).resolve()
    if source.suffix.lower() not in VIDEO_EXTS:
        raise HTTPException(403, '仅允许访问受支持的视频文件')
    if not source.is_file():
        raise HTTPException(404, '素材不存在')
    return source


@router.get('/library/models')
async def models(request:Request, rescan:bool=False):
    trusted(request)
    return {'models':await asyncio.to_thread(_catalogue_with_faces, rescan)}


class DirectoryRow(BaseModel):
    path: str = Field(max_length=2048)
    enabled: bool


class DirectorySettings(BaseModel):
    revision: int
    rows: list[DirectoryRow] = Field(max_length=32)


class CacheSelection(BaseModel):
    kinds: list[str] = Field(min_length=1, max_length=2)


@router.get('/library/directories')
def directory_settings(request: Request):
    trusted(request)
    return library_directories.status(MODEL_ROOTS)


@router.put('/library/directories/{kind}')
def update_directory_settings(kind: str, data: DirectorySettings, request: Request):
    trusted(request)
    try:
        saved = library_directories.save(kind, data.rows, data.revision, MODEL_ROOTS)
    except ValueError as error:
        raise HTTPException(400, str(error))
    if not saved:
        raise HTTPException(409, '目录设置已在另一个窗口更新，请重试')
    return library_directories.status(MODEL_ROOTS)


@router.get('/library/cache')
def library_cache_status(request: Request):
    trusted(request)
    from MergeStudio.core import library_cache
    return library_cache.usage()


@router.post('/library/cache/clear')
def clear_library_cache(data: CacheSelection, request: Request):
    trusted(request)
    if set(data.kinds) - {'preview', 'thumbnail'}:
        raise HTTPException(400, '缓存类型无效')
    from MergeStudio.core import library_cache
    cleared = library_cache.usage(data.kinds)
    return {'cleared':{kind:cleared[kind] for kind in data.kinds}, 'remaining':library_cache.usage()}


def _model_face(key):
    return MODEL_FACES / (key + '.jpg')


def _model_favorite(key):
    return MODEL_FACES / (key + '.favorite')


def _face_revision(path):
    try:
        return str(path.stat().st_mtime_ns)
    except FileNotFoundError:
        return None


def _catalogue_with_faces(rescan):
    return [dict(row, faceRevision=_face_revision(_model_face(row['id'])),
                 favorite=_model_favorite(row['id']).is_file()) for row in catalogue(rescan=rescan)]


async def _catalogued_path(key):
    if not re.fullmatch(r'[a-f0-9]{20}', key):
        raise HTTPException(404, '模型不存在')
    path = await asyncio.to_thread(resolve_model, key)
    if path is None or not path.is_file():
        raise HTTPException(404, '模型不存在')
    return path


@router.get('/library/models/{key}/parameters')
async def model_details(key: str, request: Request):
    trusted(request)
    path = await _catalogued_path(key)
    return await asyncio.to_thread(model_parameters, path)


@router.get('/library/model-groups')
async def model_groups(request: Request):
    trusted(request)
    def read_groups():
        return {row['id']:model_parameters(Path(row['path'])) for row in catalogue()}
    return {'parameters':await asyncio.to_thread(read_groups)}


@router.put('/library/models/{key}/favorite')
async def set_model_favorite(key: str, request: Request):
    trusted(request)
    await _catalogued_path(key)
    try:
        favorite = (await request.json()).get('favorite')
    except (ValueError, AttributeError):
        raise HTTPException(400, '收藏数据无效')
    if not isinstance(favorite, bool):
        raise HTTPException(400, '收藏数据无效')
    marker = _model_favorite(key)
    if favorite:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()
    else:
        marker.unlink(missing_ok=True)
    return {'favorite':favorite}


@router.get('/library/models/{key}/face')
async def get_model_face(key: str, request: Request):
    trusted(request)
    await _catalogued_path(key)
    face = _model_face(key)
    if not face.is_file():
        raise HTTPException(404, '这个模型还没有脸图')
    return FileResponse(face, media_type='image/jpeg', headers={'Cache-Control': 'private, no-cache'})


def _save_model_face(key, data):
    from PIL import Image, ImageOps, UnidentifiedImageError
    try:
        with Image.open(BytesIO(data), formats=['JPEG', 'PNG', 'WEBP', 'GIF', 'BMP']) as image:
            if image.width * image.height > 24_000_000:
                raise HTTPException(400, '脸图像素过大')
            preview = ImageOps.exif_transpose(image)
            preview.thumbnail((640, 640), Image.Resampling.LANCZOS)
            preview = preview.convert('RGB')
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise HTTPException(400, '无法读取图片，请选择 JPG、PNG、WebP、GIF 或 BMP')
    MODEL_FACES.mkdir(parents=True, exist_ok=True)
    target = _model_face(key)
    temporary = target.with_suffix('.' + uuid.uuid4().hex + '.part')
    try:
        preview.save(temporary, format='JPEG', quality=90)
        temporary.replace(target)
        return {'faceRevision': _face_revision(target)}
    finally:
        temporary.unlink(missing_ok=True)


@router.put('/library/models/{key}/face')
async def put_model_face(key: str, request: Request):
    trusted(request)
    await _catalogued_path(key)
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_MODEL_FACE_BYTES:
            raise HTTPException(413, '脸图不能超过 12 MB')
        data.extend(chunk)
    return await asyncio.to_thread(_save_model_face, key, data)


@router.get('/library/videos')
async def videos(request:Request):
    trusted(request)
    rows=[]
    if IMPORTS.is_dir():
        for path in sorted(IMPORTS.iterdir(),key=lambda p:p.stat().st_mtime,reverse=True):
            if path.is_file() and path.suffix.lower() in VIDEO_EXTS:
                rows.append({'path':str(path.resolve()),'name':path.name.split('_',1)[-1]})
    # 按路径引用的片子：不复制，直接指向原文件；文件没了就不再列出
    inside={str(path.resolve()) for path in IMPORTS.iterdir() if path.is_file()} if IMPORTS.is_dir() else set()
    for path in external_paths():
        if path.is_file() and str(path) not in inside:
            rows.append({'path':str(path),'name':path.name,'external':True})
    return {'videos':rows}


def external_paths():
    try:
        rows=json.loads(EXTERNAL.read_text('utf-8'))
    except (OSError,ValueError):
        return []
    return [Path(row) for row in rows if isinstance(row,str)]


def normalize_path(raw):
    """把剪贴板里各种写法收敛成一条本地路径。

    认这些：裸路径、带引号的（资源管理器「复制文件地址」）、
    file:///D:/a.mp4 这种 URL、以及用了正斜杠的。
    """
    text=str(raw or '').strip()
    # 多行时只取第一条非空的（从终端里复制容易带上提示符）
    for line in text.splitlines():
        if line.strip():
            text=line.strip()
            break
    text=text.strip('"\'“”‘’ \t')
    if text.lower().startswith('file:'):
        from urllib.parse import unquote,urlparse
        parsed=urlparse(text)
        text=unquote(parsed.path or '')
        if not text and parsed.netloc:                 # file://server/share/x
            text='//'+parsed.netloc+(parsed.path or '')
        text=text.lstrip('/') if re.match(r'^/[A-Za-z]:',text) else text
    if os.name=='nt':
        text=text.replace('/', '\\')
    return text.strip('"\' ')


def remember_external(path):
    rows=[row for row in external_paths() if str(row).casefold()!=str(path).casefold()]
    rows.insert(0,path)
    try:
        EXTERNAL.parent.mkdir(parents=True,exist_ok=True)
        EXTERNAL.write_text(json.dumps([str(row) for row in rows[:40]],ensure_ascii=False,indent=0),'utf-8')
    except OSError:
        pass


@router.get('/browse')
async def browse(request:Request,path:str=''):
    """列目录：本机后端直接读盘，不经过浏览器上传。

    没给 path 时从「视频」文件夹起步（视频一般就在那儿），不是一上来就怼盘符；
    盘符列表放在栈顶：任何盘符根目录继续往上就是它。
    """
    trusted(request)
    if not path.strip():
        home=Path.home()
        start=home/'Videos'
        if not start.is_dir():start=home if home.is_dir() else Path('C:\\')
        try:
            return _listing(start)
        except HTTPException:
            pass
        rows=[]
        for letter in 'CDEFGHIJ':
            root=Path(letter+':\\')
            try:
                if root.is_dir():rows.append({'name':letter+':\\','path':letter+':\\'})
            except OSError:
                continue
        return {'path':'','parent':'','dirs':rows,'videos':[]}
    return _listing(Path(path))


def _listing(base):
    try:
        if not base.is_dir():raise HTTPException(400,'目录不存在')
        dirs=[];files=[]
        with os.scandir(base) as entries:
            for entry in entries:
                try:
                    if entry.name.startswith('.') or entry.name=='$RECYCLE.BIN':continue
                    if entry.is_dir():
                        dirs.append({'name':entry.name,'path':entry.path})
                    elif entry.is_file() and Path(entry.name).suffix.lower() in VIDEO_EXTS:
                        files.append({'name':entry.name,'path':entry.path,
                                      'size_mb':round(entry.stat().st_size/1024**2,1)})
                except OSError:
                    continue
    except OSError as error:
        raise HTTPException(400,'打不开目录：%s'%error)
    dirs.sort(key=lambda row:row['name'].casefold())
    files.sort(key=lambda row:row['name'].casefold())
    # 盘符根目录再往上就是盘符列表（parent 是空串）
    parent=str(base.parent) if base.parent!=base else ''
    return {'path':str(base),'parent':parent,'dirs':dirs[:400],'videos':files[:400]}




@router.post('/videos/open')
async def open_by_path(request:Request):
    """直接用磁盘上的原文件，不复制、不上传。

    剪贴板里可能粘的是文件夹、带引号、或者 file:/// 开头的地址，这里一并认。
    """
    trusted(request)
    try:payload=await request.json()
    except (ValueError,UnicodeDecodeError):raise HTTPException(400,'请求格式不对')
    target=Path(normalize_path(payload.get('path','')))
    if not str(target).strip() or str(target)=='.':
        raise HTTPException(400,'路径是空的')
    if target.is_dir():
        return {'status':'dir','path':str(target)}      # 给前端：改成浏览这个目录
    if not target.is_file():raise HTTPException(400,'找不到这个文件：%s'%target)
    if target.suffix.lower() not in VIDEO_EXTS:
        raise HTTPException(400,'请选择 MP4、MOV、MKV、AVI、WebM 或 M4V 视频')
    import cv2
    capture=cv2.VideoCapture(str(target))
    try:
        if not capture.isOpened() or capture.get(cv2.CAP_PROP_FRAME_COUNT)<1:
            raise HTTPException(400,'文件不是可读取的视频')
    finally:capture.release()
    remember_external(target)
    return {'status':'ok','path':str(target),'name':target.name,'external':True}


@router.post('/videos/import')
async def import_video(request:Request,name:str,project_id:str|None=None):
    trusted(request)
    clean=re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',name).strip(' .')
    if not clean or Path(clean).suffix.lower() not in VIDEO_EXTS:
        raise HTTPException(400,'请导入 MP4、MOV、MKV、AVI、WebM 或 M4V 视频')
    clean=Path(clean).stem[:160]+Path(clean).suffix.lower()
    try:length=int(request.headers.get('content-length','0'))
    except ValueError:raise HTTPException(400,'无效文件长度')
    if length>MAX_VIDEO_BYTES:
        raise HTTPException(413,'视频超过 20 GB 导入限制')
    if project_id:
        from MergeStudio.core.project_media import media_folder
        try:
            folder = media_folder(project_id) / uuid.uuid4().hex
        except (ValueError, OSError) as error:
            raise HTTPException(400, str(error)) from error
        folder.mkdir(parents=True)
        target = folder / clean
    else:
        IMPORTS.mkdir(parents=True,exist_ok=True)
        sweep_orphans()
        target=IMPORTS/(uuid.uuid4().hex[:12]+'_'+clean)
    partial=target.with_suffix(target.suffix+'.part')
    try:
        size=0
        chunks=request.stream()
        with partial.open('wb') as stream:
            while True:
                # 客户端掉线但连接没被内核回收时，stream() 会一直等下去：
                # 超时就当断线，走 finally 把半成品删掉，别挂着句柄和内存。
                try:
                    chunk=await asyncio.wait_for(chunks.__anext__(),STALL_SECONDS)
                except StopAsyncIteration:
                    break
                except asyncio.TimeoutError:
                    raise HTTPException(408,'上传中断：长时间没有收到数据')
                size+=len(chunk)
                if size>MAX_VIDEO_BYTES:raise HTTPException(413,'视频超过 20 GB 导入限制')
                stream.write(chunk)
        import cv2
        capture=cv2.VideoCapture(str(partial))
        try:
            if not capture.isOpened() or capture.get(cv2.CAP_PROP_FRAME_COUNT)<1:
                raise HTTPException(400,'文件不是可读取的视频')
        finally:capture.release()
        partial.replace(target)
        return {'status':'ok','path':str(target),'name':clean,'size':size}
    finally:
        partial.unlink(missing_ok=True)
        if project_id and not target.exists():
            target.parent.rmdir()
