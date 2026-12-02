# -*- coding: utf-8 -*-
"""静默失败计数器 + 卡死看门狗（机制移植自上游 4.1 backend_merge/loud.py）。

为什么单独一个文件：这条链踩过的坑都是同一形态 ——
  导入错模块 / 读不存在的键 / 参数少传 / 挂错入口，
全部被 `except Exception: pass` 吞成「看起来正常」，表现出来是
「前端没反应」「只换了一张脸」。
约定：**每一次捕获都必须说出「哪里、什么异常、后果是什么」**，日志里能直接看出降级。

看门狗部分：导出链的两个卡死窗口（imap_unordered 阻塞迭代、池轮询循环）
挂 Watchdog，进度长时间不动就打全部线程栈 —— 以前是「进度条停住、
只能盲猜 + 重启」（NAS ffprobe / 模型换页都实测踩过）。
"""
from __future__ import annotations

import faulthandler
import os
import threading
import time


def enabled() -> bool:
    """DFL_LOUD=0 可关（只影响日志噪声，不影响功能）。默认开。"""
    return str(os.environ.get("DFL_LOUD", "1")).strip() not in ("0", "false", "no")


def watchdog_timeout() -> float:
    """看门狗「打栈」阈值（秒）。EXPORT_WATCHDOG=0 关闭；默认 45s。"""
    v = str(os.environ.get("EXPORT_WATCHDOG", "45")).strip()
    try:
        return float(v)
    except ValueError:
        return 45.0


def watchdog_fail_timeout() -> float:
    """看门狗「判失败」阈值（秒）。只挂在有轮询结构、能安全走失败分支的循环；
    0 或 <= 打栈阈值表示关闭判失败（只打栈）。默认 180s。"""
    v = str(os.environ.get("EXPORT_WATCHDOG_FAIL", "180")).strip()
    try:
        return float(v)
    except ValueError:
        return 180.0


# ── 静默降级计数（会话级；导出收尾时汇报一次） ──────────────────────────────
_lock = threading.Lock()
_fall_count = 0


def note(where: str, exc, effect: str, log=print) -> str:
    """把一次降级写成一行：`[loud] <where> · <类型>: <消息> · 后果：<effect>`。

    只说话，不改变控制流 —— 调用方原先 pass 就还是 pass。
    """
    global _fall_count
    with _lock:
        _fall_count += 1
    if not enabled():
        return ""
    line = "[loud] %s · %s: %s · 后果：%s" % (
        where, exc.__class__.__name__, str(exc)[:200], effect)
    try:
        log(line)
    except Exception:                                          # noqa: BLE001
        pass
    return line


def fall_count() -> int:
    with _lock:
        return _fall_count


def report(tag: str = "", log=print) -> None:
    """导出收尾汇报：这次任务里一共发生了多少次静默降级。0 次时不打扰。"""
    with _lock:
        n = _fall_count
    if n and enabled():
        try:
            log("[loud] %s 本次任务共 %d 处降级（详见上方 [loud] 行）" % (tag, n))
        except Exception:                                      # noqa: BLE001
            pass


def need(d: dict, keys, where: str, log=print) -> list:
    """必需键缺失时**说出来**（不抛异常）：返回值是缺的那些键。"""
    miss = [k for k in keys if d.get(k) in (None, "", [], {})]
    if miss and enabled():
        try:
            log("[loud] %s · 缺少键 %s · 后果：这一步会用默认值/跳过" % (where, miss))
        except Exception:                                      # noqa: BLE001
            pass
    return miss


class Watchdog:
    """进度停滞看门狗：后台线程监测 touch()，超时打全部线程栈。

    两档行为：
      · idle > timeout（默认 45s，EXPORT_WATCHDOG 可调）—— 打全部线程栈
        （每次停滞只打一次，恢复进展后允许下次再打）；
      · idle > fail_timeout（默认 180s，EXPORT_WATCHDOG_FAIL 可调；0 关闭）
        —— 置 failed 标志。主循环轮询到 failed 自行决定判失败；
        阻塞在迭代中间收不到标志时，至少栈已经打了，能看到卡在哪。
    """

    def __init__(self, where: str, log=print):
        self.where = where
        self.log = log
        self.timeout = watchdog_timeout()
        self.fail_timeout = watchdog_fail_timeout()
        self._last = time.time()
        self._dumped = False
        self._failed = False
        self._stop = threading.Event()
        if self.timeout <= 0:
            return          # EXPORT_WATCHDOG=0 → 整个看门狗关闭
        self._t = threading.Thread(target=self._run, daemon=True,
                                   name="watchdog:%s" % where)
        self._t.start()

    def touch(self):
        self._last = time.time()
        self._dumped = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

    @property
    def failed(self) -> bool:
        return self._failed

    def _run(self):
        while not self._stop.wait(1.0):
            idle = time.time() - self._last
            if idle > self.timeout and not self._dumped:
                self._dumped = True
                try:
                    print("[watchdog] %s 停滞 %.0fs —— 线程栈如下"
                          % (self.where, idle), flush=True)
                    faulthandler.dump_traceback(all_threads=True)
                except Exception:                              # noqa: BLE001
                    pass
            if self.fail_timeout > 0 and idle > self.fail_timeout and not self._failed:
                self._failed = True

    def close(self):
        self._stop.set()


class WatchdogStalled(RuntimeError):
    """看门狗判失败：任务链按普通失败分支处理（僵尸 job 标记已由调用方负责）。"""
