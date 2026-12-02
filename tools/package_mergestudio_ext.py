"""打包 MergeStudio 扩展件（供深变用户安装）。

产物：dist/MergeStudio-ext-<日期>.zip
  含 MergeStudio/（纯净代码，无 workspace/无测试素材/无 .bak）
  + 安装.bat + 说明.txt

为什么是扩展件而不是独立包：深变（DFL-PyTorch）用户本来就有
Python 3.12 + torch + modelhub + ffmpeg + 模型库，MergeStudio 复用它们，
所以只需发自己那 6MB 代码。

用法：
    ./python/python.exe tools/build_mergestudio_ext.py
    ./python/python.exe tools/build_mergestudio_ext.py --out D:\\temp
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
import tempfile
import zipfile
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SRC = REPO / "MergeStudio"

# 深变根目录里 MergeStudio 依赖的兄弟包/模块。
# 正常安装时用户已有这些（不加进 zip，避免和主程序打架）；
# 这里列出来是为了：①依赖扫描时认得它们 ②说明文档写清前置条件。
SIBLING_DEPS = [
    "core", "facelib", "DFLIMG", "models", "samplelib", "xlib", "modelhub",
    "localization", "ffmpeg",
]

# 不打包的东西：运行期数据、测试真实素材、备份、缓存
EXCLUDE_DIR_NAMES = {
    "workspace",          # 用户数据（模型/项目/预览缓存），安装时自动建空目录
    "__pycache__",
    "real",               # MergeStudio/tests/real 是 184MB 真实素材（gitignore 已挡）
    ".git",
    "node_modules",
}
EXCLUDE_SUFFIXES = (".pyc", ".pyo")
EXCLUDE_PATTERNS = (
    re.compile(r"\.bak([-_.].*)?$"),     # 一切 .bak-xxx / .bak_xxx
    re.compile(r"\.log$"),
    re.compile(r"\.part$"),
)

INSTALL_BAT = r"""@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul
title MergeStudio 扩展件安装

echo ============================================
echo   MergeStudio 扩展件 - 安装
echo ============================================
echo.

REM ---- 定位深变根目录：本脚本所在目录（zip 解到哪就装到哪）----
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"

REM 如果脚本在 MergeStudio-ext 子目录里，则根目录是它的上一级
if exist "%ROOT%\MergeStudio\__main__.py" goto :root_ok
if exist "%ROOT%\..\MergeStudio\__main__.py" (
    pushd "%ROOT%\.."
    set "ROOT=%CD%"
    popd
    goto :root_ok
)
echo [X] 找不到 MergeStudio 目录。
echo     请把本脚本和 MergeStudio 目录一起解压到深变根目录（含 main.py 的那层）。
pause
exit /b 1

:root_ok
echo [i] 深变根目录：%ROOT%
echo.

REM ---- 1. 检查深变 Python ----
if not exist "%ROOT%\python\python.exe" (
    echo [X] 没找到 %ROOT%\python\python.exe
    echo     这不像深变（DFL-PyTorch）的根目录。请确认解压位置。
    pause
    exit /b 1
)
echo [OK] 找到深变 Python

REM ---- 2. 检查 MergeStudio 依赖的深变组件 ----
echo [i] 检查深变组件...
set "MISSING="
for %%D in (core facelib DFLIMG models samplelib xlib modelhub localization) do (
    if not exist "%ROOT%\%%D" set "MISSING=!MISSING! %%D"
)
if not "!MISSING!"=="" (
    echo [X] 缺少深变组件:!MISSING!
    echo     MergeStudio 是深变的扩展件，必须装在完整深变根目录下。
    echo     请先安装深变主程序，或确认解压位置正确。
    pause
    exit /b 1
)
if exist "%ROOT%\ffmpeg\ffmpeg.exe" (
    echo [OK] ffmpeg 存在
) else (
    echo [!] 警告：没找到 ffmpeg\ffmpeg.exe，导出/预览会失败
)
echo [OK] 深变组件齐全

REM ---- 3. 检查 Python 依赖 ----
"%ROOT%\python\python.exe" -c "import fastapi,uvicorn,onnxruntime,cv2,torch,numpy" 2>nul
if errorlevel 1 (
    echo [!] 依赖缺失，尝试用 requirements.txt 安装...
    "%ROOT%\python\python.exe" -m pip install -r "%ROOT%\MergeStudio\requirements.txt"
)
echo [OK] Python 依赖检查通过

REM ---- 4. 建运行期 workspace ----
if not exist "%ROOT%\MergeStudio\workspace" (
    mkdir "%ROOT%\MergeStudio\workspace" 2>nul
    mkdir "%ROOT%\MergeStudio\workspace\projects" 2>nul
    echo [OK] 已创建 MergeStudio\workspace
) else (
    echo [OK] workspace 已存在（保留原有数据）
)

REM ---- 5. 清理旧字节码 ----
if exist "%ROOT%\MergeStudio\__pycache__" rmdir /s /q "%ROOT%\MergeStudio\__pycache__" 2>nul
for /d /r "%ROOT%\MergeStudio" %%d in (__pycache__) do @if exist "%%d" rmdir /s /q "%%d" 2>nul
echo [OK] 已清旧字节码

echo.
echo ============================================
echo   安装完成
echo ============================================
echo.
echo 启动方式：
echo   1) 双击 深变入口.bat  ^>  点「换脸」卡片
echo   2) 或直接运行： python -m MergeStudio
echo      然后在浏览器打开 http://127.0.0.1:8002/
echo.
echo 前置条件（缺了一个都换不了脸）：
echo   - 一个已导出的 .dfm 模型（训练页导出，或复用已有）
echo   - 原片视频
echo.
echo 详细流程：启动后点右上角「重新开始新手引导」
echo.
pause
"""

README_TXT = """MergeStudio 扩展件
==================

这是什么
--------
深度换脸合成工具（DeepFaceLab 生态的合成前端），作为深变（DFL-PyTorch）的
扩展件发布。需要配合深变主程序使用，不自带运行时。

安装
----
1. 把整个压缩包解压到深变根目录（含 main.py、python\ 的那一层）
2. 双击「安装.bat」
3. 看到「安装完成」即成功

启动
----
· 双击 深变入口.bat > 点「换脸」卡片
· 或命令行：python -m MergeStudio（浏览器自动打开 8002 端口）

前置条件
--------
· 深变主程序（F:\DFL-PyTorch 或你的安装位置），本扩展件复用它的：
  python\ (含 torch)、core\、facelib\、DFLIMG\、models\、samplelib\、
  xlib\、modelhub\、localization\、ffmpeg\
· 一个已导出的 .dfm 模型
· 原片视频
· 模型库路径：默认读 <深变根>\workspace\model\

首次使用
--------
启动后会有 6 步新手引导：导入视频 > 指定要换的人 > 补充参考脸 >
检查人物分析 > 检查设置并导出。随时可点右上角「重新开始新手引导」。

常见问题
--------
Q: 提示「先选一个模型」？
A: 合成只认 .dfm。去训练页导出，或确认 workspace\model\ 下已有 dfm。

Q: 预览能换、导出没变化？
A: 检查导出设置里的人物是否绑定模型；导出检查有提示项时先按提示审阅。

Q: 很多人脸来回跳 / 换错人？
A: 在预览里暂停到该人物清楚露面的画面，点人物框指定模型；
   侧脸漏认时给人物卡片补参考脸。

Q: 导出很慢？
A: 导出设置的 workers 别留空（12GB 卡填 2）；检测跑在 CPU 上会慢 6~9 倍，
   看日志里「检测」那一行确认走的是不是 GPU。

卸载
----
删除 MergeStudio 目录即可。你的项目数据都在 MergeStudio\workspace\ 里，
如需保留请先备份。
"""


def should_skip(p: Path) -> bool:
    # 任意一级父目录命中排除名单就跳过（workspace/ 下的文件同样要挡）
    if any(part in EXCLUDE_DIR_NAMES for part in p.parts):
        return True
    if p.name in EXCLUDE_DIR_NAMES:
        return True
    if p.suffix.lower() in EXCLUDE_SUFFIXES:
        return True
    for pat in EXCLUDE_PATTERNS:
        if pat.search(p.name):
            return True
    return False


def build(out_dir: Path) -> Path:
    if not SRC.is_dir():
        raise SystemExit(f"找不到 {SRC}")

    stamp = date.today().strftime("%Y%m%d")
    out_dir.mkdir(parents=True, exist_ok=True)
    zip_path = out_dir / f"MergeStudio-ext-{stamp}.zip"

    files = 0
    total = 0
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for p in sorted(SRC.rglob("*")):
            if p.is_dir() or should_skip(p):
                continue
            rel = p.relative_to(REPO).as_posix()
            zf.write(p, rel)
            files += 1
            total += p.stat().st_size

        # 安装脚本 + 说明（放 zip 根，和 MergeStudio/ 同级）
        zf.writestr("安装.bat", INSTALL_BAT.replace("\n", "\r\n").encode("utf-8"))
        zf.writestr("说明.txt", README_TXT.replace("\n", "\r\n").encode("utf-8"))

    return zip_path, files, total


def check_siblings() -> list[str]:
    """检查 MergeStudio 依赖的兄弟包是否齐全（缺了用户装上也跑不起来）。"""
    missing = []
    for name in SIBLING_DEPS:
        p = REPO / name
        if not p.exists():
            missing.append(name)
    return missing


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(REPO / "dist"))
    args = ap.parse_args()

    zip_path, files, total = build(Path(args.out))
    size_mb = zip_path.stat().st_size / 1024 / 1024
    print(f"[OK] {zip_path}")
    print(f"     {files} 个源文件（原始 {total/1024/1024:.1f} MB）-> 压缩后 {size_mb:.1f} MB")
    print(f"     含：MergeStudio/ + 安装.bat + 说明.txt")

    missing = check_siblings()
    if missing:
        print(f"\n[!] 打包环境缺这些兄弟依赖（用户侧必须已有）：{', '.join(missing)}")
    else:
        print(f"\n[OK] 兄弟依赖齐全：{', '.join(SIBLING_DEPS)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
