# -*- coding: utf-8 -*-
"""log_gc.py — 深变日志 / 缓存清理（默认 dry-run；真删走回收站；每次写审计）

为什么有它：日志散在 4 处、命名 19 种前缀、没有保留策略；`logs\\` 里还混进过 100MB 素材图。
本工具只做三件事：按组保留最近 N 个、按天数清旧、把非日志文件从 logs 里捞出来。

用法：
  python tools\\log_gc.py                       # 只看（默认 dry-run）
  python tools\\log_gc.py --apply               # 真删（回收站 + 写审计）
  python tools\\log_gc.py --cache 7 --temp      # 连预览缓存 / 临时帧一起看
  python tools\\log_gc.py --tidy                # 报告 logs 根目录里的非日志文件
  python tools\\log_gc.py --tidy-apply          # 把它们搬到 _archive\\evidence\\logs_tidy\\
  python tools\\log_gc.py --keep 20 --days 30   # 改保留策略

白名单（永不删）：workspace\\train_log.jsonl、last_config.json、.merge_auto.json、
workspace\\model\\**、_archive\\**、logs\\report\\**、以及任何 .pth/.dfm/.dat/.onnx/.npy，
还有 logs 下的非 .log/.err/.txt 文件（素材/证据图不归清理管，走 --tidy 搬走）。
"""
import argparse
import ctypes
import os
import shutil
import sys
import time
from collections import defaultdict
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOGS = ROOT / "logs"
REPORT = LOGS / "report"
GC_DIR = LOGS / "gc"
CACHE = ROOT / "MergeStudio" / "workspace" / "preview_cache"
EVIDENCE = ROOT / "_archive" / "evidence" / "logs_tidy"

LOG_EXT = {".log", ".err", ".txt"}
PROTECTED_NAMES = {"train_log.jsonl", "last_config.json", ".merge_auto.json"}
PROTECTED_SUFFIX = {".pth", ".dfm", ".dat", ".onnx", ".npy", ".engine", ".jsonl"}


# ------------------------------------------------------------------ 回收站
class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
        ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
        ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", wintypes.LPVOID), ("lpszProgressTitle", wintypes.LPCWSTR),
    ]


def recycle(paths):
    """批量送回收站。返回 (成功数, 失败数)。"""
    if not paths:
        return 0, 0
    FO_DELETE = 3
    flags = 0x0004 | 0x0010 | 0x0040 | 0x0400   # SILENT|NOCONFIRMATION|ALLOWUNDO|NOERRORUI
    ok = fail = 0
    for i in range(0, len(paths), 200):          # 分块，避免超长路径串
        chunk = [str(p) for p in paths[i:i + 200]]
        src = "\0".join(chunk) + "\0\0"
        op = _SHFILEOPSTRUCTW(None, FO_DELETE, src, None, flags, False, None, None)
        res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        if res == 0 and not op.fAnyOperationsAborted:
            ok += len(chunk)
        else:                                     # 逐条重试，拿到具体失败项
            for p in chunk:
                one = _SHFILEOPSTRUCTW(None, FO_DELETE, p + "\0\0", None, flags, False, None, None)
                r = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(one))
                if r == 0 and not one.fAnyOperationsAborted:
                    ok += 1
                else:
                    fail += 1
                    print(f"  [FAIL] {p}  (SHFileOperation={r})")
    return ok, fail


# ------------------------------------------------------------------ 白名单
def protected(p: Path) -> bool:
    try:
        rp = p.resolve()
    except Exception:
        rp = p
    if p.name in PROTECTED_NAMES or p.suffix.lower() in PROTECTED_SUFFIX:
        return True
    for keep in (ROOT / "workspace" / "model", ROOT / "_archive", REPORT):
        try:
            rp.relative_to(keep)
            return True
        except Exception:
            pass
    return False


# ------------------------------------------------------------------ 采集
def mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def age_days(p: Path) -> float:
    return (time.time() - mtime(p)) / 86400.0


def plan_logs(keep, days, verbose):
    """logs\\*.log 按前缀分组：组内保留最近 keep 个，且只删超过 days 天的。"""
    plan = []
    if not LOGS.is_dir():
        return plan
    groups = defaultdict(list)
    for p in LOGS.iterdir():
        if not p.is_file() or p.suffix.lower() not in LOG_EXT:
            continue
        key = p.name.split("_")[0].split(".")[0] or p.name
        groups[key].append(p)
    for key, files in sorted(groups.items()):
        files.sort(key=mtime, reverse=True)
        for rank, p in enumerate(files):
            if rank < keep or age_days(p) <= days:
                continue
            plan.append((p, f"logs/{key}: 组内第 {rank + 1} 个，{age_days(p):.1f} 天前"))
    if verbose:
        for key, files in sorted(groups.items()):
            print(f"    {key:<18} {len(files):>3} 个")
    return plan


def plan_reports(days):
    plan = []
    if REPORT.is_dir():
        for p in REPORT.iterdir():
            if p.is_file() and age_days(p) > days and not protected(p):
                plan.append((p, f"report: {age_days(p):.1f} 天前"))
    return plan


def plan_cache(days):
    plan = []
    if not CACHE.is_dir():
        return plan
    for p in CACHE.rglob("*"):
        if p.is_file() and age_days(p) > days and not protected(p):
            plan.append((p, f"preview_cache: {age_days(p):.1f} 天前"))
    return plan


def plan_temp(hours):
    plan = []
    tmp = Path(os.environ.get("TEMP") or os.environ.get("TMP") or ".")
    if not tmp.is_dir():
        return plan
    for p in tmp.glob("video_pipeline*"):
        if p.is_dir():
            newest = max((mtime(x) for x in p.rglob("*") if x.is_file()), default=mtime(p))
            if (time.time() - newest) / 3600.0 > hours:
                plan.append((p, f"temp: {p.name}，{(time.time() - newest) / 3600.0:.1f} 小时没动"))
        elif p.is_file() and (time.time() - mtime(p)) / 3600.0 > hours:
            plan.append((p, f"temp: {p.name}"))
    return plan


def stray_in_logs():
    """logs 根目录下不是日志的文件（素材/证据图）。"""
    out = []
    if LOGS.is_dir():
        for p in LOGS.iterdir():
            if p.is_file() and p.suffix.lower() not in LOG_EXT:
                out.append(p)
    return out


# ------------------------------------------------------------------ 输出 / 执行
def size_of(paths):
    total = 0
    for p in paths:
        try:
            if p.is_dir():
                total += sum(x.stat().st_size for x in p.rglob("*") if x.is_file())
            else:
                total += p.stat().st_size
        except OSError:
            pass
    return total


def show(title, plan, apply):
    if not plan:
        print(f"  {title}: 无需清理")
        return 0, 0
    total = size_of([p for p, _ in plan])
    print(f"  {title}: {len(plan)} 项 / {total / 1024 / 1024:.1f} MB")
    for p, why in plan[:12]:
        print(f"     - {p.name}   ({why})")
    if len(plan) > 12:
        print(f"     … 另外 {len(plan) - 12} 项")
    if not apply:
        return 0, 0
    ok, fail = recycle([p for p, _ in plan])
    print(f"     → 送回收站 {ok} 项，失败 {fail} 项")
    return ok, fail


def main():
    ap = argparse.ArgumentParser(description="深变日志/缓存清理（默认只看不动）")
    ap.add_argument("--apply", action="store_true", help="真删（走回收站并写审计）")
    ap.add_argument("--keep", type=int, default=10, help="logs 每组保留最近 N 个（默认 10）")
    ap.add_argument("--days", type=float, default=14, help="logs 保留天数（默认 14）")
    ap.add_argument("--cache", type=float, nargs="?", const=7, default=None,
                    help="同时清 preview_cache（可选保留天数，默认 7）")
    ap.add_argument("--temp", action="store_true", help="清 %%TEMP%%\\video_pipeline*（默认 24h 以上）")
    ap.add_argument("--report-days", type=float, default=30, help="logs/report 保留天数（默认 30）")
    ap.add_argument("--tidy", action="store_true", help="报告 logs 根目录里的非日志文件")
    ap.add_argument("--tidy-apply", action="store_true", help="把它们搬到 _archive\\evidence\\logs_tidy\\")
    ap.add_argument("--verbose", action="store_true", help="打印分组明细")
    args = ap.parse_args()

    print(f"=== log_gc {'【真删】' if args.apply else '【dry-run，只看不动】'} ===")
    print(f"根目录: {ROOT}")

    plans = []
    plans.append(("logs 旧日志", plan_logs(args.keep, args.days, args.verbose)))
    plans.append((f"logs/report（>{args.report_days:g} 天）", plan_reports(args.report_days)))
    if args.cache is not None:
        plans.append((f"preview_cache（>{args.cache:g} 天）", plan_cache(args.cache)))
    if args.temp:
        plans.append(("TEMP 视频帧（>24h）", plan_temp(24)))

    stray = stray_in_logs()
    if stray and (args.tidy or args.tidy_apply):
        total = size_of(stray)
        print(f"  logs 根目录非日志文件: {len(stray)} 个 / {total / 1024 / 1024:.1f} MB")
        for p in stray[:10]:
            print(f"     · {p.name}")
        if len(stray) > 10:
            print(f"     … 另外 {len(stray) - 10} 个")
        if args.tidy_apply:
            EVIDENCE.mkdir(parents=True, exist_ok=True)
            moved = 0
            for p in stray:
                dst = EVIDENCE / p.name
                if dst.exists():
                    dst = EVIDENCE / f"{p.stem}_{time.strftime('%Y%m%d')}{p.suffix}"
                try:
                    shutil.move(str(p), str(dst))
                    moved += 1
                except Exception as e:
                    print(f"     [FAIL] {p.name}: {e}")
            print(f"     → 搬到 {EVIDENCE}：{moved} 个")
    elif stray:
        print(f"  logs 根目录还有 {len(stray)} 个非日志文件（{size_of(stray) / 1024 / 1024:.1f} MB），"
              f"加 --tidy 查看 / --tidy-apply 搬走")

    ok_sum = fail_sum = 0
    for title, plan in plans:
        ok, fail = show(title, plan, args.apply)
        ok_sum += ok
        fail_sum += fail

    if args.apply:
        GC_DIR.mkdir(parents=True, exist_ok=True)
        rec = GC_DIR / f"gc_{time.strftime('%Y%m%d-%H%M%S')}.log"
        with rec.open("w", encoding="utf-8") as f:
            f.write(f"# log_gc {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write(f"# keep={args.keep} days={args.days} cache={args.cache} temp={args.temp}\n")
            for title, plan in plans:
                for p, why in plan:
                    f.write(f"{p}\t{why}\n")
            f.write(f"# recycled={ok_sum} failed={fail_sum}\n")
        print(f"\n审计: {rec}")
        print(f"合计: 回收站 {ok_sum} 项，失败 {fail_sum} 项")
        return 0 if fail_sum == 0 else 1
    print("\n（dry-run 结束；确认无误加 --apply 执行）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
