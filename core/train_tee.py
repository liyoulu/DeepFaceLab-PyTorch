"""把训练输出同时落一份到 logs/train.log（看板读终端靠它）。

为什么需要：看板的 `/api/terminal` 是 `WebUI/training_output.py` 用
`psutil.process.open_files()` 找**训练进程当前打开着的** `.log/.out/.err` 再读尾部。
只有"启动训练"（`WebUI/training_launcher.launch`）会把 stdout 重定向到
`logs/training-resume.log`；从 PowerShell / trainctl 提示的
`Start-Process main.py train ...` 直接启动时，stdout 进控制台，一个文件都没有，
看板就只能显示空终端 + LR/均值/ΔH 全「—」（用户 2026-10-21 遇到的就是这个）。

这里给 stdout/stderr 套一个 tee：额外写 `logs/train.log` 并**保持句柄打开**，
于是不管用哪种方式启动，看板都能读到。

注意：stdout 已经是被重定向到文件时不套 tee（`training-resume.log` 那条路径），
否则同一段输出会被看板读两遍、终端里出现重复行。
"""
from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

LOG_NAME = 'train.log'
ROTATE_SUFFIX = '.1'
MAX_BYTES = 16 * 1024 * 1024
KEEP_BYTES = 4 * 1024 * 1024

_handle = None          # 保持打开：看板靠 psutil.open_files() 找它


def log_path(root=None) -> Path:
    base = Path(root) if root is not None else Path(__file__).resolve().parents[1]
    return base / 'logs' / LOG_NAME


def _stdout_is_a_file() -> bool:
    """stdout 已经被重定向到普通文件了吗（启动器那条路径）。"""
    try:
        mode = os.fstat(sys.stdout.fileno()).st_mode
    except (AttributeError, OSError, ValueError):
        return False
    return stat.S_ISREG(mode)


def _rotate(path: Path) -> None:
    try:
        if path.exists() and path.stat().st_size > MAX_BYTES:
            tail = path.read_bytes()[-KEEP_BYTES:]
            path.with_name(path.name + ROTATE_SUFFIX).write_bytes(tail)
            path.unlink()
    except OSError:
        pass


class _Tee:
    """把写操作分给两个流；日志那侧失败绝不影响控制台。"""

    def __init__(self, stream, handle):
        self._stream = stream
        self._handle = handle

    def write(self, text):
        try:
            self._handle.write(text)
        except (OSError, ValueError):
            pass
        return self._stream.write(text)

    def flush(self):
        try:
            self._handle.flush()
        except (OSError, ValueError):
            pass
        return self._stream.flush()

    def __getattr__(self, name):
        return getattr(self._stream, name)


def install(root=None):
    """装上 tee；返回日志路径（不需要/装不上时返回 None）。"""
    global _handle
    if _handle is not None:
        return log_path(root)
    if _stdout_is_a_file():
        return None
    path = log_path(root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _rotate(path)
        _handle = path.open('a', encoding='utf-8', errors='replace', buffering=1)
    except OSError:
        _handle = None
        return None
    sys.stdout = _Tee(sys.stdout, _handle)
    sys.stderr = _Tee(sys.stderr, _handle)
    return path


def close():
    """测试用；正式训练不需要关（进程退出时一起释放）。"""
    global _handle
    try:
        if _handle is not None:
            _handle.flush()
            _handle.close()
    except (OSError, ValueError):
        pass
    _handle = None
