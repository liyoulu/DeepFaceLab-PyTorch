"""给缺 dFLd 元数据的 PNG 脸图补 landmark（FAN 现场检测）。

适用：被重编码/重导出而丢失 DFL 元数据的 aligned 脸图（如 pxNNNN__ 批次）。
原理：FAN(2DFAN) 现场检测 68 点 → 只往 PNG 里插入 dFLd 私有块（IHDR 之后），
      IDAT 像素数据原样保留，无损；--revert 可删块完全还原。

用法:
  python tools/fix_dfld_metadata.py <目录> [--apply] [--limit N] [--revert] [--report]

  (不加 --apply 为 dry-run：只统计缺元数据的图并抽样检测验证)
  --apply   原地插入 dFLd（已含 dFLd 的跳过）
  --revert  删除 dFLd（还原成原始无元数据状态）
  --limit   最多处理 N 张（测试用）
  --report  打印每张的点位范围与耗时
"""
import argparse
import os
import pickle
import struct
import sys
import time
import zlib

import numpy as np
import cv2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAN_ONNX = os.path.join(ROOT, 'modelhub', 'onnx', 'FAN', '2DFAN.onnx')
EXTS = ('.png',)
_sess = [None]


def _fan_session():
    if _sess[0] is None:
        import onnxruntime as ort
        _sess[0] = ort.InferenceSession(FAN_ONNX, providers=['CPUExecutionProvider'])
    return _sess[0]


def fan_landmarks(img):
    """整图为对齐脸时的 68 点检测（BGR ndarray）→ list [[x,y], ...] 或 None"""
    h, w = img.shape[:2]
    s = _fan_session()
    center = np.array([w / 2.0, h / 2.0], dtype=np.float32)
    # aligned whole_face 图：人脸约填满图，rect ≈ 整图 → scale = 长边/195
    scale = max(w, h) / 195.0
    h2 = 200.0 * scale
    sx = 256.0 / h2
    tx = 256.0 * (-center[0] / h2 + 0.5)
    ty = 256.0 * (-center[1] / h2 + 0.5)
    m = np.array([[sx, 0, tx], [0, sx, ty]], dtype=np.float32)
    crop = cv2.warpAffine(img, m, (256, 256), flags=cv2.INTER_LINEAR)
    rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
    x = (rgb.astype(np.float32) / 255.0).transpose(2, 0, 1)[None]
    pred = s.run(None, {s.get_inputs()[0].name: x})[0]
    a = pred[0]
    ch, ah, aw = a.shape
    idx = a.reshape((ch, ah * aw)).argmax(1)
    sx64 = float(aw) / h2
    tx64 = float(aw) * (-center[0] / h2 + 0.5)
    ty64 = float(aw) * (-center[1] / h2 + 0.5)
    pts = []
    for i in range(ch):
        pX = int(idx[i] % aw)
        pY = int(idx[i] // aw)
        ox = float(((pX + 0.5) - tx64) / sx64)
        oy = float(((pY + 0.5) - ty64) / sx64)
        pts.append([ox, oy])
    return pts


def _chunk_positions(data):
    """返回 PNG 各 chunk 的 (类型, 起始, 长度) 列表"""
    out = []
    pos = 8
    while pos + 8 <= len(data):
        ln = struct.unpack('>I', data[pos:pos + 4])[0]
        ct = data[pos + 4:pos + 8]
        out.append((ct, pos, ln))
        if ct == b'IDAT':
            break
        pos += 12 + ln
    return out


def has_dfld(fp):
    try:
        with open(fp, 'rb') as f:
            data = f.read()
    except OSError:
        return False
    if not data.startswith(b'\x89PNG'):
        return False
    for ct, _, ln in _chunk_positions(data):
        if ct == b'IDAT':
            return False
        if ct == b'dFLd':
            return True
    return False


def insert_dfld(fp, landmarks):
    with open(fp, 'rb') as f:
        data = f.read()
    chunks = _chunk_positions(data)
    ins = None
    for ct, pos, ln in chunks:
        if ct == b'IHDR':
            ins = pos + 12 + ln
            break
    if ins is None:
        raise RuntimeError('no IHDR')
    w = struct.unpack('>I', data[16:20])[0]
    h = struct.unpack('>I', data[20:24])[0]
    # 写 image_to_face_mat（MergeStudio 合并会读）——由 landmark + whole_face 模板算出
    mat = None
    try:
        sys.path.insert(0, ROOT)
        from facelib import LandmarksProcessor, FaceType
        mat = LandmarksProcessor.get_transform_mat(np.array(landmarks, dtype=np.float32), w, FaceType.WHOLE_FACE).tolist()
    except Exception:
        mat = None
    payload = pickle.dumps({
        'face_type': 'whole_face',
        'landmarks': [[float(p[0]), float(p[1])] for p in landmarks],
        'image_size': [w, h],
        'image_to_face_mat': mat,
    })
    crc = zlib.crc32(b'dFLd' + payload) & 0xffffffff
    chunk = struct.pack('>I', len(payload)) + b'dFLd' + payload + struct.pack('>I', crc)
    new = data[:ins] + chunk + data[ins:]
    tmp = fp + '.tmp'
    with open(tmp, 'wb') as f:
        f.write(new)
    os.replace(tmp, fp)


def strip_dfld(fp):
    with open(fp, 'rb') as f:
        data = f.read()
    chunks = _chunk_positions(data)
    rm = [(pos, ln) for ct, pos, ln in chunks if ct == b'dFLd']
    if not rm:
        return False
    out = []
    last = 0
    for pos, ln in rm:
        out.append(data[last:pos])
        last = pos + 12 + ln
    out.append(data[last:])
    new = b''.join(out)
    tmp = fp + '.tmp'
    with open(tmp, 'wb') as f:
        f.write(new)
    os.replace(tmp, fp)
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('dir')
    ap.add_argument('--apply', action='store_true')
    ap.add_argument('--revert', action='store_true')
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--report', action='store_true')
    args = ap.parse_args()

    base = args.dir
    fs = sorted(f for f in os.listdir(base) if f.lower().endswith(EXTS))
    todo = [f for f in fs if not has_dfld(os.path.join(base, f))]
    print(f'目录: {base}')
    print(f'PNG 总数: {len(fs)}  缺 dFLd: {len(todo)}  已有: {len(fs) - len(todo)}')
    if args.revert:
        n = 0
        for f in fs:
            if has_dfld(os.path.join(base, f)) and strip_dfld(os.path.join(base, f)):
                n += 1
        print(f'已删除 dFLd 的图: {n}')
        return
    if not todo:
        return
    if args.limit:
        todo = todo[:args.limit]
    if not args.apply:
        # dry-run：抽样 3 张检测看点位是否合理
        for f in todo[:3]:
            fp = os.path.join(base, f)
            img = cv2.imdecode(np.fromfile(fp, dtype=np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                print(f'  [跳过] 读取失败 {f}')
                continue
            t0 = time.time()
            pts = fan_landmarks(img)
            xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
            h, w = img.shape[:2]
            print(f'  {f[:60]}: {w}x{h} x[{min(xs):.0f}-{max(xs):.0f}] y[{min(ys):.0f}-{max(ys):.0f}] '
                  f'跨宽 {(max(xs)-min(xs))/w*100:.0f}% {(time.time()-t0)*1000:.0f}ms')
        print('(dry-run，未写入。加 --apply 执行)')
        return
    n_ok = n_fail = 0
    t0 = time.time()
    for i, f in enumerate(todo, 1):
        fp = os.path.join(base, f)
        try:
            img = cv2.imdecode(np.fromfile(fp, dtype=np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                n_fail += 1
                continue
            pts = fan_landmarks(img)
            insert_dfld(fp, pts)
            n_ok += 1
        except Exception as e:
            n_fail += 1
            print(f'  [失败] {f}: {e}')
        if args.report and i % 50 == 0:
            print(f'  ... {i}/{len(todo)}  {time.time()-t0:.0f}s')
    print(f'完成: 补写 {n_ok} 张, 失败 {n_fail}, 耗时 {time.time()-t0:.1f}s')


if __name__ == '__main__':
    sys.exit(main())
