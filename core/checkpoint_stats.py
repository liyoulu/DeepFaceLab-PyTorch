"""从 `<模型>_data.dat` 的 loss 窗口算「最近一段的 SRC / DST 均值」。

用途：训练停着的时候（没有 stdout 日志、没有 `.train_summary.jsonl`）看板的
SRC MEAN / DST MEAN 仍能给出东西 —— 检查点里本来就存着 `iter` + `loss_history`
（`checkpoint_data.model_data` 写的同一个 dict，见该模块的字段说明）。

**不算 Δ/H**：那需要「保存时刻的墙钟时间」，`.dat` 里没有记（只有迭代号），
硬算就等于编数据。有 `.train_summary.jsonl`（含 `ts`）时才给每小时斜率。
"""
from __future__ import annotations

import os
import pickle
from pathlib import Path

import numpy as np

DEFAULT_WINDOW = 2000
DAT_SUFFIX = '_data.dat'


def find_checkpoint(model_dir) -> Path | None:
    """在目录里挑最新的 `<名字>_data.dat`（`.bak*` 一律不要）。"""
    try:
        candidates = [Path(entry) for entry in Path(model_dir).iterdir()
                      if entry.is_file() and entry.name.endswith(DAT_SUFFIX)
                      and '.bak' not in entry.name]
    except OSError:
        return None
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.stat().st_mtime)


def pick_active_model_dir(configured, root=None):
    """在 `{configured} ∪ 它的兄弟目录` 里挑 `_data.dat` 最新的那个。

    看板默认指向 `workspace/model`；但用户可能在 `workspace/model_身份C` 之类的手动
    `--model-dir` 训练，那里才是"正在用的模型"。按 dat 的 mtime 取最新，比猜名字可靠。
    """
    configured = Path(configured)
    base = Path(root) if root is not None else configured.parent
    best, best_stamp = None, -1.0
    candidates = [configured]
    try:
        candidates += [entry for entry in base.iterdir() if entry.is_dir()]
    except OSError:
        pass
    seen = set()
    for directory in candidates:
        try:
            key = str(directory.resolve()).lower()
        except OSError:
            key = str(directory).lower()
        if key in seen:
            continue
        seen.add(key)
        checkpoint = find_checkpoint(directory)
        if checkpoint is None:
            continue
        try:
            stamp = checkpoint.stat().st_mtime
        except OSError:
            continue
        if stamp > best_stamp:
            best, best_stamp = directory, stamp
    return best or configured


def resolve_model_dir(*candidates) -> Path | None:
    """给定几个候选目录，挑第一个真的有检查点的；都没有就试 workspace 下的兄弟目录。

    独立看板（6791）默认指向 `workspace/model`，但用户可能把模型放在
    `workspace/model_身份C` 之类的地方（手动 `--model-dir` 启动训练）。这时从
    "哪个目录里有最新的 `_data.dat`" 反推，比猜名字可靠。
    """
    for candidate in candidates:
        if not candidate:
            continue
        path = Path(candidate)
        if find_checkpoint(path):
            return path
    bases = set()
    for candidate in candidates:
        if candidate:
            path = Path(candidate)
            # 候选目录本身 + 它的父目录都要扫：模型可能放在 workspace/model_身份C 这种兄弟目录里
            bases.add(path.parent if path.suffix else path)
            bases.add(path.parent)
    newest, newest_time = None, -1.0
    for base in bases:
        try:
            entries = list(base.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_dir():
                continue
            checkpoint = find_checkpoint(entry)
            if checkpoint is None:
                continue
            stamp = checkpoint.stat().st_mtime
            if stamp > newest_time:
                newest, newest_time = entry, stamp
    return newest


def load(model_dir):
    """读检查点里的统计字段；文件缺失/损坏一律返回 None（绝不抛给调用方）。"""
    path = find_checkpoint(model_dir)
    if path is None:
        return None
    try:
        with path.open('rb') as stream:
            data = pickle.load(stream)
    except (OSError, pickle.UnpicklingError, EOFError, AttributeError, ImportError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return {'path': path, 'iter': data.get('iter'), 'base_iter': data.get('loss_base_iter'),
            'loss_history': data.get('loss_history')}


def trend(model_dir, window: int = 2000):
    """检查点 loss 窗口的最小二乘斜率（每迭代变化量）。

    返回 {'src_per_iter', 'dst_per_iter', 'rows'} 或 None。
    和"保存均值的每小时斜率"不是一回事：这里用的是每次迭代的原始 loss，
    窗口内的噪声更明显，所以只用来给"估算值"。
    """
    loaded = load(model_dir)
    if not loaded:
        return None
    try:
        rows = np.asarray(loaded.get('loss_history'), dtype=float)
    except (TypeError, ValueError):
        return None
    if rows.ndim != 2 or rows.shape[0] < 20 or rows.shape[1] < 2:
        return None
    tail = rows[-max(20, int(window)):]
    index = np.arange(tail.shape[0], dtype=float)
    mean_x = index.mean()
    denominator = float(((index - mean_x) ** 2).sum())
    if not denominator:
        return None
    result = {'rows': int(tail.shape[0])}
    for column, side in ((0, 'src'), (1, 'dst')):
        values = tail[:, column]
        mean_y = values.mean()
        result[side + '_per_iter'] = float(((index - mean_x) * (values - mean_y)).sum() / denominator)
    return result


def summary(model_dir, window: int = DEFAULT_WINDOW):
    """返回看板 `summary` 形状的 dict（status=ready）或 pending。"""
    pending = {'status': 'pending', 'message': '没有可用检查点（`<模型>_data.dat`）'}
    loaded = load(model_dir)
    if not loaded:
        return pending
    history = loaded.get('loss_history')
    if history is None:
        return pending
    try:
        rows = np.asarray(history, dtype=float)
    except (TypeError, ValueError):
        return pending
    if rows.ndim != 2 or rows.shape[0] == 0 or rows.shape[1] < 2:
        return pending
    # 只取最近 window 行（训练越久行数越多，均值要反映"现在"）
    tail = rows[-max(1, int(window)):]
    mean = tail.mean(axis=0)
    try:
        mtime = loaded['path'].stat().st_mtime
        import time as _time
        stamp = _time.strftime('%H:%M:%S', _time.localtime(mtime))
    except OSError:
        stamp = ''
    return {'status': 'ready',
            'iter': int(loaded.get('iter') or 0),
            'time': stamp,
            'src': float(mean[0]),
            'dst': float(mean[1]),
            'count': int(tail.shape[0]),
            'window': int(tail.shape[0]),
            'base_iter': int(loaded.get('base_iter') or 0),
            'source': 'checkpoint',
            'note': 'CHECKPOINT MEAN · 检查点 #%d · 最近 %d 迭代 · %s'
                    % (int(loaded.get('iter') or 0), int(tail.shape[0]), stamp)}
