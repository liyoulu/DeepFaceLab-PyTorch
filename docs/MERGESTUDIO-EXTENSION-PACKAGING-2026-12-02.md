# MergeStudio 扩展件：打包与分发

本文面向开发者，说明如何把 MergeStudio 作为**深变（DFL-PyTorch）的扩展件**打包分发给只装了深变主程序的用户。

首版核对基线：`bigshift` @ 2026-12-02。这是打包与集成说明，不是功能验收报告。

## 为什么是扩展件而不是独立包

MergeStudio 运行时依赖深变主程序已有的组件，自己不带运行时：

| 依赖 | 用途 | 体积（参考） |
| --- | --- | --- |
| `python\` | Python 3.12 + torch 2.11 + fastapi/uvicorn/cv2/onnxruntime | 数 GB |
| `modelhub\` | 检测器/标记器/特征模型的 onnx | 1.4 GB（33 个） |
| `ffmpeg\` | 解码、编码、探帧 | ~100 MB |
| `core\` `facelib\` `DFLIMG\` `models\` `samplelib\` | 对齐、遮罩、几何、样本加载 | ~8 MB |
| `localization\` | `core.imagelib` 的文本渲染依赖 | 24 KB |
| `workspace\model\` | 用户模型库 | 视用户而定 |

因此扩展件只发 MergeStudio 自己的代码（约 2.4 MB 源码 → 0.8 MB zip），装到深变根目录后复用上述全部组件。好处是：不重复几 GB 运行时、不会出现两份版本互相打架、torch 版本天然与训练侧一致。

## 路径约定

MergeStudio 内部的路径解析分两类，打包时必须理解这个区别：

**用户数据**（落在 MergeStudio 自己目录下，随扩展件重建）：

```python
Path(__file__).resolve().parents[1] / 'workspace' / ...
# 例：project_document.py 的 projects/、library_directories.py 的配置、preview_cache
```

**共享资源**（向上找深变根目录，复用主程序）：

```python
Path(__file__).resolve().parents[2] / 'workspace' / 'model' / ...   # 模型库
Path(__file__).resolve().parents[2] / 'ffmpeg' / 'ffmpeg.exe'       # ffmpeg
Path(__file__).resolve().parents[2] / 'modelhub' / ...              # onnx 模型
```

所以**扩展件必须解压到深变根目录的下一层**（与 `main.py` 同级），否则 `parents[2]` 指错位置，模型和 ffmpeg 全找不到。安装脚本会校验这一点。

## 打包

```powershell
# 工作目录：深变根目录
.\python\python.exe tools\package_mergestudio_ext.py

# 自定义输出目录
.\python\python.exe tools\package_mergestudio_ext.py --out D:\temp
```

产物 `dist/MergeStudio-ext-<YYYYMMDD>.zip`：

```
MergeStudio-ext-<date>.zip
├── MergeStudio/     纯净代码
├── 安装.bat         安装脚本（检查组件 / 依赖 / 建 workspace / 清字节码）
└── 说明.txt         用户侧说明
```

脚本会打印兄弟依赖检查结果；缺任何一个（`core/facelib/DFLIMG/models/samplelib/xlib/modelhub/localization/ffmpeg`）都会明确列出。

### 排除规则

[`package_mergestudio_ext.py`](../tools/package_mergestudio_ext.py) 的 `should_skip()` 按**路径任意一级**匹配，排除：

| 规则 | 原因 |
| --- | --- |
| `workspace/` | 用户运行期数据（项目、预览缓存、日志、历史成片），不能进包 |
| `tests/real/` | 184 MB 真实测试素材（`.gitignore` 已挡，但目录仍在盘上） |
| `__pycache__/`、`*.pyc` | 字节码 |
| `*.bak-*`、`*.bak_*` | 历史备份文件（`api/`、`ui/` 下有一批） |
| `*.log`、`*.part` | 运行期日志与半截文件 |

⚠️ 改这条规则时注意：**只匹配文件名会漏**——`workspace/` 下的文件自身名字不含 "workspace"，必须查 `p.parts` 里的任意一级目录。首版就踩过这个坑（打包时撞上被占用的 mp4 抛 `PermissionError`）。

## 安装脚本做什么

[`安装.bat`](../tools/package_mergestudio_ext.py) 内嵌在打包脚本里（`INSTALL_BAT` 常量），依次：

1. **定位根目录**：脚本所在目录；若脚本在子目录里则回退到上一级。校验 `MergeStudio/__main__.py` 存在。
2. **校验深变组件**：九个兄弟包逐个存在，缺一个就报「你解压错地方了」并退出。
3. **校验 ffmpeg**：只警告不中断（没有它预览/导出会失败，但界面能开）。
4. **校验 Python 依赖**：`import fastapi,uvicorn,onnxruntime,cv2,torch,numpy`；失败时回落 `pip install -r MergeStudio/requirements.txt`。
5. **建 workspace**：不存在则建 `workspace\` 与 `workspace\projects\`；已存在则保留（不覆盖用户数据）。
6. **清旧字节码**：递归删 `__pycache__`，避免升级后跑旧代码（详见下方「已知陷阱」）。

## 集成点：WebUI 可选依赖

MergeStudio 的侧边栏会通过 `WebUI` 包做服务发现与跨界面跳转：

- [`api/server.py`](../MergeStudio/api/server.py) 的 `/api/ui-status`、`/api/ui-launch/<key>`
- [`__main__.py`](../MergeStudio/__main__.py) 启动时注册到 `service_registry`

在完整深变环境里这些都能用。但**精简部署或单独启动**时可能没有 `WebUI`，早期版本会直接 500，导致侧边栏整块失效。现已改为优雅降级：

```python
@app.get('/api/ui-status')
def ui_status(request):
    try:
        from WebUI import service_launcher
    except Exception:
        return JSONResponse({'ok': True, 'services': {}, 'degraded': 'no-WebUI'})
    ...
```

`/api/ui-launch` 同样处理。降级只影响「跳到别的界面」这个便利功能，合成主流程不受影响。

## 已知陷阱

**旧的字节码会让新代码不生效。** Python 判断 `.pyc` 是否有效看「源文件 mtime + size」，用 `shutil.copy2` 部署会保留 mtime，新旧版本 mtime 相同时会继续跑旧字节码。表现是「版本号是新的、某个模块行为还是旧的」。安装脚本第 6 步就是为此存在；手工部署时务必一并删掉 `__pycache__`。

**`_check_port()` 在非中文代码页下会崩。** `MergeStudio/__main__.py` 通过解析 `netstat -ano` 文本找占用端口的进程，若控制台代码页不是 UTF-8/GBK，`subprocess` 解码会抛 `UnicodeDecodeError`。这只影响「端口被占用时自动清理」这条便利路径，不影响正常启动（端口空闲时不走这段）。

**测试目录体积来自 `tests/real/`。** 打包后 `MergeStudio/tests/` 里保留了 78 个测试源文件（0.61 MB），但 `tests/real/` 的 184 MB 素材被排除。给用户发的包不需要跑测试；如果要做发布前回归，在自己的开发副本里跑。

## 发布前自检清单

```powershell
# 1. 打包
.\python\python.exe tools\package_mergestudio_ext.py

# 2. 检查包内容（不应出现 workspace / .bak / real）
.\python\python.exe -c "import zipfile; n=zipfile.ZipFile('dist/MergeStudio-ext-<date>.zip').namelist(); print(len(n)); print([x for x in n if '/workspace/' in x or '.bak' in x or '/real/' in x])"

# 3. 干净目录实测（解压 + 拷兄弟依赖 + 起服务）
#    至少验证 GET / 、/api/models、/api/ui-status 都是 200
```

实测过的环境（2026-12-02，`bigshift`）：

| 环境 | `/` | `/api/ui-status` | `/api/models` |
| --- | --- | --- | --- |
| 完整深变（含 WebUI） | 200 | 200 | 200 |
| 精简（无 WebUI） | 200 | 200（degraded） | 200 |

XSeg / XSegLite 在该次实测中正常加载，路由注册 22 条。
