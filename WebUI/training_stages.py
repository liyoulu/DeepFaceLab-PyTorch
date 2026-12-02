# -*- coding: utf-8 -*-
"""训练阶段账本：每个阶段练了多少 iter，以及这个阶段相对上一阶段动了哪些参数。

## 什么算一个阶段

一组**训练参数**就是一个阶段。同样的参数继续练、中途停过、重启过，都还是同一个阶段；
只有参数真的变了，才结束上一个阶段、开一个新阶段。

判据只看"生效值"，不看"谁改了它"：`WebUI/trainer.py` 每轮迭代把 model.options 和
generator settings 推进 `_mem_cache`，这里每 2 秒读一次缓存做对比。所以无论参数是从
`/Settings` 页、控制中心还是别处改的，阶段边界都一样准，也不需要各个入口自己记账。

阶段参数白名单见 `STAGE_KEYS`：只有真正改变训练行为的参数才算。
`max_backups` / `backup_interval` / `crash_threshold` / `write_preview_history` /
`target_iter` 这类记账开关不算——改了它们不该把一个阶段切断。

## 落盘

`<workspace>/train_stages.json`（和 train_log.jsonl 并排，不进模型目录）：

    {
      "version": 1,
      "models": {
        "身份B_SAEHD": {
          "updated_at": "2026-10-19 18:02:11",
          "stages": [
            {"index": 1, "signature": "3f9c1a07b2e4", "first_iter": 4090000,
             "last_iter": 4094000, "runs": 2, "started_at": "...",
             "params": {...完整参数快照...}},
            {"index": 2, "signature": "77ab0e5c9d31", "first_iter": 4094001,
             "last_iter": 4102340, "runs": 1, "started_at": "...",
             "changed": {"lr": [5e-05, 2.5e-05], "random_warp": [false, true]}}
          ]
        }
      }
    }

第一个阶段记**完整参数**当基线；之后每个阶段只记相对上一阶段"开关了哪些参数"（delta），
不重复抄一份全量参数。任意阶段的全量参数用 `full_params()` 从基线逐级回放。

`iters` 不落盘，读的时候按 `last_iter - first_iter + 1` 现算——这样即使某个阶段正在训练中，
数字也总是最新的。
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import time
from pathlib import Path

VERSION = 1
FILENAME = 'train_stages.json'

# 只有这些参数变了才算换阶段。
# 不含 max_backups / backup_interval / crash_threshold / write_preview_history /
# target_iter：它们是保存与退出策略，不是训练方式。
STAGE_KEYS = (
    'resolution', 'face_type', 'archi', 'ae_dims', 'e_dims', 'd_dims', 'd_mask_dims',
    'adabelief', 'clipgrad', 'gan_power', 'gan_patch_size', 'gan_dims',
    'lr', 'lr_cos', 'lr_dropout', 'use_bf16', 'models_opt_on_gpu',
    'random_warp', 'random_hsv_power', 'random_src_flip', 'random_dst_flip',
    'eyes_mouth_prio', 'uniform_yaw', 'blur_out_mask', 'use_fast_generator',
    'gradient_checkpointing', 'pretrain', 'true_face_power', 'face_style_power',
    'bg_style_power', 'vgg_perceptual_power', 'masked_training',
)

# 采样/换脸侧同样决定"练的是什么"，一并进签名。
SETTING_KEYS = ('batch_size', 'ct_mode')

# 两次观察间隔超过这个秒数，视为中间断过（停过训练/关过机）。
# 按需求：断了也算同一个阶段，只把 runs 记上，不切阶段。
GAP_SECONDS = 300
# last_iter 最多落后这么多秒落盘；阶段边界一定立刻写。
FLUSH_SECONDS = 60

_lock = threading.RLock()
_workspace = None
_cache_book = None
_cache_key = None
_last_seen = 0.0
_last_flush = 0.0


# ── 配置与路径 ────────────────────────────────────────────────────────────────

def configure(workspace):
    """指定工作区（train_stages.json 的父目录）。"""
    global _workspace, _cache_book, _cache_key
    with _lock:
        _workspace = str(workspace) if workspace else None
        _cache_book = None
        _cache_key = None


def _path():
    base = _workspace or os.getcwd()
    return Path(base) / FILENAME


def _load():
    """读账本；文件坏了就当空的重新来，绝不因为账本让训练监控挂掉。"""
    global _cache_book, _cache_key
    path = _path()
    key = str(path)
    if _cache_book is not None and _cache_key == key:
        return _cache_book
    book = {'version': VERSION, 'models': {}}
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(raw, dict) and isinstance(raw.get('models'), dict):
            raw.setdefault('version', VERSION)
            book = raw
    except (OSError, ValueError):
        pass
    _cache_book, _cache_key = book, key
    return book


def _save(book):
    path = _path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix='.train_stages-', suffix='.tmp')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump(book, stream, ensure_ascii=False, indent=1)
            os.replace(tmp, path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except OSError:
        pass


# ── 参数归一化 ────────────────────────────────────────────────────────────────

def _norm(value):
    """把 numpy / 浮点噪声归一成稳定的 JSON 值，签名才不会自己跳。"""
    if isinstance(value, float):
        return round(value, 10)
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, (list, tuple)):
        return [_norm(item) for item in value]
    if hasattr(value, 'tolist'):          # numpy 标量/数组
        return _norm(value.tolist())
    if isinstance(value, dict):
        return {str(k): _norm(v) for k, v in sorted(value.items())}
    return str(value)


def _snapshot(model_options, settings):
    """取这个阶段真正定义"训练方式"的参数。"""
    out = {}
    options = model_options if isinstance(model_options, dict) else {}
    for key in STAGE_KEYS:
        if key in options:
            out[key] = _norm(options[key])
    src = (settings or {}).get('settings_src') if isinstance(settings, dict) else None
    src = src if isinstance(src, dict) else {}
    loader = src.get('loader') if isinstance(src.get('loader'), dict) else {}
    if 'batch_size' in loader:
        out['batch_size'] = _norm(loader['batch_size'])
    for out_type in (src.get('output_sample_types') or []):
        if isinstance(out_type, dict) and 'ct_mode' in out_type:
            out['ct_mode'] = _norm(out_type['ct_mode'])
            break
    return out


def signature(params):
    payload = json.dumps(params, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha1(payload.encode('utf-8')).hexdigest()[:12]


def _diff(before, after):
    """只记变化：{key: [before, after]}。before 里没有的键记成 [null, after]。"""
    changed = {}
    for key in sorted(set(before) | set(after)):
        old, new = before.get(key), after.get(key)
        if old != new:
            changed[key] = [old, new]
    return changed


def full_params(stages, index):
    """从基线阶段逐级回放，得到第 index 阶段（0 起）的完整参数。"""
    if not stages:
        return {}
    index = max(0, min(index, len(stages) - 1))
    params = dict(stages[0].get('params') or {})
    for stage in stages[1:index + 1]:
        for key, pair in (stage.get('changed') or {}).items():
            value = pair[1] if isinstance(pair, (list, tuple)) and len(pair) == 2 else pair
            if value is None:
                params.pop(key, None)
            else:
                params[key] = value
    return params


# ── 观察与记账 ────────────────────────────────────────────────────────────────

def _stamp(now):
    return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now))


def _iters(stage):
    first, last = stage.get('first_iter'), stage.get('last_iter')
    if not isinstance(first, int) or not isinstance(last, int):
        return None
    return max(0, last - first + 1)


def _observe_locked(book, name, iterations, params, now):
    model = book['models'].setdefault(name, {'stages': [], 'updated_at': None})
    stages = model.setdefault('stages', [])
    sig = signature(params)
    cur = stages[-1] if stages else None

    if cur is None:
        stage = {
            'index': 1, 'signature': sig,
            'first_iter': iterations, 'last_iter': iterations,
            'runs': 1, 'started_at': _stamp(now),
            'params': params,                 # 基线：完整参数
        }
        stages.append(stage)
        return model

    if cur.get('signature') != sig:
        # 连改两次参数、一个 iter 都没练：就地覆盖，别留 0 iter 的空阶段。
        if (_iters(cur) or 0) <= 1:
            stages.pop()
        changed = _diff(full_params(stages, len(stages) - 1), params)
        stage = {
            'index': (stages[-1]['index'] + 1) if stages else 1,
            'signature': sig,
            'first_iter': iterations, 'last_iter': iterations,
            'runs': 1, 'started_at': _stamp(now),
        }
        if not stages:
            stage['params'] = params
        else:
            stage['changed'] = changed
        stages.append(stage)
        return model

    if iterations > (cur.get('last_iter') or 0):
        cur['last_iter'] = iterations
    return model


def observe(iterations, model_options, settings=None, now=None):
    """训练每轮迭代都可调用；只在阶段真的变化时切阶段。

    返回当前阶段摘要（和 `summary()` 同结构），拿不到迭代数时返回 None。
    """
    if not isinstance(iterations, int) or iterations <= 0:
        return None
    if not isinstance(model_options, dict) or not model_options:
        return None
    name = str(model_options.get('model_name') or '').strip() or 'model'
    params = _snapshot(model_options, settings)
    if not params:
        return None
    now = time.time() if now is None else float(now)

    global _last_seen, _last_flush
    with _lock:
        book = _load()
        before = None
        model = book['models'].get(name)
        if model and model.get('stages'):
            before = model['stages'][-1].get('signature')
        gap = bool(_last_seen) and (now - _last_seen) > GAP_SECONDS
        model = _observe_locked(book, name, iterations, params, now)
        stages = model['stages']
        # 中途断过、参数又没变：还是同一个阶段，只把 runs 记上。
        if gap and stages and stages[-1].get('signature') == before:
            stages[-1]['runs'] = int(stages[-1].get('runs') or 1) + 1
        _last_seen = now
        model['updated_at'] = _stamp(now)

        switched = before is not None and stages[-1].get('signature') != before
        if switched or (now - _last_flush) > FLUSH_SECONDS or not _last_flush:
            _save(book)
            _last_flush = now
        return _summarize(model, iterations)


def _summarize(model, live_iter=None):
    stages = (model or {}).get('stages') or []
    if not stages:
        return {'status': 'pending'}
    cur = stages[-1]
    last = live_iter if isinstance(live_iter, int) and live_iter >= cur['last_iter'] else cur.get('last_iter')
    iters = max(0, (last or 0) - (cur.get('first_iter') or 0) + 1) if last else _iters(cur)
    return {
        'status': 'ready',
        'index': cur.get('index'),
        'total': len(stages),
        'iters': iters,
        'first_iter': cur.get('first_iter'),
        'last_iter': last,
        'runs': cur.get('runs') or 1,
        'started_at': cur.get('started_at'),
        'changed': cur.get('changed') or {},
        'signature': cur.get('signature'),
    }


def summary(model_name=None, iterations=None):
    """当前阶段摘要，给 /api/terminal 和前端状态卡用。"""
    with _lock:
        book = _load()
        models = book.get('models') or {}
        if not models:
            return {'status': 'pending'}
        model = models.get(model_name) if model_name else None
        if model is None:
            model = max(models.values(), key=lambda m: (m.get('stages') or [{}])[-1].get('last_iter') or 0)
        return _summarize(model, iterations)


def book():
    """完整账本（复盘/报告脚本直接读这个）。"""
    with _lock:
        return json.loads(json.dumps(_load()))


def stages(model_name=None):
    """某个模型的阶段列表，附带现算的 iters 和回放出来的全量参数。"""
    with _lock:
        data = _load()
        models = data.get('models') or {}
        model = models.get(model_name) if model_name else None
        if model is None and models:
            model = max(models.values(), key=lambda m: (m.get('stages') or [{}])[-1].get('last_iter') or 0)
        if not model:
            return []
        rows = model.get('stages') or []
        out = []
        for position, stage in enumerate(rows):
            row = {k: v for k, v in stage.items() if k not in ('params',)}
            row['position'] = position
            row['iters'] = _iters(stage)
            row['params'] = full_params(rows, position)
            out.append(row)
        return out
