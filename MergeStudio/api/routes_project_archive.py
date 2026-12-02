"""Web archive access is limited to the server's managed archive library."""
import re
import sqlite3
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from MergeStudio.core import project_archive as archive, project_document as projects

router = APIRouter(prefix='/project-archives')
WORKSPACE = projects.STORE.parents[2] / 'workspace'
LIBRARY = WORKSPACE / 'project-archives'


class ArchiveRequest(BaseModel):
    projectId: str


def _library():
    workspace = WORKSPACE.resolve(strict=True)
    if workspace != WORKSPACE or LIBRARY.is_symlink() or LIBRARY.is_junction():
        raise ValueError('工程库目录位置无效')
    return LIBRARY


def _folder(archive_id):
    if not re.fullmatch('[0-9a-f]{32}', archive_id):
        raise ValueError('工程归档 ID 无效')
    root = _library()
    folder = root / archive_id
    if folder.resolve() != folder:
        raise ValueError('工程归档目录位置无效')
    return folder


def _operation(action, *args, **kwargs):
    try:
        return action(*args, **kwargs)
    except FileNotFoundError as error:
        raise HTTPException(404, '找不到工程或归档所需文件') from error
    except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error) as error:
        raise HTTPException(400, str(error)) from error


def _summary(folder):
    result = archive.inspect(folder)
    result.pop('path')
    return dict(result, id=folder.name)


@router.get('')
def list_archives():
    root = _operation(_library)
    items = []
    if root.is_dir():
        for entry in sorted(root.iterdir()):
            if entry.is_dir() and re.fullmatch('[0-9a-f]{32}', entry.name):
                try:
                    items.append(_summary(_folder(entry.name)))
                except (OSError, ValueError, KeyError, TypeError, AttributeError):
                    continue
    return {'archives': items}


@router.post('')
def create(req: ArchiveRequest):
    root = _operation(_library)
    root.mkdir(exist_ok=True)
    folder = _operation(_folder, uuid4().hex)
    _operation(archive.pack, req.projectId, folder, media_root=WORKSPACE)
    return _operation(_summary, folder)


@router.get('/{archive_id}/cover')
def cover(archive_id: str):
    folder = _operation(_folder, archive_id)
    return FileResponse(_operation(archive.cover_path, folder), media_type='image/jpeg',
                        headers={'Cache-Control': 'no-store'})


@router.post('/{archive_id}/import')
def import_archive(archive_id: str):
    return _operation(archive.unpack, _operation(_folder, archive_id))
