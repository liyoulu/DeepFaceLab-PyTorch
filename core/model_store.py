"""统一模型库寻址（2026-10-22 定案）。

XSeg / XSegLite 这类共享权重只存一份，各工具按固定顺序解析，不再在每个
身份模型夹里各放一份（也不再依赖 junction 重定向）：

    1. 显式参数（--xseg / --model-file），调用方自己给
    2. 环境变量 DFL_XSEG_DIR（指向统一库根，可含 <kind>/ 子目录）
    3. <repo>/workspace/model/<kind>/<file>   （旧的身份夹布局，存在就先认）
    4. 统一库 <素材模型库>\\模型\\工作区\\Shenbian\\_shared\\Models\\<kind>\\<file>

统一库根可用 DFL_XSEG_DIR 覆盖；换盘/换布局只改这一个环境变量。
"""
from __future__ import annotations

import os
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_STORE = Path(os.environ.get("DFL_XSEG_STORE") or r"<模型库>\Shenbian\_shared\Models")
FILES = {"XSeg": ("XSeg.onnx",), "XSegLite": ("xseglite.onnx",)}


def store_root() -> Path:
    return Path(os.environ.get("DFL_XSEG_DIR") or DEFAULT_STORE)


def candidates(kind: str = "XSeg") -> list[Path]:
    names = FILES.get(kind, (f"{kind}.onnx",))
    out: list[Path] = []
    env = os.environ.get("DFL_XSEG_DIR")
    if env:
        root = Path(env)
        out += [root / kind / n for n in names]
        out += [root / n for n in names]
    out += [REPO / "workspace" / "model" / kind / n for n in names]
    out += [store_root() / kind / n for n in names]
    return out


def resolve(kind: str = "XSeg"):
    """返回第一个存在的权重路径；都没有返回 None。"""
    for p in candidates(kind):
        if p.is_file():
            return p
    return None


def require(kind: str = "XSeg") -> Path:
    p = resolve(kind)
    if p is None:
        raise FileNotFoundError(
            f"找不到 {kind} 模型。已查: " + ", ".join(str(c) for c in candidates(kind))
            + f"\n可用环境变量 DFL_XSEG_DIR 覆盖统一库根（当前 {store_root()}）。"
        )
    return p
