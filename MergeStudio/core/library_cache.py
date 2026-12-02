"""Inventory and clear generated preview images and thumbnail buffers."""
from pathlib import Path


def _preview_images(*, clear=False):
    from MergeStudio.api import routes_preview
    folder = routes_preview._cache_dir or Path(routes_preview.__file__).resolve().parents[1] / 'workspace' / 'preview_cache'
    count = size = skipped = 0
    if not folder.is_dir() or folder.is_symlink() or folder.is_junction():
        return count, size, skipped
    for file in folder.iterdir():
        if file.suffix.lower() not in {'.jpg', '.jpeg', '.png', '.webp'} or file.is_symlink() or not file.is_file():
            continue
        try:
            length = file.stat().st_size
            if clear:
                file.unlink()
        except FileNotFoundError:
            continue
        except OSError:
            skipped += 1
            continue
        count += 1
        size += length
    return count, size, skipped


def usage(clear=()):
    from . import project_index, sequence_preview, thumbnails
    preview = 'preview' in clear
    thumbnail = 'thumbnail' in clear
    frames, frame_bytes = sequence_preview.preview_cache_usage(clear=preview)
    images, image_bytes, skipped = _preview_images(clear=preview)
    covers, cover_bytes = project_index.cover_cache_usage(clear=thumbnail)
    strips, strip_bytes = thumbnails.cache_usage(clear=thumbnail)
    return {
        'preview': {'count':frames + images, 'memoryBytes':frame_bytes, 'diskBytes':image_bytes, 'skipped':skipped},
        'thumbnail': {'count':covers + strips, 'memoryBytes':cover_bytes + strip_bytes, 'diskBytes':0, 'skipped':0},
    }
