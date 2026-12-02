"""per_image_loss — 训练时按图累积 loss，落盘到脸集目录下的单一文件。

设计要点
--------
* 一份文件：每个脸集目录一个 ``.train_loss.json``，不另存副本、不写 logs。
* 绑三元组：set = ``<模型名>｜<src集>→<dst集>``。同一份 DST 被多个模型共用时互不串味；
  改 dat 换数据重训会自动开新 set（旧 set 保留可对比）。
* 累积统计：n=采样次数, m=累计均值, last=最近一次, ema=近 100 次加权均值, it=最近采样 iter。
  WebUI 排序默认用 ema（「现在多难」），n 小的时候向全局均值收缩（见 tools/faceid_browser.py）。
* 分项：ds=DSSIM(×5+×5) / em=眼嘴 L1(×300) / mk=遮罩 MSE(×10)，都是**已加权**的贡献值，
  用于判断「为什么这张高」。分项只读采集，不影响 loss 求和与反传。
* 原子写：临时文件 + os.replace，训练中途断电不会写坏。
* 多份并存：每个文件最多留 5 份 set（`_MAX_SETS`）。各阶段数据都不删，读取侧由
  WebUI 按 cfg 分组、再按时间衰减加权合并（见 tools/faceid_browser.py `_load_merged_loss`）——
  合并只发生在「同一份配置」的 set 之间，因为改 eyes_mouth 这类权重会整体平移数值尺度。

v2 相对 v1 的变化
-----------------
1. 每张图增加 ema / it / ds / em / mk（v1 只有 n/m/last，v1 文件仍可读，缺的字段不补）。
2. set 增加 cfg（训练配置快照）与 start_iter —— 跨 set 比较前先看 cfg，避免把两套
   不同增强/权重的数字放一起比。
3. set 名带上父目录（``身份B/aligned`` 而不是 ``aligned``）—— 旧口径里 src-src 与
   src-dst 两种训练会因为两边 junction 真名都叫 aligned 而撞成同一个键。
4. 落盘移到后台 writer 线程：训练线程只做「快照 + 入队」。v1 实测 4MB 的 JSON
   读改写要 267ms，在 1.1s/步的节奏里是可见尖峰（日志里 1394ms 那类）。

ema 的合成方式
--------------
α=0.99 的 EMA 等价于「有效权重 100 次采样」的加权均值，因此跨 flush / 跨进程可以
按权重合并：``ema_new = (ema_old*100 + mean_delta*delta_n) / (100 + delta_n)``。
这样重启训练不会把 ema 丢掉，也不需要在训练线程里读文件。

调用点：models/ModelBase.train_one_iter() —— 那儿刚 generate_next_samples 完、
onTrainOneIter 刚结束，last_filenames 与 per-sample loss 向量是同一批。

已知边界（v1 起就有，未改）
---------------------------
src-src 训练时两边路径解析到同一个目录，src/dst 两条 loss 向量会累积进同一行，
``n`` 因此按 2 倍计、``m`` 是两种 loss 的混合值。它仍然是「这张脸多难」的单调指标，
但不是单一 loss 的均值。src-dst 训练（各指不同目录）不受影响。
"""

import atexit
import functools
import json
import os
import queue
import threading
import time
from pathlib import Path

_FILE_NAME = '.train_loss.json'
_FLUSH_SECONDS = 60.0          # 时间触发落盘
_FLUSH_SAMPLES = 4000          # 采样次数触发落盘（约 160 batch × 24）
_MAX_SETS = 5                  # 每个文件保留的 set 数（读取侧按 cfg 分组 + 时间加权合并）
_EMA_WEIGHT = 100.0            # ema 等价窗口（α=0.99 -> 有效权重 100 次采样）
_QUEUE_MAX = 16                # 待写队列长度；正常节奏（1 次/分钟）永远填不满
_QUEUE_PUT_TIMEOUT = 5.0       # 极端情况下最多阻塞训练线程这么久，再放弃（绝不丢静默数据）
_WRITER_JOIN_TIMEOUT = 60.0

# 换 set 判断用的目录名：这些名字是「工作区挂载点」，本身不含身份信息
_GENERIC_DIR_NAMES = {'aligned', 'data_src', 'data_dst', 'frames', 'img', 'images'}

# cfg 快照：只记会影响 loss 数值尺度的项，避免文件膨胀
_CFG_KEYS = (
    'resolution', 'archi_type', 'ae_dims', 'e_dims', 'd_dims', 'd_mask_dims', 'batch_size',
    'lr', 'ct_mode', 'masked_training', 'blur_out_mask', 'gradient_checkpointing', 'use_bf16',
    'eyes_mouth_prio', 'eyes_scale', 'mouth_scale', 'uniform_yaw',
    'random_warp', 'random_src_flip', 'random_dst_flip', 'random_hsv_power',
    'random_color_power', 'random_color_alg', 'random_noise_power', 'random_occlusion_power',
    'edge_enhance_power', 'face_style_power', 'bg_style_power', 'vgg_perceptual_power',
    'gan_power', 'true_face_power', 'lr_plateau_factor', 'lr_dropout',
    'freeze_encoder', 'freeze_decoder_dst', 'pretrain',
)

_lock = threading.Lock()
_acc = {}      # (file_path, set_key) -> {'per': {name: row}}
_meta = {}     # file_path -> {'set': set_key, 'iter': int, 'cfg': dict}
_dirty = set()
_last_flush = time.time()
_pending_samples = 0

_wq = queue.Queue(maxsize=_QUEUE_MAX)
_writer = None
_writer_lock = threading.Lock()
_dropped = 0


# ── 名字 / 配置 ──────────────────────────────────────────────────────────────

def _dir_of(p):
    """训练数据路径可能是目录，也可能是 PAK 文件 —— 统一取能放 sidecar 的目录。"""
    try:
        p = Path(str(p))
    except Exception:
        return None
    if p.is_dir():
        return p
    if p.parent.is_dir():
        return p.parent
    return None


@functools.lru_cache(maxsize=32)
def _resolved(p):
    try:
        return Path(str(p)).resolve()
    except Exception:
        return Path(str(p))


def _real_name(p):
    """解析 junction 后取「能区别人物」的名字。

    训练常走 workspace\\data_src\\aligned 这类 junction，两边 basename 都是 aligned，
    直接用会导致换人物时 set 名不变、旧统计被覆盖。v2 起：真名落在 aligned/frames
    这类挂载点目录时，再带上父目录（<素材库>\\SRC\\身份B\\aligned -> 身份B/aligned）。
    """
    if not p:
        return ''
    rp = _resolved(str(p))
    name = rp.name
    if name in _GENERIC_DIR_NAMES:
        try:
            parent = rp.parent.name
            if parent:
                return f'{parent}/{name}'
        except Exception:
            pass
    return name


def _basename(p):
    return _real_name(str(p)) if p else ''


def _cfg_of(model):
    opts = getattr(model, 'options', None)
    if not isinstance(opts, dict):
        return {}
    out = {}
    for k in _CFG_KEYS:
        if k not in opts:
            continue
        v = opts.get(k)
        if isinstance(v, bool) or isinstance(v, int):
            out[k] = v
        elif isinstance(v, float):
            out[k] = round(v, 6)
        elif isinstance(v, str):
            out[k] = v[:24]
    return out


# ── 逐样本取值 ───────────────────────────────────────────────────────────────

def _vec_list(t):
    """tensor/np 向量 -> list[float]（一次 D2H，绝不逐元素同步）。"""
    if t is None:
        return None
    try:
        if hasattr(t, 'detach'):
            t = t.detach()
        if hasattr(t, 'cpu'):
            t = t.cpu()
        if hasattr(t, 'flatten'):
            t = t.flatten()
        if hasattr(t, 'tolist'):
            return [float(x) for x in t.tolist()]
        return [float(x) for x in list(t)]
    except Exception:
        return None


def _pair(fnames, vec, parts=None):
    """文件名与 per-sample 数值一一配对；长度不一致时取短的那边。"""
    if fnames is None or vec is None:
        return []
    vals = _vec_list(vec)
    if vals is None:
        return []
    pd = None
    if parts:
        pd = {k: _vec_list(v) for k, v in parts.items()}
        pd = {k: v for k, v in pd.items() if v}
    try:
        n = min(len(fnames), len(vals))
    except Exception:
        return []
    out = []
    for i in range(n):
        try:
            name = _basename(fnames[i])
            if not name:
                continue
            comp = None
            if pd:
                comp = {k: v[i] for k, v in pd.items() if i < len(v)}
                if not comp:
                    comp = None
            out.append((name, float(vals[i]), comp))
        except Exception:
            continue
    return out


def _new_row(v, it):
    return {'n': 1, 'sum': float(v), 'last': float(v), 'it': int(it),
            'ds': [0.0, 0], 'em': [0.0, 0], 'mk': [0.0, 0]}


# ── 累积 ─────────────────────────────────────────────────────────────────────

def record(model):
    """在 train_one_iter 末尾调用：把本批 (文件名, loss, 分项) 累积起来。"""
    global _pending_samples

    src_path = getattr(model, 'training_data_src_path', None)
    dst_path = getattr(model, 'training_data_dst_path', None)
    fnames = getattr(model, 'last_filenames', None) or []

    model_name = getattr(model, 'model_name', 'model')
    src_name = _basename(src_path) if src_path else 'src'
    dst_name = _basename(dst_path) if dst_path else 'dst'
    set_key = f'{model_name}｜{src_name}→{dst_name}'
    it = int(getattr(model, 'iter', 0))

    parts = getattr(model, '_last_loss_parts', None) or {}
    src_parts = parts.get('src') if isinstance(parts, dict) else None
    dst_parts = parts.get('dst') if isinstance(parts, dict) else None

    pairs = []
    src_vec = getattr(model, '_last_src_loss_per_sample', None)
    if src_vec is not None and len(fnames) > 0:
        pairs.append((src_path, _pair(fnames[0], src_vec, src_parts)))
    dst_vec = getattr(model, '_last_dst_loss_per_sample', None)
    if dst_vec is not None and len(fnames) > 1:
        pairs.append((dst_path, _pair(fnames[1], dst_vec, dst_parts)))

    if not pairs:
        return

    n_new = 0
    with _lock:
        cfg = _cfg_of(model)
        for data_path, items in pairs:
            if not items:
                continue
            d = _dir_of(data_path)
            if d is None:
                continue
            fp = str(d / _FILE_NAME)
            _meta[fp] = {'set': set_key, 'iter': it, 'cfg': cfg}
            slot = _acc.setdefault((fp, set_key), {'per': {}, 'first_iter': it})
            slot.setdefault('first_iter', it)
            per = slot['per']
            for name, v, comp in items:
                row = per.get(name)
                if row is None:
                    row = _new_row(v, it)
                    per[name] = row
                else:
                    row['n'] += 1
                    row['sum'] += v
                    row['last'] = float(v)
                    row['it'] = it
                if comp:
                    for k, slot in (('ds', 'ds'), ('em', 'em'), ('mk', 'mk')):
                        x = comp.get(k)
                        if x is None:
                            continue
                        row[slot][0] += float(x)
                        row[slot][1] += 1
                n_new += 1
            _dirty.add(fp)
        _pending_samples += n_new

    if _pending_samples >= _FLUSH_SAMPLES or (time.time() - _last_flush) >= _FLUSH_SECONDS:
        flush(force=True)


# ── 落盘（后台线程） ─────────────────────────────────────────────────────────

def _ensure_writer():
    global _writer
    if _writer is not None and _writer.is_alive():
        return
    with _writer_lock:
        if _writer is not None and _writer.is_alive():
            return
        _writer = threading.Thread(target=_writer_loop, name='per-image-loss-writer', daemon=True)
        _writer.start()


def _writer_loop():
    while True:
        item = _wq.get()
        try:
            if item is None:
                return
            fp, deltas, meta = item
            _apply(fp, deltas, meta)
        except Exception:
            pass
        finally:
            try:
                _wq.task_done()
            except Exception:
                pass


def _read_existing(fp):
    try:
        with open(fp, encoding='utf-8') as f:
            doc = json.load(f)
        if isinstance(doc, dict) and isinstance(doc.get('sets'), dict):
            return doc['sets']
    except Exception:
        pass
    return {}


def _write_atomic(fp, doc):
    tmp = fp + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(doc, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, fp)


def _merge_row(old, delta):
    """把一批增量并进已有记录（v1 老记录只有 n/m/last，也能并）。"""
    dn = int(delta.get('n', 0) or 0)
    dsum = float(delta.get('sum', 0.0) or 0.0)
    on = int((old or {}).get('n', 0) or 0)
    om = (old or {}).get('m')
    try:
        om = float(om) if om is not None else None
    except Exception:
        om = None

    if not old or on <= 0 or om is None:
        n_tot = dn
        m_new = (dsum / dn) if dn else 0.0
    else:
        n_tot = on + dn
        m_new = ((om * on + dsum) / n_tot) if n_tot else om

    mean_delta = (dsum / dn) if dn else m_new
    # ema：有效权重 _EMA_WEIGHT 的加权均值，跨 flush / 跨进程可合并
    base = (old or {}).get('ema')
    try:
        base = float(base) if base is not None else None
    except Exception:
        base = None
    if base is None:
        base = om
    if base is None:
        ema_new = mean_delta
    else:
        ema_new = (base * _EMA_WEIGHT + mean_delta * dn) / (_EMA_WEIGHT + dn) if dn else base

    out = {
        'n': int(n_tot),
        'm': round(float(m_new), 6),
        'last': round(float(delta.get('last', m_new)), 6),
        'ema': round(float(ema_new), 6),
        'it': int(delta.get('it', 0) or 0),
    }
    for key in ('ds', 'em', 'mk'):
        ds, dc = delta.get(key) or (0.0, 0)
        if not dc:
            if old and key in old:
                out[key] = old[key]
            continue
        old_pair = (old or {}).get(key)
        # 文件里存的是 [均值, 计数]，合并时要先还原成总和
        o_c = int(old_pair[1]) if isinstance(old_pair, (list, tuple)) and len(old_pair) == 2 else 0
        o_s = float(old_pair[0]) * o_c if o_c else 0.0
        tot_c = o_c + int(dc)
        out[key] = [round((o_s + float(ds)) / tot_c, 6) if tot_c else 0.0, tot_c]
    return out


def _apply(fp, deltas, meta):
    sets = _read_existing(fp)
    now = time.strftime('%Y-%m-%dT%H:%M:%S')
    for set_key, payload in deltas.items():
        per = payload.get('per') or {}
        first_iter = int(payload.get('first_iter', 0) or 0)
        sec = sets.get(set_key) or {}
        loss = sec.get('loss')
        if not isinstance(loss, dict):
            loss = {}
        for name, delta in per.items():
            loss[name] = _merge_row(loss.get(name), delta)
        m = meta or {}
        new_sec = {
            'iter': int(m.get('iter', sec.get('iter', 0)) or 0),
            'updated': now,
            'loss': loss,
        }
        if sec.get('start_iter'):
            new_sec['start_iter'] = sec['start_iter']
        else:
            new_sec['start_iter'] = first_iter or int(m.get('iter', 0) or 0)
        cfg = sec.get('cfg') or m.get('cfg')
        if cfg:
            new_sec['cfg'] = cfg
        sets[set_key] = new_sec

    if len(sets) > _MAX_SETS:
        ordered = sorted(sets.items(), key=lambda kv: kv[1].get('updated', ''), reverse=True)
        sets = dict(ordered[:_MAX_SETS])

    _write_atomic(fp, {'v': 2, 'sets': sets})


def flush(force=True):
    """把累积量交给后台 writer，返回入队的文件数（训练线程不做 JSON 读改写）。"""
    global _last_flush, _pending_samples, _dropped

    with _lock:
        if not _dirty:
            return 0
        if not force and (time.time() - _last_flush) < _FLUSH_SECONDS:
            return 0

        by_file = {}
        for (fp, set_key), slot in _acc.items():
            per = {}
            for name, row in slot['per'].items():
                per[name] = {
                    'n': row['n'],
                    'sum': row['sum'],
                    'last': row['last'],
                    'it': row['it'],
                    'ds': [row['ds'][0], row['ds'][1]],
                    'em': [row['em'][0], row['em'][1]],
                    'mk': [row['mk'][0], row['mk'][1]],
                }
            if per:
                by_file.setdefault(fp, {})[set_key] = {
                    'per': per, 'first_iter': int(slot.get('first_iter', 0) or 0)}
        meta_snapshot = {fp: dict(m) for fp, m in _meta.items()}
        dirty_snapshot = set(_dirty)
        _acc.clear()
        _dirty.clear()
        _pending_samples = 0
        _last_flush = time.time()

    _ensure_writer()
    queued = 0
    for fp in dirty_snapshot:
        deltas = by_file.get(fp)
        if not deltas:
            continue
        payload = (fp, deltas, meta_snapshot.get(fp, {}))
        try:
            _wq.put(payload, timeout=_QUEUE_PUT_TIMEOUT)
            queued += 1
        except queue.Full:
            # 写盘 5 秒都腾不出位置：只在磁盘完全卡死时才会发生，记录是旁路，放弃这一批
            _dropped += 1
    return queued


def dropped_batches():
    """被放弃的批次数（0 表示一条记录都没丢）。"""
    return _dropped


def flush_and_wait(timeout=_WRITER_JOIN_TIMEOUT):
    """退出前用：把队列写完再返回。"""
    flush(force=True)
    try:
        _wq.join()
    except Exception:
        pass


# ── 读取（WebUI 用） ─────────────────────────────────────────────────────────

def load_loss(dir_path, set_key=None):
    """读某个脸集目录下的 loss 表。set_key 为空时取 updated 最新的那个 set。

    返回 (set_key, {filename: {'n','m','last','ema','it','ds','em','mk'}}, meta)；
    没有文件返回 (None, {}, {})。
    """
    fp = Path(str(dir_path)) / _FILE_NAME
    try:
        with open(fp, encoding='utf-8') as f:
            doc = json.load(f)
    except Exception:
        return None, {}, {}
    sets = doc.get('sets') or {}
    if not sets:
        return None, {}, {}
    if set_key and set_key in sets:
        k = set_key
    else:
        k = max(sets.items(), key=lambda kv: kv[1].get('updated', ''))[0]
    sec = sets[k] or {}
    return k, sec.get('loss') or {}, {'iter': sec.get('iter'), 'updated': sec.get('updated'),
                                      'start_iter': sec.get('start_iter'), 'cfg': sec.get('cfg'),
                                      'available': list(sets.keys())}


def list_sets(dir_path):
    """列出该目录下所有 set（供 WebUI 选择）。"""
    fp = Path(str(dir_path)) / _FILE_NAME
    try:
        with open(fp, encoding='utf-8') as f:
            doc = json.load(f)
    except Exception:
        return []
    out = []
    for k, sec in (doc.get('sets') or {}).items():
        loss = sec.get('loss') or {}
        ns = [int(v.get('n', 0) or 0) for v in loss.values() if isinstance(v, dict)]
        out.append({'set': k, 'iter': sec.get('iter'), 'start_iter': sec.get('start_iter'),
                    'updated': sec.get('updated'), 'count': len(loss),
                    'n_median': (sorted(ns)[len(ns) // 2] if ns else 0),
                    'cfg': sec.get('cfg')})
    out.sort(key=lambda x: x.get('updated') or '', reverse=True)
    return out


def _atexit():
    try:
        flush(force=True)
        flush_and_wait()
    except Exception:
        pass


atexit.register(_atexit)
