# -*- coding: utf-8 -*-
"""ref_screen —— 参考脸/质心 二次筛（只算分 + 可逆移动，绝不删除）

用途：对一批已切好的脸图（如 faceid_group_000）算「到本簇质心（或指定参考脸）的
ArcFace 余弦相似度」，把最低分的若干比例移到 review 目录供人工扫一眼捞回。

设计要点：
  * embedding 模型可指定（默认 r50，质量远好于 mbf 手机版）
  * embedding 缓存在 <dir>/.refscreen_<模型>.npz，二次运行秒级
  * 用 CPU 推理（小模型，不抢训练显存）
  * 质心用「迭代截尾均值」：先全量均值，再只取相似度前 85% 重算，避免离群脸拖偏
  * 只移动、不删除；--dry-run 只报告不动文件

用法：
  python tools/ref_screen.py --dir <脸图目录> --dry-run
  python tools/ref_screen.py --dir <脸图目录> --bottom 10 --review-dir <复查目录>
  python tools/ref_screen.py --dir <脸图目录> --ref <参考脸图或参考目录> --dry-run
"""
import argparse
import csv
import os
import shutil
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MODEL_DIR = ROOT / "modelhub" / "onnx" / "ArcFace"
EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def _session(model_name, threads):
    import onnxruntime as ort
    so = ort.SessionOptions()
    so.intra_op_num_threads = threads
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    ort.set_default_logger_severity(3)
    path = MODEL_DIR / (model_name if model_name.endswith(".onnx") else model_name + ".onnx")
    if not path.exists():
        sys.exit(f"[ref_screen] 模型不存在: {path}")
    return ort.InferenceSession(str(path), so, providers=["CPUExecutionProvider"]), path.name


def _prep(img):
    img = cv2.resize(img, (112, 112))
    rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    x = (rgb - 0.5) / 0.5
    return np.transpose(x, (2, 0, 1))


def embed_files(files, sess, input_name, batch=None, cache=None):
    if batch is None:
        # w600k_r50 等模型把 batch 维度固定成 1，必须逐张喂
        try:
            b0 = sess.get_inputs()[0].shape[0]
        except Exception:
            b0 = None
        batch = 1 if isinstance(b0, int) else 32
    todo = [f for f in files if cache is None or f.name not in cache]
    done = 0
    t0 = time.perf_counter()
    for i in range(0, len(todo), batch):
        chunk = todo[i:i + batch]
        arr, keep = [], []
        for f in chunk:
            img = cv2.imdecode(np.fromfile(str(f), dtype=np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                continue
            arr.append(_prep(img))
            keep.append(f)
        if not arr:
            continue
        out = sess.run(None, {input_name: np.stack(arr)})[0]
        out = out.reshape(len(arr), -1).astype(np.float32)
        out /= (np.linalg.norm(out, axis=1, keepdims=True) + 1e-9)
        for f, e in zip(keep, out):
            if cache is not None:
                cache[f.name] = e
            done += 1
        if done and done % 1024 < batch:
            rate = done / max(time.perf_counter() - t0, 1e-6)
            print(f"  已算 {done}/{len(todo)} ({rate:.0f} 张/s)", flush=True)
    return done


def centroid_of(M, trim=0.85, iters=3):
    c = M.mean(axis=0)
    c /= (np.linalg.norm(c) + 1e-9)
    for _ in range(iters):
        s = M @ c
        thr = np.percentile(s, (1.0 - trim) * 100)
        sel = s >= thr
        if sel.sum() < 8:
            break
        c = M[sel].mean(axis=0)
        c /= (np.linalg.norm(c) + 1e-9)
    return c


def main():
    ap = argparse.ArgumentParser(description="参考脸/质心二次筛（只算分，可逆移动，绝不删除）")
    ap.add_argument("--dir", required=True, help="脸图目录（扁平）")
    ap.add_argument("--ref", default=None, help="参考脸图片或参考目录；不给则用 --dir 自身质心")
    ap.add_argument("--model", default="w600k_r50", help="w600k_r50(默认) / w600k_mbf")
    ap.add_argument("--threads", type=int, default=10, help="CPU 线程数，默认 10")
    ap.add_argument("--bottom", type=float, default=0.0, help="移动最低分的百分比（如 10 = 最低 10%%）")
    ap.add_argument("--threshold", type=float, default=None, help="或按绝对阈值移动（低于此值移出）")
    ap.add_argument("--review-dir", default=None, help="被移出文件的去向（必须显式给出才会移动）")
    ap.add_argument("--csv", default=None, help="分数明细 CSV 路径")
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 张（调试用）")
    ap.add_argument("--dry-run", action="store_true", help="只报告，不移动")
    args = ap.parse_args()

    d = Path(args.dir)
    if not d.is_dir():
        sys.exit(f"[ref_screen] 目录不存在: {d}")
    files = sorted([f for f in d.iterdir() if f.is_file() and f.suffix.lower() in EXTS])
    if args.limit:
        files = files[:args.limit]
    if not files:
        sys.exit("[ref_screen] 目录里没有脸图")
    print(f"[ref_screen] 目录 {d} | 脸图 {len(files)} 张 | 模型 {args.model} | CPU {args.threads} 线程", flush=True)

    sess, mname = _session(args.model, args.threads)
    input_name = sess.get_inputs()[0].name
    cache_path = d / f".refscreen_{Path(mname).stem}.npz"
    cache = {}
    if cache_path.exists():
        with np.load(cache_path) as z:
            cache = {k: z[k] for k in z.files}
        print(f"  复用缓存 {cache_path.name}（{len(cache)} 条）", flush=True)

    t0 = time.perf_counter()
    embed_files(files, sess, input_name, cache=cache)
    if cache:
        np.savez_compressed(cache_path, **cache)
    names = [f.name for f in files if f.name in cache]
    M = np.stack([cache[n] for n in names])
    print(f"  本批 {len(names)} 张，用时 {time.perf_counter()-t0:.0f}s", flush=True)

    if args.ref:
        rp = Path(args.ref)
        rf = ([rp] if rp.is_file() else sorted([f for f in rp.iterdir()
              if f.is_file() and f.suffix.lower() in EXTS]))
        if not rf:
            sys.exit(f"[ref_screen] 参考图不存在或为空: {rp}")
        rc = {}
        embed_files(rf, sess, input_name, cache=rc)
        R = np.stack(list(rc.values()))
        cent = centroid_of(R, trim=1.0, iters=0)
        print(f"  参考图 {len(R)} 张 → 质心", flush=True)
    else:
        cent = centroid_of(M)

    sims = M @ cent
    order = np.argsort(sims)
    q = np.percentile(sims, [1, 5, 25, 50, 75, 95, 99])
    print(f"\n相似度分布: min {sims.min():.3f} | p1 {q[0]:.3f} p5 {q[1]:.3f} p25 {q[2]:.3f} "
          f"p50 {q[3]:.3f} p75 {q[4]:.3f} p95 {q[5]:.3f} | max {sims.max():.3f}", flush=True)

    csv_path = Path(args.csv) if args.csv else d / f"ref_screen_{Path(mname).stem}.csv"
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["filename", "similarity"])
        for i in order:
            w.writerow([names[i], f"{sims[i]:.4f}"])
    print(f"分数明细: {csv_path}", flush=True)

    move_n = 0
    if args.threshold is not None:
        move_n = int((sims < args.threshold).sum())
    elif args.bottom > 0:
        move_n = max(1, int(round(len(names) * args.bottom / 100.0)))

    if move_n:
        print(f"\n最低分 {move_n} 张（占 {move_n/len(names)*100:.1f}%）"
              f" 分数区间 {sims[order[0]]:.3f} ~ {sims[order[move_n-1]]:.3f}", flush=True)
        if args.dry_run or not args.review_dir:
            tag = "dry-run" if args.dry_run else "未给 --review-dir"
            print(f"  [{tag}] 不移动。给 --review-dir 并去掉 --dry-run 才会移到复查夹", flush=True)
        else:
            dst = Path(args.review_dir)
            dst.mkdir(parents=True, exist_ok=True)
            moved = 0
            for i in order[:move_n]:
                src = d / names[i]
                tgt = dst / names[i]
                if tgt.exists():
                    continue
                shutil.move(str(src), str(tgt))
                moved += 1
            print(f"  已移动 {moved} 张 → {dst}（只移动，未删除）", flush=True)
    print("\n[ref_screen] 完成", flush=True)


if __name__ == "__main__":
    main()