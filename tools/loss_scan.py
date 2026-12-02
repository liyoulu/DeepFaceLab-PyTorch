# loss_scan.py — 逐图「重建 loss」打分（用已训练 .dfm），用于筛高 loss 脸图
# 原理：DFM 输入一张对齐脸 -> 输出模型重建的同一张脸；两者 L1 差 = 该图重建误差。
#       误差大 = 模型学不动这张图（遮挡/侧脸/糊/错标/非本人），即训练里的高 loss 图。
#
# 用法:
#   python loss_scan.py --dfm 身份B.dfm --src <素材库>\SRC\身份B --out r.csv [--batch 8] [--cpu]
#   中断后重跑同一条命令会自动续跑（已写入 CSV 的图会跳过）。
import sys, os, csv, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np

# onnxruntime 的 CUDA provider 需要 cuDNN 9；深变环境里 torch 自带一份，挂进 DLL 搜索路径即可上 GPU
_DLL_HANDLES = []
for _lib in (Path(sys.prefix) / 'Lib' / 'site-packages' / 'torch' / 'lib',
             Path(sys.executable).parent / 'Lib' / 'site-packages' / 'torch' / 'lib'):
    if _lib.is_dir():
        try:
            _DLL_HANDLES.append(os.add_dll_directory(str(_lib)))
        except Exception:
            pass
        os.environ['PATH'] = str(_lib) + os.pathsep + os.environ.get('PATH', '')
        break

import onnxruntime as ort

IMG_EXT = {'.png', '.jpg', '.jpeg'}


def imread_u(path):
    import cv2
    try:
        buf = np.fromfile(str(path), dtype=np.uint8)
        return cv2.imdecode(buf, cv2.IMREAD_COLOR)
    except Exception:
        return None


def make_session(dfm, use_cpu):
    so = ort.SessionOptions()
    so.intra_op_num_threads = 2
    so.inter_op_num_threads = 1
    if use_cpu:
        return ort.InferenceSession(str(dfm), sess_options=so, providers=['CPUExecutionProvider'])
    provs = [('CUDAExecutionProvider', {'device_id': 0,
                                        'arena_extend_strategy': 'kSameAsRequested',
                                        'gpu_mem_limit': int(os.environ.get('LOSS_SCAN_GPU_MB', '8000')) * 1024 * 1024}),
             'CPUExecutionProvider']
    return ort.InferenceSession(str(dfm), sess_options=so, providers=provs)


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--dfm', required=True)
    ap.add_argument('--src', required=True)
    ap.add_argument('--out', default='loss_report.csv')
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--batch', type=int, default=8)
    ap.add_argument('--cpu', action='store_true')
    ap.add_argument('--fresh', action='store_true', help='忽略已有 CSV，从头跑')
    a = ap.parse_args()

    import cv2
    files = sorted(p for p in Path(a.src).iterdir() if p.is_file() and p.suffix.lower() in IMG_EXT)
    if a.limit:
        files = files[:a.limit]

    out = Path(a.out)
    done = {}
    if out.exists() and not a.fresh:
        with open(out, encoding='utf-8-sig') as fp:
            for r in csv.DictReader(fp):
                done[r['file']] = True
        if done:
            print(f'[resume] 已有 {len(done)} 张，跳过', flush=True)
    else:
        with open(out, 'w', newline='', encoding='utf-8-sig') as fp:
            csv.writer(fp).writerow(['file', 'loss_all', 'loss_mask', 'mask_ratio'])

    todo = [f for f in files if f.name not in done]
    print(f'[scan] 待扫 {len(todo)} / 总 {len(files)}   res=416 batch={a.batch}', flush=True)

    sess = make_session(a.dfm, a.cpu)
    inp = sess.get_inputs()[0]
    res = int(inp.shape[1])
    extra = [i.name for i in sess.get_inputs()[1:]]
    print(f'[dfm] provider={sess.get_providers()[0]}', flush=True)

    t0 = time.time()
    B = max(1, a.batch)
    n_done = 0
    with open(out, 'a', newline='', encoding='utf-8-sig') as fp:
        w = csv.writer(fp)
        for s in range(0, len(todo), B):
            chunk = todo[s:s + B]
            xs, names = [], []
            for f in chunk:
                img = imread_u(f)
                if img is None:
                    continue
                xs.append(cv2.resize(img, (res, res), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0)
                names.append(f.name)
            if not xs:
                continue
            x = np.stack(xs, 0)
            feed = {inp.name: x}
            for n in extra:
                if 'morph' in n:
                    feed[n] = np.array([1.0], dtype=np.float32)
            outs = sess.run(None, feed)
            face = np.clip(np.asarray(outs[1], dtype=np.float32), 0, 1)
            mask = np.clip(np.asarray(outs[2], dtype=np.float32), 0, 1)
            if mask.ndim == 4 and mask.shape[-1] == 1:
                mask = mask[..., 0]
            for i, nm in enumerate(names):
                diff = np.abs(face[i] - x[i]).mean(axis=2)
                m = mask[i] > 0.5
                if m.sum() < 100:
                    m = np.ones_like(m, dtype=bool)
                w.writerow([nm, f'{float(diff.mean()):.6f}', f'{float(diff[m].mean()):.6f}', f'{float(m.mean()):.4f}'])
            fp.flush()
            n_done += len(names)
            if n_done % (B * 20) < B:
                el = time.time() - t0
                print(f'  +{n_done}/{len(todo)}  {el:.0f}s  ({n_done/max(el,1e-6):.1f} 张/s)', flush=True)

    print(f'[done] 本次 {n_done} 张 -> {out}  用时 {time.time()-t0:.0f}s', flush=True)

    rows = []
    with open(out, encoding='utf-8-sig') as fp:
        for r in csv.DictReader(fp):
            rows.append((r['file'], float(r['loss_mask'])))
    rows.sort(key=lambda x: -x[1])
    print(f'[rank] 共 {len(rows)} 张；最差 10:')
    for f, v in rows[:10]:
        print(f'  {v:.4f}  {f}', flush=True)


if __name__ == '__main__':
    main()
