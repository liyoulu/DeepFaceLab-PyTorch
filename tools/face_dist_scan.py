"""扫描一个脸集目录，算每张脸的 yaw/pitch，写进 metadata.h5。

为什么需要它：SampleViz 只读 metadata.h5（h5py 缓存），不会自己检测人脸。
脸册里的 src/dst 目录通常没有这个文件，所以「角度分布」打不开。

它复用两件已有的东西，不重写：
- 检测/标记：MergeStudio 的 insightface-2d106det（~14 ms/张，GPU 可用）
- 缓存格式：samplelib.page_sample_viz 的 _save_cache_entry（cache_version=4）

跑法：
  python tools/face_dist_scan.py <目录> [--limit N]
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

EXTS = ('.jpg', '.jpeg', '.png', '.webp')


def angles_from_landmarks(points):
    """\u7528\u4e94\u5b98\u4f4d\u7f6e\u4f30\u7b97 yaw/pitch\uff08\u5ea6\uff09\u3002

    points: 106 \u70b9\u7684 (x, y) \u6570\u7ec4\uff08insightface-2d106det \u987a\u5e8f\uff09
    yaw   = \u9f3b\u5b50\u76f8\u5bf9\u4e24\u773c\u4e2d\u70b9\u7684\u6c34\u5e73\u504f\u79fb\uff08\u5de6\u53f3\u8f6c\u5934\uff09
    pitch = \u9f3b\u5b50\u76f8\u5bf9\u4e24\u773c\u4e2d\u70b9\u7684\u5782\u76f4\u504f\u79fb\uff08\u4fef\u4ef0\uff09
    """
    import numpy as np
    pts = np.asarray(points, np.float32)
    if pts.ndim != 2 or pts.shape[0] < 96:
        return None, None
    # 106 \u70b9\u91cc\uff1a\u53f3\u773c\u4e2d\u5fc3 ~54-59\uff0c\u5de6\u773c\u4e2d\u5fc3 ~72-77\uff0c\u9f3b\u5c16 ~86
    right_eye = pts[54:60].mean(axis=0)
    left_eye = pts[72:78].mean(axis=0)
    nose = pts[86]
    eye_mid = (right_eye + left_eye) / 2.0
    span = float(np.linalg.norm(left_eye - right_eye)) or 1.0
    yaw = math.degrees(math.atan2(float(nose[0] - eye_mid[0]), span))
    pitch = math.degrees(math.atan2(float(nose[1] - eye_mid[1]), span))
    return round(yaw, 2), round(pitch, 2)


def scan(folder, limit=None, progress=None, stop=None):
    """\u626b\u63cf\u76ee\u5f55\uff0c\u5199 metadata.h5\uff0c\u8fd4\u56de\u7edf\u8ba1\u3002"""
    import cv2
    from MergeStudio.core.detector.factory import DetectorFactory, LandmarkFactory
    from xlib.onnxruntime import get_cpu_device_info
    from samplelib import page_sample_viz as viz

    folder = Path(folder)
    if not folder.is_dir():
        raise ValueError(f'\u76ee\u5f55\u4e0d\u5b58\u5728\uff1a{folder}')
    files = [p for p in sorted(folder.iterdir()) if p.suffix.lower() in EXTS and p.is_file()]
    if limit:
        files = files[:int(limit)]
    if not files:
        raise ValueError('\u76ee\u5f55\u91cc\u6ca1\u6709\u56fe\u7247')

    device = get_cpu_device_info()
    detector = DetectorFactory.create('RetinaFace_10g', device)
    landmarker = LandmarkFactory.create('insightface-2d106det', device)
    metadata = folder / 'metadata.h5'

    done = skipped = failed = 0
    for index, path in enumerate(files, 1):
        if stop is not None and stop():
            break
        image = cv2.imread(str(path))
        if image is None:
            failed += 1
        else:
            try:
                # 用项目自带的 detect_evidence：它会把 detector 和 landmarker
                # 按正确顺序串起来，并把关键点写回 face
                from MergeStudio.core.merge_diagnostics import detect_evidence
                faces, _ = detect_evidence(detector, landmarker, image, margin=0.4, detection_angles=[0])
            except Exception:
                faces = []
            if not faces:
                skipped += 1
            else:
                try:
                    yaw, pitch = angles_from_landmarks(faces[0].get('landmarks'))
                except Exception:
                    yaw, pitch = None, None
                if yaw is None:
                    skipped += 1
                else:
                    viz._save_cache_entry(metadata, path.name, yaw, pitch)
                    done += 1
        if progress is not None:
            progress(index, len(files), path.name)
    return {'total': len(files), 'done': done, 'skipped': skipped,
            'failed': failed, 'metadata': str(metadata)}


BINS_NAME = '.dist-bins.json'


def bins_from_cache(cache, ny=36, np_=28):
    """把 {name: (yaw, pitch)} 聚合成直方图分箱（与脸册 popover 同一格式）。"""
    yaw_bins = [0] * ny
    pitch_bins = [0] * np_
    grid = [[0] * ny for _ in range(np_)]
    for _name, (yaw, pitch) in (cache or {}).items():
        yi = int((max(-45.0, min(45.0, float(yaw))) + 45.0) / 90.0 * ny)
        pi = int((max(-35.0, min(35.0, float(pitch))) + 35.0) / 70.0 * np_)
        yi = min(ny - 1, max(0, yi)); pi = min(np_ - 1, max(0, pi))
        yaw_bins[yi] += 1
        pitch_bins[pi] += 1
        grid[pi][yi] += 1
    return {'count': len(cache or {}),
            'yaw': {'min': -45, 'max': 45, 'bins': yaw_bins},
            'pitch': {'min': -35, 'max': 35, 'bins': pitch_bins},
            'grid': grid}


def write_bins(folder):
    """读 metadata.h5 → 写一份几百字节的分箱缓存，弹窗打开就不用读 300MB。"""
    import json
    from samplelib import page_sample_viz as viz
    folder = Path(folder)
    meta = folder / 'metadata.h5'
    if not meta.is_file():
        raise ValueError(f'没有 metadata.h5：{meta}')
    cache = viz._load_cache(meta)
    payload = bins_from_cache(cache)
    st = meta.stat()
    # 记下源文件特征，层面变了就能自动失效
    payload['source'] = {'mtime_ns': int(st.st_mtime_ns), 'size': int(st.st_size)}
    out = folder / BINS_NAME
    out.write_text(json.dumps(payload), encoding='utf-8')
    return str(out)


def main():
    parser = argparse.ArgumentParser(description='\u626b\u63cf\u8138\u96c6\u5e76\u751f\u6210\u89d2\u5ea6\u5206\u5e03\u7f13\u5b58')
    parser.add_argument('folder')
    parser.add_argument('--limit', type=int, default=0)
    parser.add_argument('--bins-only', action='store_true', help='只把已有 metadata.h5 转成分箱 json')
    args = parser.parse_args()
    if args.bins_only:
        print('已写入:', write_bins(args.folder))
        return

    def report(i, n, name):
        if i % 20 == 0 or i == n:
            print(f'\r\u626b\u63cf {i}/{n} {name[:28]:28s}', end='', flush=True)

    stats = scan(args.folder, args.limit or None, progress=report)
    print()
    print('完成：', stats)
    from samplelib import page_sample_viz as viz
    cache = viz._load_cache(Path(stats['metadata']))
    print('缓存可读回：', len(cache), '条', list(cache.items())[:3])


if __name__ == '__main__':
    main()
