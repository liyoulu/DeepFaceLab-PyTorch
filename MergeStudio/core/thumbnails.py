"""A strip of small frames for the timeline: one request per clip, one cache entry per source.

Frames are drawn onto a single canvas left to right, at the size the strip actually shows
them, so a long clip does not cost one JPEG per frame over the wire or one image element
per frame in the page.
"""
import os
from pathlib import Path
import subprocess
import threading

import cv2
import numpy as np

MAX_CELLS = 16            # a clip asks for more, the strip gives what a 54px row can show
CACHE = {}
CACHED_SOURCES = 6
LOCK = threading.Lock()
_CAPTURES = {}


def cache_usage(*, clear=False):
    with LOCK:
        count = len(CACHE)
        size = sum(len(data) for data, _ in CACHE.values())
        if clear:
            CACHE.clear()
    return count, size


def _capture(path):
    """One capture handle per source, reused; seeking is cheap and reopening is not."""
    cap = _CAPTURES.get(path)
    if cap is None:
        cap = _CAPTURES[path] = cv2.VideoCapture(path)
    return cap


def _read(cap, path, frame):
    cap.set(cv2.CAP_PROP_POS_FRAMES, frame)
    ok, image = cap.read()
    if not ok:
        try:
            cap.release()
        except Exception:
            pass
        cap = _CAPTURES[path] = cv2.VideoCapture(path)
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame)
        ok, image = cap.read()
    return ok, image


def _read_av1_thumbnail(path, frame, fps, height):
    # Timeline cells are for orientation. A nearby keyframe is enough and
    # avoids decoding a long AV1 group of pictures for every small thumbnail.
    ffmpeg = Path(__file__).resolve().parents[2] / 'ffmpeg' / 'ffmpeg.exe'
    try:
        result = subprocess.run([
            str(ffmpeg), '-nostdin', '-loglevel', 'error', '-threads', '2',
            '-ss', str(frame / fps), '-noaccurate_seek', '-i', path,
            '-map', '0:v:0', '-frames:v', '1', '-an', '-filter_threads', '1',
            '-vf', f'scale=-2:{height}', '-f', 'image2pipe', '-vcodec', 'mjpeg', 'pipe:1',
        ], capture_output=True, timeout=4, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode or not result.stdout:
        return None
    return cv2.imdecode(np.frombuffer(result.stdout, dtype=np.uint8), cv2.IMREAD_COLOR)


def strip(video, count, height=54, *, start=0, end=None, samples=None, offset=0, cell_width=None):
    """Encode one tile from an evenly spaced sequence of thumbnails for a clip.

    End is exclusive. The sample indices are relative to the entire clip so
    decoding separate tiles gives the same sample locations as one long strip.
    """
    path = os.path.abspath(video)
    count = max(1, min(MAX_CELLS, int(count)))
    height = max(24, min(160, int(height)))
    if start < 0 or offset < 0 or (samples is not None and samples < 1):
        raise ValueError('缩略图采样范围无效')
    stat = os.stat(path)
    key = (path, stat.st_size, stat.st_mtime_ns, height, count, start, end, samples, offset, cell_width)
    with LOCK:
        hit = CACHE.pop(key, None)
        if hit is not None:
            CACHE[key] = hit
            return hit
        cap = _capture(path)
        if not cap.isOpened():
            raise ValueError('无法打开素材')
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        end = total if end is None else min(end, total)
        length = end - start
        if length <= 0:
            raise ValueError('缩略图采样范围无效')
        if samples is not None:
            samples = min(samples, length)
            if offset >= samples:
                raise ValueError('缩略图采样位置超出范围')
            count = min(count, samples - offset)
        else:
            samples = count
        width = max(1, min(512, round(height * _aspect(cap)))) if cell_width is None else max(1, min(160, cell_width))
        cells = []
        fps = cap.get(cv2.CAP_PROP_FPS)
        codec = int(cap.get(cv2.CAP_PROP_FOURCC))
        fast_av1 = fps > 0 and codec in (cv2.VideoWriter_fourcc(*'av01'), cv2.VideoWriter_fourcc(*'AV01'))
        for index in range(offset, offset + count):
            frame = start + round(index * (length - 1) / max(1, samples - 1))
            image = _read_av1_thumbnail(path, frame, fps, height) if fast_av1 else None
            if image is None:
                ok, image = _read(cap, path, frame)
                cap = _CAPTURES[path]
            else:
                ok = True
            if ok and image is not None:
                if cell_width is not None:
                    h, w = image.shape[:2]
                    crop_width = max(1, min(w, round(h * width / height)))
                    left = (w - crop_width) // 2
                    image = image[:, left:left + crop_width]
                tile = cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA)
                cells.extend([tile] * (index - offset + 1 - len(cells)))
            elif cells:
                cells.append(cells[-1])
        if not cells:
            raise ValueError('这一段没有可读取的画面')
        while len(cells) < count:
            cells.append(cells[-1])
        canvas = np.hstack(cells)
        ok, encoded = cv2.imencode('.jpg', canvas, [cv2.IMWRITE_JPEG_QUALITY, 78])
        if not ok:
            raise ValueError('缩略图编码失败')
        result = (encoded.tobytes(), 'image/jpeg')
        CACHE[key] = result
        while len(CACHE) > CACHED_SOURCES * 4:
            CACHE.pop(next(iter(CACHE)))
    return result


def _aspect(cap):
    """Keep the strip's cells in the source's shape without reading a frame first."""
    width = cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 16
    height = cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 9
    return float(width) / float(height) if height else 16 / 9


def release(video):
    """Windows keeps a handle on the file; drop it when a source is closed."""
    with LOCK:
        cap = _CAPTURES.pop(os.path.abspath(video), None)
        for key in [key for key in CACHE if key[0] == os.path.abspath(video)]:
            CACHE.pop(key, None)
    if cap is not None:
        try:
            cap.release()
        except Exception:
            pass
