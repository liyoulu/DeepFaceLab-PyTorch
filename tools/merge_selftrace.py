# -*- coding: utf-8 -*-
r"""merge_selftrace.py — MergeStudio 合成调用链自检

用途：合成出来「没换脸」时跑这个，一次定位死在哪一环，不用逐层试错。

分层判据（短路，第一条不满足即报告并停）：
  1 landmark     点数 >= 68，且 >= 90% 落在画面内
  2 DFM 推理     prd_face vs dst_face maxdiff >= 0.01（模型真的动了图）
  3 XSeg 掩膜    入图亮度正常（max>=0.05）、返回 float 0-1、X_prd/X_dst 均值 >= 0.005
  4 掩膜合成     wrk_mask(erode前).mean >= 0.005
  5 warp 到帧    mask_full.mean >= 0.0005
  6 像素合成     out vs src maxdiff >= 0.01 且 composite_applied

用法：
  python tools\merge_selftrace.py --dfm <model.dfm> --frames <帧目录> --lmks <npy或aligned目录>
                                  [--mask-mode 8] [--erode 20] [--blur 80] [--limit 5] [--json]

自测工具本身（注入已知故障，验证判定指到正确环）：
  --simulate-bug norm|contig|batch|uint8|none
"""
import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
import cv2

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

os.environ.setdefault("APPDATA", os.path.expanduser(r"~\AppData\Roaming"))
os.environ.setdefault("LOCALAPPDATA", os.path.expanduser(r"~\AppData\Local"))

from MergeStudio.core.merger import MergeMaskedFace           # noqa: E402
from MergeStudio.core.config import MergerConfigMasked       # noqa: E402
from MergeStudio.core.export_pipeline import _setup_dll_paths  # noqa: E402
from facelib import FaceType                                 # noqa: E402
from dfm_test_merge import make_predictor                    # noqa: E402

IMG_EXT = (".jpg", ".jpeg", ".png", ".webp")


def norm(v, default=0.0):
    if v is None:
        return default
    try:
        return float(v)
    except Exception:
        return default


def make_xseg_fn(path, bug=None, rec=None):
    """构造 XSeg 推理函数。bug 参数用于自测（故意注入已知故障）。"""
    import onnxruntime as ort
    _setup_dll_paths()
    sess = ort.InferenceSession(str(path), providers=["CUDAExecutionProvider", "CPUExecutionProvider"])
    name = sess.get_inputs()[0].name

    def fn(face_img):
        a = cv2.resize(face_img, (256, 256)).astype(np.float32)
        raw_max = float(a.max())
        if raw_max > 1.5:
            a = a / 255.0                      # 正常：0-255 输入才归一化
        elif bug == "norm":
            a = a / 255.0                      # 故障：0-1 输入又除 255
        fed_max = float(a.max())
        x = np.transpose(a, (2, 0, 1))[None]
        if bug != "contig":
            x = np.ascontiguousarray(x)        # --simulate-bug contig 会跳过这行（历史假设，当前 ORT 版本未复现）
        m = np.asarray(sess.run(None, {name: x})[0][0], dtype=np.float32)
        raw_shape, raw_mean = list(m.shape), float(m.mean())
        if m.ndim == 3:
            m = m[..., 0] if bug == "batch" else (m[0] if m.shape[0] == 1 else m[..., 0])
        m = np.clip(m, 0, 1)
        if bug == "uint8":
            m = (m * 255).astype(np.uint8)     # 故障：返回 0-255，merger 乘积溢出
        if rec is not None:
            rec["xseg_in_raw_max"] = raw_max
            rec["xseg_in_fed_max"] = fed_max
            rec["xseg_out_raw_shape"] = raw_shape
            rec["xseg_out_raw_mean"] = raw_mean
            rec["xseg_ret_dtype"] = str(np.asarray(m).dtype)
            rec["xseg_ret_shape"] = list(np.asarray(m).shape)
            rec["xseg_ret_mean"] = float(np.asarray(m, np.float32).mean())
        return m

    return fn


def load_lmk(lmk_dir: Path, stem: str):
    p = lmk_dir / f"{stem}_0.npy"
    if p.exists():
        return np.load(p), "npy"
    for ext in (".png", ".jpg", ".jpeg", ".webp"):
        q = lmk_dir / f"{stem}_0{ext}"
        if q.exists():
            from DFLIMG import DFLIMG
            d = DFLIMG.load(str(q))
            if d is not None and d.has_data():
                try:
                    return d.get_source_landmarks(), "aligned"
                except Exception:
                    return d.get_landmarks(), "aligned"
    return None, None


def judge(t):
    rows = []

    def add(i, name, ok, ev, hint=""):
        rows.append((i, name, ok, ev, hint))

    lmk_n = t.get("lmk_count")
    if lmk_n is None:
        _shp = (t.get("lmk") or {}).get("shape") or []
        lmk_n = _shp[0] if _shp else 0
    lmk_n = int(norm(lmk_n, 0))
    ratio = norm(t.get("lmk_in_frame_ratio"), -1)
    add(1, "landmark", lmk_n >= 68 and ratio >= 0.9,
        f"{lmk_n} 点, 画面内 {ratio:.2f}",
        "landmark 缺失或坐标系不对：npy 必须是原帧坐标、68 点")
    if not rows[-1][2]:
        return rows

    pvd = norm(t.get("prd_vs_dst_maxdiff"), -1)
    add(2, "DFM 推理", pvd >= 0.01, f"prd vs dst maxdiff={pvd:.3f}",
        "模型没动图：查 dfm 输入名 / morph 值 / 输入是否 0-1 float / 权重是否真加载")
    if not rows[-1][2]:
        return rows

    fed = norm(t.get("xseg_in_fed_max"), -1)
    ret_dtype = str(t.get("xseg_ret_dtype", "?"))
    ret_mean = norm(t.get("xseg_ret_mean"), -1)
    xp = norm((t.get("X_prd") or {}).get("mean"))
    xd = norm((t.get("X_dst") or {}).get("mean"))
    ok3 = (0.05 <= fed <= 1.5) and ret_dtype.startswith("float") and xp >= 0.005 and xd >= 0.005
    hint3 = ""
    if fed < 0.05:
        hint3 = "入图 max<0.05：0-1 的图被又除了一次 255（喂给 XSeg 的近乎全黑）"
    elif not ret_dtype.startswith("float"):
        hint3 = f"xseg 返回 {ret_dtype}：merger 按 0-1 float 用，0-255 会在乘积处溢出把掩膜压成 0"
    elif len(t.get("xseg_ret_shape") or []) == 2 and (t.get("xseg_ret_shape") or [0])[0] == 1:
        hint3 = f"xseg 返回形状 {t.get('xseg_ret_shape')}：把 batch 维当通道切了（应取 m[0]，不是 m[...,0]）"
    elif ret_mean > 0.05 and xp < 0.005:
        hint3 = "xseg 输出正常但 X_prd 为 0：查 batch 维切片（应为 m[0]，不是 m[...,0]）与 transpose 是否 contiguous"
    elif ret_mean < 0.005:
        hint3 = "XSeg 自身输出全 0：查模型文件 / 输入通道顺序 / 归一化"
    elif t.get("X_prd") is None:
        hint3 = "X_prd 未生成：mask_mode 未走 XSeg 分支（seg_mode / mask_mode 不匹配）"
    add(3, "XSeg 掩膜", ok3,
        f"入图(原始/喂入) {norm(t.get('xseg_in_raw_max')):.2f}/{fed:.2f}, 返回={ret_dtype} mean={ret_mean:.3f}, "
        f"X_prd={xp:.3f}, X_dst={xd:.3f}", hint3 or "掩膜为空：确认 mask_mode 与 XSeg 阈值")
    if not rows[-1][2]:
        return rows

    wrk = norm((t.get("wrk_mask_pre_erode") or {}).get("mean"))
    ok4 = wrk >= 0.005
    hint4 = "" if ok4 else "掩膜乘积为空：X_prd*X_dst 或 learned mask 有一条为 0"
    add(4, "掩膜合成", ok4, f"wrk(erode前) mean={wrk:.4f}", hint4)
    if not ok4:
        return rows

    mf = norm((t.get("mask_full") or {}).get("mean"))
    ok5 = mf >= 0.0005
    add(5, "warp 到帧", ok5, f"mask_full mean={mf:.5f}",
        "" if ok5 else "掩膜 warp 后为空：face_type / face_mat 与 landmark 不匹配（wf 脸用 FULL 变换会跑偏）")
    if not ok5:
        return rows

    ovd = norm(t.get("out_vs_src_maxdiff"), -1)
    comp = t.get("composite_applied")
    ok6 = ovd >= 0.01 and comp is True
    add(6, "像素合成", ok6, f"out vs src maxdiff={ovd:.3f}, composite={comp}",
        "" if ok6 else "合成没执行：检查掩膜区域是否 <4px 导致整段跳过")
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dfm", required=True)
    ap.add_argument("--frames", required=True)
    ap.add_argument("--lmks", required=True)
    ap.add_argument("--mask-mode", type=int, default=8)
    ap.add_argument("--erode", type=int, default=20)
    ap.add_argument("--blur", type=int, default=80)
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--face-type", default="full", choices=["full", "whole_face", "half_face", "head"])
    ap.add_argument("--simulate-bug", default="none", choices=["none", "norm", "contig", "batch", "uint8"])
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    ft = {"full": FaceType.FULL, "whole_face": FaceType.WHOLE_FACE,
          "half_face": FaceType.HALF, "head": FaceType.HEAD}[a.face_type]

    dfm, frames_dir, lmk_dir = Path(a.dfm), Path(a.frames), Path(a.lmks)
    predictor, res, self_check = make_predictor(dfm, 1.0)
    if not self_check():
        print("模型自检失败：predictor 输出与输入完全相同，无需继续")
        sys.exit(2)

    xseg_path = dfm.parent / "XSeg" / "XSeg.onnx"
    if not xseg_path.exists():
        xseg_path = ROOT / "workspace" / "model" / "XSeg" / "XSeg.onnx"
    if not xseg_path.exists():  # 2026-10-22：统一库兜底（权重只存一处）
        try:
            from core import model_store
            xseg_path = model_store.resolve("XSeg") or xseg_path
        except Exception:
            pass
    rec = {}
    xseg_fn = make_xseg_fn(xseg_path, a.simulate_bug, rec) if a.mask_mode >= 6 else None
    print(f"[cfg] {dfm.name} res={res} mask_mode={a.mask_mode} erode={a.erode} blur={a.blur} "
          f"face_type={a.face_type} xseg={xseg_path.name} bug={a.simulate_bug}")

    frames = sorted(p for p in frames_dir.iterdir() if p.is_file() and p.suffix.lower() in IMG_EXT)[:a.limit]
    all_rows, n_ok = [], 0
    for f in frames:
        lmk, src = load_lmk(lmk_dir, f.stem)
        if lmk is None:
            print(f"[跳过] {f.name}: 无 landmark")
            continue
        img = cv2.imdecode(np.fromfile(str(f), dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            print(f"[跳过] {f.name}: 读不了")
            continue
        rec.clear()
        cfg = MergerConfigMasked(face_type=ft, mode="overlay", mask_mode=a.mask_mode,
                                 seg_mode="xseg" if a.mask_mode >= 6 else "model",
                                 erode_mask_modifier=a.erode, blur_mask_modifier=a.blur,
                                 color_transfer_mode=1)
        try:
            MergeMaskedFace(img, lmk, cfg, predictor_func=predictor,
                            xseg_256_extract_func=xseg_fn, trace=rec)
        except Exception as e:
            print(f"[异常] {f.name}: {type(e).__name__}: {e}")
            continue
        rows = judge(rec)
        dead = [r for r in rows if not r[2]]
        status = "全链通过" if not dead else f"{dead[0][1]} 故障"
        print(f"\n=== {f.name}（lmk:{src}）→ {status}")
        for i, name, ok, ev, hint in rows:
            print(f"  [{'OK  ' if ok else 'FAIL'}] {i}. {name:<9} {ev}")
            if not ok and hint:
                print(f"           ↳ {hint}")
        all_rows.append((f.name, rows))
        if not dead:
            n_ok += 1

    print(f"\n汇总：{n_ok}/{len(all_rows)} 帧全链通过")
    fails = {}
    for name, rows in all_rows:
        dead = [r for r in rows if not r[2]]
        if dead:
            fails.setdefault(dead[0][1], []).append(name)
    if fails:
        print("按环统计失败：")
        for stage, files in fails.items():
            print(f"  {stage}: {len(files)} 帧（{files[0]} 等）")
    elif all_rows:
        print("所有环通过 —— 若肉眼仍不像目标人，瓶颈在模型训练程度/身份注入，不在合成链")
    if a.json:
        print(json.dumps({n: [{"stage": s, "ok": ok, "evidence": ev} for _, s, ok, ev, _ in rows]
                          for n, rows in all_rows}, ensure_ascii=False, indent=1))
    sys.exit(0 if all_rows and n_ok == len(all_rows) else 1)


if __name__ == "__main__":
    main()
