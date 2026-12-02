# -*- coding: utf-8 -*-
# merge_cli.py — 深变命令行批量合成（headless，无需浏览器）
"""
用途：把「帧目录 + aligned 地标 + 已训练模型 或 DFM」批量合成成新帧。

为什么有它：`main.py merge` 是半移植遗留代码（`mainscripts/Merger.py` 顶部 import 的
`merger` 包在本仓库不存在，一加载就 ModuleNotFoundError）。本工具绕开那层壳，
直接调 `MergeStudio.core.merger.MergeMaskedFace`——与变脸（8002）同一条引擎。

示例：
  python tools\\merge_cli.py --frames workspace\\proj\\frames --aligned workspace\\proj\\data_dst\\aligned ^
      --out workspace\\proj\\merged --model-dir workspace\\model --model SAEHD ^
      --mask-mode 8 --color-transfer rct --erode 20 --blur 80 --skip-existing

  # 只数帧、不写盘
  python tools\\merge_cli.py ... --dry-run

  # 用 DFM(ONNX) 而不是 pytorch 模型
  python tools\\merge_cli.py ... --dfm "D:\\...\\身份B.dfm"
"""
import argparse
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import cv2
import numpy as np

from MergeStudio.core.merger import MergeMaskedFace
import MergeStudio.core.merger as merger_mod
from MergeStudio.core.config import MergerConfigMasked, ctm_str_dict, mode_str_dict
from facelib import FaceType
from DFLIMG import DFLIMG

IMG_EXT = {'.png', '.jpg', '.jpeg', '.webp'}
FACE_TYPE_MAP = {
    'half_face': FaceType.HALF, 'midfull_face': FaceType.MID_FULL,
    'full_face': FaceType.FULL, 'whole_face': FaceType.WHOLE_FACE, 'head': FaceType.HEAD,
}

_log_lock = threading.Lock()


def log(msg, quiet=False):
    if quiet:
        return
    with _log_lock:
        print(msg, flush=True)


def _setup_dll():
    try:
        from MergeStudio.core.export_pipeline import _setup_dll_paths
        _setup_dll_paths()
    except Exception:
        pass


# ---------------------------------------------------------------- 地标
def _lmk_candidates(stem):
    """帧名与 aligned 名的编号宽度可能不同（%08d vs %05d）。"""
    out = [stem]
    if stem.isdigit():
        for w in (5, 6, 7, 8):
            alt = f'{int(stem):0{w}d}'
            if alt != stem:
                out.append(alt)
    return out


def resolve_landmarks(frame_path, aligned_dir, lmks_dir):
    for stem in _lmk_candidates(frame_path.stem):
        if lmks_dir is not None:
            f = lmks_dir / f'{stem}_0.npy'
            if f.exists():
                try:
                    return np.load(f)
                except Exception:
                    pass
        if aligned_dir is not None:
            for ext in ('.png', '.jpg', '.jpeg', '.webp'):
                cand = aligned_dir / f'{stem}_0{ext}'
                if not cand.exists():
                    continue
                d = DFLIMG.load(str(cand))
                if d is None or not d.has_data():
                    continue
                try:
                    lmk = d.get_source_landmarks()
                except Exception:
                    lmk = d.get_landmarks()
                if lmk is not None and len(lmk):
                    return lmk
    return None


# ---------------------------------------------------------------- 预测器
def build_predictor(args):
    """返回 (predictor, res, close_fn)。pytorch 优先，--dfm 时走 ONNX。"""
    _setup_dll()
    if args.dfm:
        import onnxruntime as ort
        sess = ort.InferenceSession(str(args.dfm),
                                    providers=['CPUExecutionProvider'] if args.cpu_only
                                    else ['CUDAExecutionProvider', 'CPUExecutionProvider'])
        inp = sess.get_inputs()[0]
        shp = inp.shape
        res = int(shp[1]) if (len(shp) == 4 and shp[1] == shp[2]) else int(shp[2])
        extra = [i.name for i in sess.get_inputs()[1:]]
        log(f'[dfm] {Path(args.dfm).name} res={res} provider={sess.get_providers()[0]}'
            + (f'  extra={extra}' if extra else ''))

        def predictor(face):
            x = np.ascontiguousarray(face[None, ...].astype(np.float32))
            feed = {inp.name: x}
            for n in extra:                      # AMP 的 morph 通道
                feed[n] = np.array([1.0], dtype=np.float32)
            outs = sess.run(None, feed)
            face_out = np.clip(np.asarray(outs[1][0], dtype=np.float32), 0, 1)
            m_prd = np.asarray(outs[0][0], dtype=np.float32)
            m_dst = np.asarray(outs[2][0], dtype=np.float32)
            return face_out, m_prd, m_dst

        return predictor, res, None

    # ---- pytorch 模型
    from core.leras import nn
    nn.initialize_main_env()                    # 设备枚举的前提（main.py 启动时也调这个）
    if not args.cpu_only and not args.force_gpu_idxs:
        try:                                    # 未指定就挑最优单卡，避免交互式选择把 CLI 卡住
            idxs = [d.index for d in nn.DeviceConfig.BestGPU().devices]
            if idxs:
                args.force_gpu_idxs = str(idxs[0])
        except Exception:
            pass
    import models
    md = Path(args.model_dir)
    if not md.exists():
        raise SystemExit(f'模型目录不存在: {md}')
    # 注意：模型构造函数要的是 int 列表，不是逗号字符串（main.py 里也是先 split 再转 int）
    fg = [int(x) for x in str(args.force_gpu_idxs).split(',')] if args.force_gpu_idxs else None
    model = models.import_model(args.model)(
        is_training=False, saved_models_path=md,
        force_gpu_idxs=fg, force_model_name=args.force_model_name,
        cpu_only=args.cpu_only)
    res = int(model.options.get('resolution', getattr(model, 'resolution', None) or 0))
    if not res:
        raise SystemExit('无法从模型读取 resolution')
    log(f'[model] {args.model} res={res} dir={md}')

    lock = threading.Lock()

    def predictor(face):
        with lock:                                # torch 前向不保证线程安全
            return model.predictor_func(face)

    def close():
        try:
            model.finalize()
        except Exception:
            pass

    return predictor, res, close


def _model_store_xseg():
    """统一库里的 XSeg 权重（2026-10-22：只存一处，不再依赖身份夹副本）。"""
    try:
        from core import model_store
        p = model_store.resolve('XSeg')
        return str(p) if p else None
    except Exception:
        return None


def build_xseg(args, res):
    if args.mask_mode < 6:
        return None
    cand = [args.xseg] if args.xseg else []
    cand += [
        str(Path(args.model_dir) / 'XSeg' / 'XSeg.onnx') if args.model_dir else None,
        str(ROOT / 'workspace' / 'model' / 'XSeg' / 'XSeg.onnx'),
        _model_store_xseg(),
    ]
    xp = next((c for c in cand if c and Path(c).exists()), None)
    if xp is None:
        log(f'[warn] 找不到 XSeg onnx（mask-mode={args.mask_mode}），本次回退 mask-mode=4（learned）')
        args.mask_mode = 4
        return None
    import onnxruntime as ort
    sess = ort.InferenceSession(str(xp), providers=['CPUExecutionProvider'] if args.cpu_only
                                else ['CUDAExecutionProvider', 'CPUExecutionProvider'])
    xin = sess.get_inputs()[0].name
    log(f'[xseg] {Path(xp).name} provider={sess.get_providers()[0]}')

    def xseg_fn(face_img):
        a = cv2.resize(face_img, (256, 256)).astype(np.float32)
        if a.max() > 1.5:                          # merger 传 0-1；只有 0-255 输入才归一
            a /= 255.0
        x = np.ascontiguousarray(np.transpose(a, (2, 0, 1))[None])
        m = np.asarray(sess.run(None, {xin: x})[0][0], dtype=np.float32)
        if m.ndim == 3:
            m = m[0] if m.shape[0] == 1 else m[..., 0]
        return np.clip(m, 0, 1)                    # 必须 0-1：0-255 会让 X_prd*X_dst 溢出塌成 0

    return xseg_fn


# ---------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser(
        description='深变命令行批量合成（headless，引擎与变脸 8002 相同）',
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    ap.add_argument('--frames', required=True, help='源帧目录（合成底图）')
    ap.add_argument('--aligned', default=None, help='aligned 目录（含 DFLIMG 地标）')
    ap.add_argument('--lmks', default=None, help='npy 地标目录（<stem>_0.npy，可替代 --aligned）')
    ap.add_argument('--out', required=True, help='输出目录')
    ap.add_argument('--mask-out', default=None, help='可选：输出遮罩目录（png）')

    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument('--model-dir', help='pytorch 模型目录（如 workspace\\model）')
    src.add_argument('--dfm', help='DFM(ONNX) 模型文件')

    ap.add_argument('--model', default='SAEHD', help='模型类型（--model-dir 时用）')
    ap.add_argument('--force-model-name', default=None, help='强制模型实例名')
    ap.add_argument('--force-gpu-idxs', default=None, help='强制 GPU（逗号分隔）')
    ap.add_argument('--cpu-only', action='store_true')

    ap.add_argument('--mask-mode', type=int, default=8,
                    help='遮罩模式 0-9（8=XSeg-prd*XSeg-dst，正式合成标准）')
    ap.add_argument('--mode', default='overlay',
                    help='合成模式 ' + '/'.join(mode_str_dict.keys()))
    ap.add_argument('--color-transfer', default='rct',
                    help='调色 ' + '/'.join(ctm_str_dict.keys()))
    ap.add_argument('--erode', type=int, default=20, help='遮罩侵蚀')
    ap.add_argument('--blur', type=int, default=80, help='遮罩模糊')
    ap.add_argument('--motion-blur', type=int, default=0)
    ap.add_argument('--face-scale', type=int, default=0)
    ap.add_argument('--super-res', type=int, default=0)
    ap.add_argument('--denoise', type=int, default=0)
    ap.add_argument('--sharpen-mode', type=int, default=0)
    ap.add_argument('--sharpen-amount', type=int, default=0)
    ap.add_argument('--face-type', default='whole_face', choices=list(FACE_TYPE_MAP))
    ap.add_argument('--xseg', default=None, help='XSeg onnx 路径（默认自动找 workspace\\model\\XSeg\\XSeg.onnx）')

    ap.add_argument('--limit', type=int, default=0, help='只处理前 N 帧（0=全部）')
    ap.add_argument('--skip-existing', action='store_true', help='输出已存在则跳过（断点续跑）')
    ap.add_argument('--dry-run', action='store_true', help='只统计与校验，不写盘')
    ap.add_argument('--workers', type=int, default=1, help='并行线程数（网络前向仍串行）')
    ap.add_argument('--quiet', action='store_true')
    args = ap.parse_args()

    frames_dir = Path(args.frames)
    out_dir = Path(args.out)
    aligned_dir = Path(args.aligned) if args.aligned else None
    lmks_dir = Path(args.lmks) if args.lmks else None
    mask_dir = Path(args.mask_out) if args.mask_out else None

    if not frames_dir.is_dir():
        raise SystemExit(f'帧目录不存在: {frames_dir}')
    if aligned_dir is None and lmks_dir is None:
        raise SystemExit('必须给 --aligned 或 --lmks 之一（否则没有地标）')

    frames = sorted(p for p in frames_dir.iterdir()
                    if p.is_file() and p.suffix.lower() in IMG_EXT)
    if args.limit > 0:
        frames = frames[:args.limit]
    log(f'[frames] {len(frames)} 张  源={frames_dir}')
    if not frames:
        raise SystemExit('帧目录里没有图片')

    # 地标可用性预检（先报数，免得跑一半才发现全 skip）
    probe = {}
    for f in frames:
        probe[f.name] = resolve_landmarks(f, aligned_dir, lmks_dir) is not None
    have = sum(probe.values())
    log(f'[lmks ] {have}/{len(frames)} 帧匹配到地标'
        + ('' if have == len(frames) else f'  （{len(frames) - have} 帧会被 skip）'))
    if have == 0:
        raise SystemExit('没有一帧匹配到地标：检查 --aligned/--lmks 命名约定（<帧名>_0.*）')

    if args.dry_run:
        log('[dry-run] 不写盘，退出。')
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    if mask_dir:
        mask_dir.mkdir(parents=True, exist_ok=True)

    predictor, res, close = build_predictor(args)
    merger_mod._model_input_size = res          # 关键：合成器按这个尺寸做仿射/贴回
    xseg_fn = build_xseg(args, res)

    cm = args.color_transfer
    ctm = ctm_str_dict.get(cm, 1) if isinstance(cm, str) else int(cm)
    base_cfg = MergerConfigMasked(
        face_type=FACE_TYPE_MAP[args.face_type], mode=args.mode, mask_mode=args.mask_mode,
        seg_mode='xseg' if args.mask_mode >= 6 else 'model',
        erode_mask_modifier=args.erode, blur_mask_modifier=args.blur,
        motion_blur_power=args.motion_blur, output_face_scale=args.face_scale,
        super_resolution_power=args.super_res, color_transfer_mode=ctm,
        image_denoise_power=args.denoise, sharpen_mode=args.sharpen_mode,
        blursharpen_amount=args.sharpen_amount)
    log(f'[cfg  ] mode={base_cfg.mode} mask={base_cfg.mask_mode}({base_cfg.seg_mode}) '
        f'ct={cm} erode={args.erode} blur={args.blur}')

    stats = {'ok': 0, 'skip': 0, 'fail': 0, 'same': 0}
    same_list = []
    done_lock = threading.Lock()

    def one(f):
        dst = out_dir / f.name
        if dst.suffix.lower() == '.webp':
            dst = out_dir / f'{f.stem}.png'
        if args.skip_existing and dst.exists():
            with done_lock:
                stats['skip'] += 1
            return
        lmk = resolve_landmarks(f, aligned_dir, lmks_dir)
        if lmk is None or len(lmk) == 0:
            with done_lock:
                stats['skip'] += 1
            return
        img = cv2.imdecode(np.fromfile(str(f), dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            with done_lock:
                stats['fail'] += 1
            return
        try:
            out, mask_out = MergeMaskedFace(img, lmk, base_cfg.copy(),
                                            predictor_func=predictor,
                                            xseg_256_extract_func=xseg_fn)
        except Exception as ex:
            with done_lock:
                stats['fail'] += 1
            log(f'[fail] {f.name}: {type(ex).__name__}: {ex}')
            return
        ok, buf = cv2.imencode(dst.suffix.lower(), out)
        if not ok:
            with done_lock:
                stats['fail'] += 1
            return
        buf.tofile(str(dst))
        if mask_dir:
            m = np.clip(mask_out, 0, 1)
            if m.ndim == 3:
                m = m[..., 0]
            cv2.imencode('.png', (m * 255).astype(np.uint8))[1].tofile(
                str(mask_dir / f'{dst.stem}.png'))
        try:
            if float(np.abs(out.astype(np.int16) - img.astype(np.int16)).max()) <= 1.0:
                with done_lock:
                    stats['same'] += 1
                    if len(same_list) < 5:
                        same_list.append(f.name)
        except Exception:
            pass
        with done_lock:
            stats['ok'] += 1
            n = stats['ok']
        if n % 20 == 0:
            log(f'[progress] ok={n} skip={stats["skip"]} fail={stats["fail"]}')

    try:
        if args.workers > 1:
            with ThreadPoolExecutor(max_workers=args.workers) as ex:
                list(ex.map(one, frames))
        else:
            for f in frames:
                one(f)
    finally:
        if close:
            close()

    log(f'[done] ok={stats["ok"]} skip={stats["skip"]} fail={stats["fail"]} -> {out_dir}')
    if stats['same']:
        log(f'[警告] {stats["same"]}/{stats["ok"]} 帧输出与源帧像素级相同（等于没换脸）：{same_list}')
        log('        定位哪一环：python tools\\merge_selftrace.py --frames <帧> --lmks <lmks> '
            '--model-dir <模型> --limit 3')
    return 0 if stats['fail'] == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
