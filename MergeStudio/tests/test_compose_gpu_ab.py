# -*- coding: utf-8 -*-
"""GPU 合成 vs CPU 合成的整帧 A/B 对拍（MERGE_GPU 移植的验收件）。

同一份假素材（帧/预测图/遮罩图/landmark），分别跑 _phase_merge_worker（CPU）
与 _phase_merge_worker_gpu（GPU），输出的 PNG 逐字节比对。

覆盖：
  · overlay + none / mt（GPU 快路径）—— 应逐字节一致或 ≤ FMA 残余（<2% 像素，
    绝大多数 ≤1 LSB，见 compose_gpu.py 顶部注释的 cv2 FMA 舍入说明）
  · erode>0（遮罩形态学回退 CPU）/ blur>0（GPU blur）两条遮罩支路
  · seamless 模式 —— GPU worker 应整帧转调 CPU 版（输出必须逐字节一致）

跑法：
    python -m pytest MergeStudio/tests/test_compose_gpu_ab.py -v
    （或 python MergeStudio/tests/test_compose_gpu_ab.py）
"""
import json
import os
import sys
import unittest
import tempfile
import shutil
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

HAVE_TORCH_CUDA = False
try:
    import torch
    HAVE_TORCH_CUDA = torch.cuda.is_available()
except Exception:                                          # noqa: BLE001
    pass


def _make_landmarks(size, n=68):
    """手工构造 68 点源 landmark（(N,2) 点在行）。

    get_transform_mat(WHOLE_FACE) 取 [17:49]+[54:55] 共 33 点与 33 点目标模板
    做 umeyama —— 所以源必须是全 68 点布局（几何大致合理即可：两套对拍用的是
    同一个 lm，矩阵本身不必是"正确的脸"）。
    """
    t = np.linspace(0, 2 * np.pi, 17, endpoint=False)      # 0-16 下巴轮廓
    jaw = np.stack([size * .5 + size * .40 * np.sin(t),
                    size * .86 + size * .28 * np.cos(t)], axis=1)
    brow1 = np.stack([np.linspace(size * .30, size * .48, 5),
                      np.full(5, size * .38) + np.linspace(.02, -.01, 5) * size], axis=1)
    brow2 = np.stack([np.linspace(size * .52, size * .70, 5),
                      np.full(5, size * .38) + np.linspace(-.01, .02, 5) * size], axis=1)
    nose1 = np.stack([np.full(4, size * .50) + np.linspace(-.02, .02, 4) * size,
                      np.linspace(size * .42, size * .58, 4)], axis=1)
    nose2 = np.stack([np.linspace(size * .42, size * .58, 5),
                      np.full(5, size * .62)], axis=1)
    eye1 = np.stack([np.linspace(size * .32, size * .46, 6),
                     np.full(6, size * .46) + np.sin(np.linspace(0, np.pi, 6)) * size * .015], axis=1)
    eye2 = np.stack([np.linspace(size * .54, size * .68, 6),
                     np.full(6, size * .46) + np.sin(np.linspace(0, np.pi, 6)) * size * .015], axis=1)
    mouth = np.stack([np.linspace(size * .38, size * .62, 12),
                      np.full(12, size * .74) + np.sin(np.linspace(0, np.pi, 12)) * size * .02], axis=1)
    inner1 = np.stack([np.linspace(size * .34, size * .44, 8),
                       np.full(8, size * .49)], axis=1)     # 嘴内补位凑满 68（点位只用 [54:55]）
    pts = np.concatenate([jaw, brow1, brow2, nose1, nose2, eye1, eye2, mouth, inner1], axis=0)
    assert pts.shape == (68, 2), pts.shape
    return pts.astype(np.float32)


class ComposeGpuAB(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not HAVE_TORCH_CUDA:
            raise unittest.SkipTest("无 CUDA，GPU 合成对拍不适用")
        import cv2
        cls.cv2 = cv2
        cls.tmp = Path(tempfile.mkdtemp(prefix="merge_gpu_ab_"))
        cls.frames = cls.tmp / "frames"; cls.frames.mkdir()
        cls.swap = cls.tmp / "swap"; cls.swap.mkdir()
        cls.mask = cls.tmp / "masks"; cls.mask.mkdir()
        cls.out_cpu = cls.tmp / "out_cpu"; cls.out_cpu.mkdir()
        cls.out_gpu = cls.tmp / "out_gpu"; cls.out_gpu.mkdir()
        cls.W, cls.H, cls.S = 480, 360, 256

        rng = np.random.default_rng(11)
        cls.lm = _make_landmarks(cls.S)
        from facelib.LandmarksProcessor import get_transform_mat
        from facelib import FaceType
        cls.fmat = get_transform_mat(cls.lm, cls.S, FaceType.WHOLE_FACE, scale=1.0)

        for idx in (0, 1):
            # 帧：渐变 + 噪声（纹理丰富，对拍灵敏）
            gx = np.linspace(0.1, 0.9, cls.W, dtype=np.float32)
            gy = np.linspace(0.2, 0.8, cls.H, dtype=np.float32)
            frame = (gx[None, :, None] * 0.5 + gy[:, None, None] * 0.3
                     + rng.random((cls.H, cls.W, 3)) * 0.2)
            cv2.imwrite(str(cls.frames / f"{idx:08d}.jpg"),
                        np.clip(frame * 255, 0, 255).astype(np.uint8))
            # 预测图（jpg，同 worker 读法）与遮罩图（png 灰度）
            pred = rng.random((cls.S, cls.S, 3)).astype(np.float32) * 0.9 + 0.05
            cv2.imwrite(str(cls.swap / f"{idx:08d}_0.jpg"),
                        np.clip(pred * 255, 0, 255).astype(np.uint8))
            prdm = (np.ones((cls.S, cls.S)) * 255).astype(np.uint8)
            dstdm = (np.clip((np.hypot(*np.meshgrid(
                np.linspace(-1, 1, cls.S), np.linspace(-1, 1, cls.S))) < .8) * 255, 0, 255)).astype(np.uint8)
            xseg = (np.clip((np.hypot(*np.meshgrid(
                np.linspace(-1, 1, cls.S), np.linspace(-1, 1, cls.S))) < .75) * 255, 0, 255)).astype(np.uint8)
            cv2.imwrite(str(cls.swap / f"{idx:08d}_0_prdm.png"), prdm)
            cv2.imwrite(str(cls.swap / f"{idx:08d}_0_dstdm.png"), dstdm)
            cv2.imwrite(str(cls.mask / f"{idx:08d}_0_xseg_prd.png"), xseg)
            cv2.imwrite(str(cls.mask / f"{idx:08d}_0_xseg_dst.png"), xseg)

        cls.lmj = json.dumps(cls.lm.tolist())

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(str(cls.tmp), ignore_errors=True)

    def _run(self, worker_fn, out_dir, cfg):
        from MergeStudio.core import export_pipeline as ep
        ep._phase_merge_init(str(self.swap), str(self.mask), str(self.frames),
                             str(self.tmp / "db.sqlite"),
                             [(0, 0, self.lmj, 0), (1, 0, self.lmj, 0)],
                             cfg, str(out_dir), self.S)
        for idx in (0, 1):
            fp = self.frames / f"{idx:08d}.jpg"
            r = worker_fn(str(fp))
            self.assertEqual(r["done"], 1)
            self.assertEqual(r["face_failures"], {},
                             f"face_failures 非空: {r['face_failures']}")

    def _compare(self):
        import cv2
        diffs = []
        for idx in (0, 1):
            name = f"{idx:08d}.png"
            a = cv2.imread(str(self.out_cpu / name)).astype(np.int16)
            b = cv2.imread(str(self.out_gpu / name)).astype(np.int16)
            self.assertEqual(a.shape, b.shape)
            diffs.append(np.abs(a - b))
        return diffs

    def _assert_ab(self, label):
        diffs = self._compare()
        tot = sum(int((d > 0).sum()) for d in diffs)
        g1 = sum(int((d > 1).sum()) for d in diffs)
        mx = max(int(d.max()) for d in diffs)
        # FMA 残余口径：无差异最好；有差异时 >1 LSB 的像素须 <2%，无 >32 LSB（约 12% 幅度）
        self.assertLess(g1 / max(1, diffs[0].size * 2), 0.02,
                        f"{label}: >1LSB 像素占比过高 ({g1})")
        self.assertLess(mx, 33, f"{label}: 单像素最大差 {mx} LSB，超出量化边界效应")
        print(f"  [{label}] 差异像素 {tot}（{tot / (diffs[0].size * 2) * 100:.4f}%），"
              f">1LSB {g1}，max {mx} LSB")

    def test_01_overlay_none(self):
        cfg = {"mode": "overlay", "color_transfer_mode": "none",
               "mask_mode": 6, "erode": 0, "blur": 0}
        self._run(self._cpu_fn(), self.out_cpu, cfg)
        self._run(self._gpu_fn(), self.out_gpu, cfg)
        self._assert_ab("overlay+none")

    def test_02_overlay_mt(self):
        cfg = {"mode": "overlay", "color_transfer_mode": "mt",
               "mask_mode": 6, "erode": 0, "blur": 0}
        self._run(self._cpu_fn(), self.out_cpu, cfg)
        self._run(self._gpu_fn(), self.out_gpu, cfg)
        self._assert_ab("overlay+mt")

    def test_03_overlay_mt_blur(self):
        cfg = {"mode": "overlay", "color_transfer_mode": "mt",
               "mask_mode": 6, "erode": 0, "blur": 6}
        self._run(self._cpu_fn(), self.out_cpu, cfg)
        self._run(self._gpu_fn(), self.out_gpu, cfg)
        self._assert_ab("overlay+mt+blur6")

    def test_04_overlay_mt_erode(self):
        cfg = {"mode": "overlay", "color_transfer_mode": "mt",
               "mask_mode": 6, "erode": 3, "blur": 4}
        self._run(self._cpu_fn(), self.out_cpu, cfg)
        self._run(self._gpu_fn(), self.out_gpu, cfg)
        self._assert_ab("overlay+mt+erode3(遮罩回退CPU)")

    def test_05_seamless_bypasses_gpu(self):
        cfg = {"mode": "seamless", "color_transfer_mode": "mt",
               "mask_mode": 6, "erode": 0, "blur": 0}
        self._run(self._cpu_fn(), self.out_cpu, cfg)
        self._run(self._gpu_fn(), self.out_gpu, cfg)
        # seamless 整帧转调 CPU 版 → 输出必须逐字节一致
        for d in self._compare():
            self.assertEqual(int(d.sum()), 0, "seamless 模式 GPU 未转调 CPU 版")

    def _cpu_fn(self):
        from MergeStudio.core.export_pipeline import _phase_merge_worker
        return _phase_merge_worker

    def _gpu_fn(self):
        from MergeStudio.core.export_pipeline import _phase_merge_worker_gpu
        return _phase_merge_worker_gpu


if __name__ == "__main__":
    unittest.main(verbosity=2)
