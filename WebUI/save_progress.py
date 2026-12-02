"""检查点保存进度：只看模型目录里正在写的 ``.tmp``，不碰训练进程。

为什么需要它
------------
退出训练（以及每 500 次迭代的自动保存）要写 2–3 GB：``data.dat`` + 5 个权重。
训练侧只打了

    io.log_info("正在保存……", end='\\r')            # Trainer.model_save()
    Saving:  60%|######    | 3/5 [00:03<00:02, ...]  # io.progress_bar_generator

两类 ``\\r`` 进度行，终端按“行”渲染时它们只会互相覆盖；而按文件看，五份权重
是 ``encoder → inter → decoder_src → decoder_dst → src_dst_opt``，最后那份
1.4 GB 独占整次保存 16 秒里的 12 秒（2026-10-26 身份C 实测：0/2/2/4/16 秒）。
于是“进度条”会卡在 80% 一动不动，正是最需要反馈的那一段。

怎么量才算诚实
--------------
``core/leras/layers/Saveable.save_weights`` 先把权重写进 ``<name>.tmp``，
写完才 ``unlink`` 旧的 ``<name>`` 并 rename；``core/pathex.write_bytes_safe``
写 ``data.dat`` 同理。所以在写某个文件期间：

* ``<name>.tmp`` 存在且**在变大** → 这个文件写了多少 = tmp 大小 / 旧文件大小
  （旧文件此刻还在，尺寸就是同一次保存完成后的大小，误差可忽略）；
* ``<name>`` 的 tmp 消失（rename 完成） → 这个文件写完；
* 全部 tmp 都消失 → 这次保存结束。

不注入训练进程、不改训练代码，纯文件系统事实。
"""
from __future__ import annotations

import time
from pathlib import Path

# 训练保存会写这两类文件（权重 + 数据包）。summary.txt / meta_cache.json
# 是几百字节的元数据，不参与进度。
SAVE_SUFFIXES = ('.pth', '.dat')
# 小于这个尺寸的“旧文件”不可信（例如刚建的新模型只剩几百字节），
# 分母不可用时按“已写一半”显示，不假装精确。
MIN_EXPECTED = 64 * 1024
DONE_HOLD_SECONDS = 4.0
# 文件之间的空隙（rename → 下一个 tmp）不该让进度条闪一下没掉
GAP_HOLD_SECONDS = 6.0


class SaveWatcher:
    """按模型目录里的 tmp 写入量估算保存进度。

    关键区分：保存开始前，每个目标文件都还带着**上一次保存**的旧副本。
    「这个文件写完了」不能看"文件存在"，只能看它的 mtime 在这次保存开始后变过
    （tmp rename 上去会刷新 mtime）。所以空闲时每次轮询都记一份基线
    （大小 + mtime），保存期间拿 mtime 与基线比较。
    """

    def __init__(self, model_dir, model_name: str | None = None):
        self.dir = Path(model_dir)
        self.model_name = model_name
        self._started = None
        self._finished = None
        self._baseline = {}          # name -> (size, mtime)
        self._last = None            # 上一次算出的状态（空隙里沿用）

    # ── 扫描 ────────────────────────────────────────────────────────────
    def _scan(self):
        """返回 (正在写的 tmp, 目标文件) 两组 {basename: (size, mtime)}。"""
        temps, totals = {}, {}
        try:
            entries = list(self.dir.iterdir())
        except OSError:
            return temps, totals
        prefix = (self.model_name + '_') if self.model_name else ''
        for entry in entries:
            try:
                if not entry.is_file():
                    continue
                name = entry.name
                if name.endswith('.tmp'):
                    base = name[:-4]
                    if base.endswith(SAVE_SUFFIXES) and base.startswith(prefix):
                        stat = entry.stat()
                        temps[base] = (stat.st_size, stat.st_mtime)
                    continue
                if name.endswith(SAVE_SUFFIXES) and name.startswith(prefix):
                    stat = entry.stat()
                    totals[name] = (stat.st_size, stat.st_mtime)
            except OSError:
                continue
        return temps, totals

    # ── 查询 ────────────────────────────────────────────────────────────
    def status(self) -> dict:
        temps, totals = self._scan()
        now = time.time()
        if not temps:
            had_session = self._started is not None
            last = self._last
            # 每个目标文件的 mtime 都比基线新 = 这次保存把文件全换掉了（真收尾）；
            # 否则只是"文件之间那一瞬没有 tmp"，进度条要接着走，不能判完成。
            complete = bool(self._baseline) and all(
                name in totals and totals[name][1] > base[1] + 0.001
                for name, base in self._baseline.items())
            if not complete and last and now - last['at'] <= GAP_HOLD_SECONDS:
                kept = {key: value for key, value in last.items() if key not in ('at', 'seconds')}
                kept['elapsed'] = round(kept.get('elapsed', 0) + (now - last['at']), 1)
                self._last = dict(kept, at=now, seconds=0.0)
                return kept
            # 真收尾 / 真的空闲：从这一刻起重取基线。
            # （保存中间不能重取，否则已写完的文件会被当成"没变过"而退回 0%。）
            self._baseline = dict(totals)
            self._started = None
            self._last = None
            if had_session:
                self._finished = now
            if self._finished is not None and now - self._finished <= DONE_HOLD_SECONDS:
                return {'status': 'done', 'percent': 100,
                        'completed': (last or {}).get('total', 0),
                        'total': (last or {}).get('total', 0),
                        'current': '', 'files': [],
                        'elapsed': round((last or {}).get('seconds', 0.0), 1)}
            self._finished = None
            return {'status': 'idle'}

        if self._started is None:
            self._started = now

        targets = sorted(set(temps) | set(totals))
        fractions = {}
        for name in targets:
            base = self._baseline.get(name)
            if name in temps:
                written = temps[name][0]
                expected = base[0] if base else totals.get(name, (0, 0))[0]
                fractions[name] = (written / expected) if expected >= MIN_EXPECTED else 0.5
            elif base is not None:
                # mtime 变过 = 这次保存已经把它 rename 上去了；没变 = 还带着上次的旧副本
                fractions[name] = 1.0 if totals[name][1] > base[1] + 0.001 else 0.0
            else:
                # 我们是在保存中途才开始看的：这份可能早就写完了，不假装知道
                fractions[name] = 0.5
        fractions = {name: max(0.0, min(1.0, value)) for name, value in fractions.items()}
        percent = round(100.0 * sum(fractions.values()) / len(targets)) if targets else 0
        completed = sum(1 for value in fractions.values() if value >= 1.0)
        state = {'status': 'saving', 'percent': percent,
                 'completed': completed, 'total': len(targets),
                 'current': '、'.join(sorted(temps)), 'files': sorted(temps),
                 'elapsed': round(now - self._started, 1)}
        self._last = dict(state, at=now, seconds=now - self._started)
        return state


_WATCHERS: dict[str, SaveWatcher] = {}


def save_progress(model_dir, model_name: str | None = None) -> dict:
    """给 WebUI 用的入口：按目录缓存 watcher，同一个模型反复轮询不丢状态。"""
    if not model_dir:
        return {'status': 'idle'}
    key = str(model_dir)
    watcher = _WATCHERS.get(key)
    if watcher is None or watcher.model_name != model_name:
        if len(_WATCHERS) > 8:
            _WATCHERS.clear()
        watcher = _WATCHERS[key] = SaveWatcher(model_dir, model_name)
    try:
        return watcher.status()
    except Exception:                                    # 目录被删/无权限
        return {'status': 'idle'}
