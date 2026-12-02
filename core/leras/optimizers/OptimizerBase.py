import io
import json
import os
import pickle
import zipfile
from pathlib import Path

import numpy as np
import torch

from core.leras import nn
from core.leras import load_events
from core.leras.layers.Saveable import Saveable

class OptimizerBase(Saveable):
    def __init__(self, name=None):
        super().__init__(name=name)
        self.optimizer = None

    def torch_clip_norm(self, g, c, n):
        """Clip the gradient `g` if the L2 norm `n` exceeds `c`."""
        if c <= 0:
            return g

        if n >= c:
            return g * (c / n)
        return g

    # ------------------------------------------------------------------
    # 存档布局标记（移植自上游 4.1）。优化器状态是按**位置**存的，一旦训练时
    # 的参数列表变了（LIAE 的 random_warp 开关决定 inter_AB 在不在列表里），
    # 位置就会整体错位；inter_AB / inter_B 形状完全相同，形状校验根本发现
    # 不了，于是动量被写进另一条支路 —— 表现就是「开关几次 warp 之后模型
    # 越来越糊」。这里把构造时的布局名字写进旁挂 json，加载时对不上就整份
    # 作废（不会串味）。
    # ------------------------------------------------------------------
    layout_tag = None

    def _layout_path(self, filename):
        return Path(str(filename) + '.layout.json')

    def _names_path(self, filename):
        return Path(str(filename) + '.names.json')

    def _weight_keys(self):
        """优化器自己的名字表：iterations / lr_cur / m#i / v#i / sched#i。

        位置索引对优化器最危险：参数表顺序一变，动量就会读进别的张量，
        而且形状相同，校验发现不了。名字对齐可以彻底避免。
        """
        w = self.get_weights()
        keys = []
        i_m = i_v = i_s = 0
        ms = list(getattr(self, 'ms', []) or [])
        vs = list(getattr(self, 'vs', []) or getattr(self, 'accus', []) or [])
        for x in w:
            if x is getattr(self, 'iterations', None):
                keys.append('iterations')
            elif x is getattr(self, 'lr_cur', None):
                keys.append('lr_cur')
            elif i_m < len(ms) and x is ms[i_m]:
                keys.append('m#%d' % i_m)
                i_m += 1
            elif i_v < len(vs) and x is vs[i_v]:
                keys.append('v#%d' % i_v)
                i_v += 1
            else:
                # best_loss / loss_hist 等调度器状态：顺序在 get_weights 里固定
                keys.append('sched#%d' % i_s)
                i_s += 1
        return keys

    def save_weights(self, filename, force_dtype=None):
        # 名字旁挂 + 布局指纹：加载时优先按名字对齐、布局不一致整份作废。
        # 没有旁挂的老存档仍走原来的位置索引，行为不变。旁挂写失败不影响权重本体。
        # ★ 旁挂必须在权重替换**之前**写好，且各自走 tmp + os.replace 原子落盘：
        #   裸 write_text 截断后名字解析失败会静默退回位置索引（ok=True）——
        #   正是这个机制当初要消灭的「动量串到另一条支路」。
        try:
            keys = self._weight_keys()
            shapes = [list(int(x) for x in w.shape) for w in self.get_weights()]
            _np = self._names_path(filename)
            _ntmp = _np.parent / (_np.name + '.tmp')
            _ntmp.write_text(
                json.dumps({'ver': 1, 'name': self.name, 'keys': keys, 'shapes': shapes},
                           ensure_ascii=False),
                encoding='utf-8')
            os.replace(str(_ntmp), str(_np))
        except Exception:
            pass
        try:
            _lp = self._layout_path(filename)
            _ltmp = _lp.parent / (_lp.name + '.tmp')
            _ltmp.write_text(
                json.dumps({'tag': self.layout_tag, 'n': len(self.get_weights())},
                           ensure_ascii=False),
                encoding='utf-8')
            os.replace(str(_ltmp), str(_lp))
        except Exception:
            pass
        super().save_weights(filename, force_dtype=force_dtype)

    def layout_matches(self, filename):
        """旁挂缺失 -> True（老存档，没得比）；存在则必须一致。"""
        try:
            p = self._layout_path(filename)
            if not p.is_file():
                return True
            d = json.loads(p.read_text(encoding='utf-8'))
        except Exception:
            return True
        if d.get('tag') is None or self.layout_tag is None:
            return True
        return str(d.get('tag')) == str(self.layout_tag)

    def load_weights(self, filename):
        """优化器状态加载。

        1) 布局指纹不一致 -> 整份作废（位置索引不可信，宁可清空也不串味）；
        2) 有 names.json -> 按名字对齐；
        3) 形状对不上的张量跳过、保持初始化值 —— 换分辨率只丢对不上的那几个
           张量，其余动量保留（曲线不再出现整段台阶）。
        返回 True 即视为加载成功（含部分加载）。
        """
        filepath = Path(filename)

        if not filepath.exists():
            alt = None
            if filepath.suffix == '.pth':
                alt = filepath.with_suffix('.npy')
            elif filepath.suffix == '.npy':
                alt = filepath.with_suffix('.pth')
            if alt is not None and alt.exists():
                filepath = alt

        if not filepath.exists():
            return False

        if not self.layout_matches(filepath):
            print('[WARN] 优化器布局与本次训练不同（warp / freeze 开关变过），'
                  '优化器状态已作废并重置。')
            # 整份作废级别=shape 类失败：登记后 save() 本轮拒绝自动保存，
            # 免得覆盖掉盘上可能还能救的存档（按张量跳过的部分加载不在此列）。
            load_events.emit_event('shape', self.name,
                                   f'{os.fspath(filepath)}: 优化器布局不一致')
            return False

        # 读成 {param_i: ndarray}。新格式是 zip+npy，老优化器存档可能是 pickle。
        fmt = self._detect_format(filepath)
        d = None
        try:
            if fmt == 'zip_npy':
                d = {}
                with zipfile.ZipFile(filepath, 'r') as zf:
                    for nm in zf.namelist():
                        if nm.endswith('.npy'):
                            with zf.open(nm) as entry:
                                d[nm[:-4]] = np.load(io.BytesIO(entry.read()))
            elif fmt == 'pickle':
                with open(filepath, 'rb') as f:
                    d = pickle.load(f)
        except Exception as e:
            print(f"[WARN] Failed to load optimizer state from '{filepath}': {e}")
            return False
        if not isinstance(d, dict) or not d:
            return False

        weights = self.get_weights()
        try:
            cur_keys = self._weight_keys()
        except Exception:
            cur_keys = None

        saved_keys = None
        p_names = self._names_path(filepath)
        if p_names.is_file():
            try:
                saved_keys = json.loads(p_names.read_text(encoding='utf-8')).get('keys') or []
            except Exception:
                saved_keys = None
            if saved_keys and len(saved_keys) != len(weights):
                saved_keys = None       # 名字个数对不上：退回位置索引

        n_copied = 0
        for i, w in enumerate(weights):
            src_arr = None
            if saved_keys and cur_keys and i < len(cur_keys):
                name = cur_keys[i]
                if name in saved_keys:
                    src_arr = d.get('param_%d' % saved_keys.index(name))
            if src_arr is None:
                src_arr = d.get('param_%d' % i)     # 位置回退（老存档）
            if src_arr is None:
                continue
            if tuple(int(x) for x in np.asarray(src_arr).shape) != tuple(int(x) for x in w.shape):
                continue                             # 形状对不上：跳过（部分加载）
            arr = np.asarray(src_arr)
            if arr.ndim == 0:
                arr = arr.reshape(1)                 # ascontiguousarray 只接受 ≥1 维
            with torch.no_grad():
                src = torch.from_numpy(np.ascontiguousarray(arr)).to(
                    device=w.device, dtype=w.dtype)
                if src.dim() == 0 or w.dim() == 0:   # 0 维张量（iterations/lr_cur）
                    src = src.reshape(w.shape)
                w.data.copy_(src)
            n_copied += 1

        if n_copied == 0:
            return False
        if n_copied < len(weights):
            print(f'[INFO] 优化器状态部分加载：{n_copied}/{len(weights)} 个张量已按名字/形状对齐，'
                  f'其余保持初始化值（典型原因：换分辨率或结构选项变化）。')
        return True

nn.OptimizerBase = OptimizerBase
