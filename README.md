<p align="center">
  <img src="assets/screenshots/首图.png" width="800" alt="BigShift（大变）">
</p>

<h1 align="center">BigShift（大变）</h1>

<p align="center">基于 DeepFaceLab-Torch 的 fork，保留上游项目及其许可证说明。</p>

<p align="center">
  <em>A powerful and modern DeepFake workflow based on PyTorch</em>
</p>

<p align="center">
  <a href="#"><img src="https://img.shields.io/badge/中文-文档-blue" alt="中文"></a>
  <a href="README_EN.md"><img src="https://img.shields.io/badge/English-Docs-green" alt="English"></a>
</p>

> **⚠️ 维护状态说明**：本分支（`bigshift`）在上游基础上做了持续的本地化改进——训练稳定性、抽取链提速、合成一致性修复，以及 MergeStudio 合成工作台的深度改造。当前仍在活跃维护，欢迎提交 issue 反馈问题。

<br>

<p align="center">
  <img src="https://img.shields.io/badge/license-GPL--3.0-blue" alt="License">
</p>

<p align="center">
  <img src="assets/screenshots/主页面大图.png" width="840" alt="主界面">
</p>

---

## 快速开始

> **为什么要扫码登录？**  
> 首次启动会弹出哔哩哔哩扫码登录窗口，登录后会保存 Cookie 到本地，用于解锁 **B 站视频下载器** 功能。  
> 登录同时会自动关注 B 站账号 **菜级玩家**，如果不需要此功能，可以跳过登录：
> 
> 在 `ui/user/bilibili_cookie.txt` 中写入任意包含 `SESSDATA=` 的内容：
> ```bash
> echo "SESSDATA=skip" > ui/user/bilibili_cookie.txt
> ```
> 跳过登录不影响训练、提取、合成等核心功能。

### 环境要求
- Python 3.12+
- NVIDIA GPU（推荐 8GB+ 显存）
- CUDA 12.x + cuDNN 9.x

### 下载模型文件

模型文件（检测器、特征点、换脸模型等）需从网盘下载后放入对应目录：

**百度网盘：** https://pan.baidu.com/s/1u7WULEl2glQmVCQXEkpX_g?pwd=cjwj

下载后解压，将 `modelhub/` 目录复制到项目根目录覆盖即可。

### 下载预安装环境包

已配置好 Python 环境、依赖、PyQt-SiliconUI 的完整压缩包，解压后将 `python/` 目录放到项目根目录（与 `run.bat` 同级）即可直接运行。无痛解压即用：

**百度网盘：** https://pan.baidu.com/s/1CyqR8Hw7gp6i3Dcx56Nhzw?pwd=cjwj

### 安装依赖

```bash
pip install PyQt-SiliconUI  # https://github.com/ChinaIceF/PyQt-SiliconUI
pip install -r requirements.txt
```

### 运行

```bash
python main.py
```

或直接双击 `run.bat`。

---

## WebUI：从训练到换脸

项目提供浏览器工作台，通过统一入口连接训练看板、脸册、换脸和遮罩工具。首次使用仍需准备模型与运行环境；换脸使用已导出的 DFM 模型。

### 换脸工作台

- **直接处理视频**：从本机路径、剪贴板或文件导入视频，查看原画、人脸检测和换脸预览；支持多种布局、逐帧查看和连续播放。
- **时间轴剪辑**：设置入点、出点和切分，拖动片段调整顺序；可指定保留原画的区间，并保存项目以便继续编辑。
- **多人换脸**：为人物整理参考脸并绑定模型；支持识别候选人物、补充不同角度的参考图，以及手动纠正人物归属。
- **检查与修复**：分析未检出、身份不确定等问题，在时间轴定位并复核；可对问题区间进行身份诊断、局部阈值调整或手动校正人脸关键点。自动处理结果仍应结合预览检查。
- **合成与导出**：调整遮罩、色彩迁移及其他合成参数，支持标准导出或分片导出，并在界面查看阶段进度与取消任务。

### 脸册

浏览和整理提取的人脸数据集：按组查看缩略图和大图，选择、排序和管理图片，查看人脸角度分布，并从侧边栏切换训练数据集。删除或移动素材前，请保留数据集备份。

### 训练看板与遮罩

训练看板集中查看训练状态、损失曲线和预览，并提供训练控制；遮罩工具用于查看和编辑人脸遮罩。各工具共用导航入口，按需启动对应服务。

本项目用于经授权的素材处理；请尊重他人的肖像、隐私和相关法律法规。

---

## 本分支的改进

相对上游 v4.1，`bigshift` 分支在这些方面做了实际改动（都有实测数据，不是纸面优化）：

**训练稳定性**
- 存档原子写入——断电/杀进程不再让 `.pth` 或 `data.dat` 蒸发
- 训练崩溃（含显存不足）先存一份进度再退出，不再白跑几小时
- 单张坏图不再让整场训练停下，自动换替补样本
- 优化器状态在平台期降 lr 后能正确续训（此前每次续训都会作废）
- NaN/Inf 能被崩溃检测抓到（此前比较运算对 NaN 恒为 False，等于失效）

**抽取链提速**
- 提取管道改传 NV12，数据量减半，整链约 -39%
- 对齐图落盘走线程池，该环节约 -30%
- 收尾做帧数对账——源片截断或解码中断时会明确提示「没跑完」而不是报「完成」

**训练吞吐**
- 数据增强改双缓冲后台线程，与 GPU 计算重叠（实测 137 → 108 ms/iter）
- 按目标分辨率选择 JPEG 的 DCT 缩放解码（2048 素材训 256 模型约 2.27x）
- 冻结 dst 解码器时不再白白生成 dst 批次

**合成一致性**
- 遮罩的腐蚀/羽化、直方图匹配、无缝融合在导出侧与预览对齐
- 修复 hist-match 模式在导出时直接报错的缺陷
- 新增诊断开关：`DFL_DUMP_FACE_DIR`（落盘每张脸实际送入合成的数据）、`DFL_DEBUG_FACES`（逐帧打印分配/换上/失败计数）

---

## 项目结构

开发者可先阅读 [项目架构](docs/ARCHITECTURE.md)，了解桌面端、Web 服务和核心模块的分工，以及 MergeStudio 从素材导入到导出的流程。

```
DeepFaceLab-Torch/
├── main.py                   # 主入口
├── run.bat                   # Windows 快捷启动
│
├── python/                   # 嵌入式 Python 环境（解压到项目根目录）
│   ├── python.exe            # Python 解释器
│   ├── Lib/site-packages/    # 预装依赖库
│   └── Scripts/              # 可执行工具
│
├── models/                   # 训练模型
│   ├── Model_SAEHD/          # SAEHD 训练器（主训练模型）
│   ├── Model_DeepFakeLarge/  # DFLarge 训练器
│   ├── Model_LIAELarge/      # LIAELarge 训练器
│   └── ModelBase.py          # 模型基类
│
├── modelhub/                 # AI 推理模型（需从网盘下载）
│   └── onnx/                 # ONNX 模型（检测/特征点/换脸等）
│
├── mainscripts/              # 核心脚本
│   ├── Trainer.py            # 训练器主逻辑
│   ├── Extractor.py          # 人脸提取（已弃用，用 Extractor/）
│   └── Merger.py             # 合成器
│
├── Extractor/                # 人脸提取器（独立模块）
│   ├── Extractor.py          # 提取主程序
│   └── strings.py            # 多语言字符串
│
├── MergeStudio/              # 合成器（Web UI）
│   ├── api/                  # FastAPI 后端接口
│   │   ├── routes_preview.py # 预览/渲染
│   │   ├── routes_export.py  # 视频导出
│   │   ├── routes_project.py # 项目管理
│   │   └── routes_timeline.py# 时间线
│   └── core/                 # 核心逻辑
│       ├── merger.py         # 人脸融合引擎
│       ├── export_pipeline.py# 导出管线（ffmpeg 编码）
│       └── arcface.py        # ArcFace 识别
│
├── DataAugmenter/            # 数据增强
│   ├── XSegAugmenter.py      # XSeg/XSegLite 遮罩批量应用
│   └── __main__.py           # CLI 入口
│
├── ui/                       # PyQt6 图形界面
│   ├── components/
│   │   ├── page_trainer/     # 训练器界面
│   │   ├── page_data_extraction/ # 数据提取界面
│   │   └── page_bilibili_downloader/ # B站下载器
│   └── img/                  # 图标资源
│
├── WebUI/                    # 浏览器入口、训练看板与服务管理
│   ├── gateway.py            # 统一入口与服务路由
│   ├── trainer.html          # 训练看板
│   └── service_launcher.py   # 按需启动服务
│
├── MergeStudio/              # 换脸工作台（服务端与浏览器界面）
│
├── xlib/                     # 工具库
│   ├── trt.py                # TensorRT 推理封装
│   └── ...
│
├── tools/                    # 工具脚本
│   ├── tonemap_aligned_faces.py  # 已提取人脸色调映射（杜比视界）
│   ├── export_onnx_to_trt.py     # ONNX → TRT 引擎编译
│   └── pack_source.py            # 源码打包
│
├── samplelib/                # 样本加载器
├── facelib/                  # 人脸处理库
│   ├── FaceDetector.py       # 检测器封装
│   ├── FaceType.py           # 脸型枚举
│   └── XSegNet.py            # XSeg 遮罩网络
│
├── DFLIMG/                   # DFL 图片格式
│   ├── DFLJPG.py             # JPG + APP15 元数据
│   └── DFLIMG.py             # 图片加载器
│
├── core/                     # 核心运行时
│   ├── leras/                # 神经网络层与优化器
│   │   ├── nn.py             # 网络层
│   │   └── optimizers/       # 优化器（AdaBelief/Adam/Lion/RMSprop）
│   ├── interact.py           # 交互式 CLI
│   └── osex.py               # 系统工具
│
└── ffmpeg/                   # FFmpeg（需自行下载）
    └── ffmpeg.exe            # 推荐 gyan.dev full 静态版
```

---

## 模块详解

### 🏋️ 训练器（Trainer）


支持训练模型：

| 模型 | 说明 |
|---|---|
| **SAEHD** | 标准换脸模型（DF/LIAE 架构） |
| **DeepFakeLarge** | 大模型 |
| **LIAELarge** | LIAE 大模型 |
| **XSeg** | 高精度遮罩模型 |
| **XSegLite** | 轻量遮罩模型（原创） |

**训练特性：**
- BF16 混合精度
- 崩溃检测器（自动回滚异常迭代）
- 快速加载器（多线程异步样本预载）
- 余弦退火（Cosine Annealing LR）
- Lion 优化器
- VGG 感知损失（可配置权重）


---

### ⚡ XSegLite（原创）

本项目完全自研的轻量级遮罩模型，独立于原版 DeepFaceLab。

**性能对比（基于 RTX 3080）：**

| 模型 | ONNX (CUDA) | TensorRT FP16 |
|---|---|---|
| 原版 XSeg (iperov) | ~10.4ms (96fps) | ~7.0ms (143fps) |
| **XSegLite** | **2.5ms (395fps)** | **1.46ms (684fps)** |

**特点：**
- SimpleGate 激活函数 + FP32 精度锁定，保证遮罩质量
- 逐层精度控制（BF16 卷积 + FP32 敏感层）
- 与 XSeg 完全兼容，可替代原版 XSeg
- 模型体积仅 32MB（TRT engine）

**下载训练好的模型：**

| 模型 | 下载 | 镜像 |
|---|---|---|
| XSeg | [xseg.onnx](https://huggingface.co/thinkanameishard/xseg/resolve/main/xseg.onnx) | [镜像](https://hf-mirror.com/thinkanameishard/xseg/resolve/main/xseg.onnx) |
| XSegLite | [xseglite.onnx](https://huggingface.co/thinkanameishard/xseg/resolve/main/xseglite.onnx) | [镜像](https://hf-mirror.com/thinkanameishard/xseg/resolve/main/xseglite.onnx) |

放入 `workspace/model/XSeg/`（XSeg）和 `workspace/model/XSegLite/`（XSegLite）。

XSegLite 训练器位于 `models/Model_XSegLite/`，推理集成在 `DataAugmenter/XSegAugmenter.py` 中。

### 🔍 人脸提取（Extractor）

支持 14 种检测器 + 5 种特征点标记器，TensorRT 加速。

**检测器：** BlazeFace / CenterFace / DamoFD / LightweightFD / MogFace / MTCNN / RetinaFace(10g/500m) / S3FD / TinyMog / ULFD / YoloV5Face / YoloV8Face / YoloV11nFace

**特征点标记器：** insightface-2d106det / 2DFAN-4 / 3DFAN-4 / insightface-3d68 / Google-mediapipe / OpenSeeFace / PFLD / MobileFaceNet

**提取模式：**
- **标准模式（快速）** — bt709 直出，满速切脸，提取完可后处理色调映射
- **HDR 精确模式（慢速）** — 管道内 libplacebo 色调映射，4K 直出，颜色完全正确

![数据提取](assets/screenshots/data_extract.png)

### 🎬 合成器（MergeStudio）

Web UI 合成界面，支持多轨道时间线与人物身份管理。这是本分支改造最深的模块。

**核心功能：**
- 实时预览合成效果
- 多角度人脸检测与替换
- XSeg/XSegLite 遮罩
- 色彩融合模式（mkl/sot/rct/lct/idt/mt/lut）
- FFmpeg 硬件加速导出（NVENC）
- 杜比视界视频导入支持

**人物身份治理（本分支重点）：**

多人场景换脸最难的是"每个人各用各的模型、不要换错人"。本分支实现了完整的身份治理链路：

| 环节 | 作用 |
| --- | --- |
| **按线匹配** | 逐帧把检测框串成人物轨迹，沿轨迹判身份，避免单帧误判导致的闪脸 |
| **邻帧一致性** | 前后帧交叉验证；孤立的一帧"认成别人"会被纠正 |
| **参考脸** | 给人物补充多角度参考脸，改善侧脸/换角度时的识别 |
| **无脸扫描** | 主检测器漏检时用第二把检测器复检，找回"脸悄悄消失"的帧 |
| **审阅页** | 分析完成后集中列出待确认项，点一项直接跳到对应画面 |
| **修复与导出** | 人工确认的修复会写进导出，不等同于"预览看着对" |

**新手引导：** 首次启动有 6 步引导（导入 → 指定人 → 参考脸 → 检查分析 → 检查设置 → 导出），随时可从右上角「重新开始新手引导」重看。

**作为扩展件分发：** MergeStudio 可以只发自己的代码（约 0.8 MB），复用主程序的 Python 环境、模型库与 ffmpeg——适合「已装本程序、只想要合成工具」的用户。打包方式见 [扩展件打包文档](docs/MERGESTUDIO-EXTENSION-PACKAGING-2026-12-02.md)。


### 📊 数据处理（Data Processing）

**帧提取（`ui/components/page_data_extraction/`）：**
- FFmpeg 提取视频帧（CUDA 加速解码）
- 像素格式 / 色彩范围 / 色彩空间控制
- 杜比视界转码（HDR→Rec.709 / Rec.2020）

**人脸切脸（`Extractor/`）：**
- 批量人脸检测与对齐（14 种检测器 + 5 种特征点标记器）
- 预缩放 / 跳帧 / 多角度检测
- TRT 加速推理
- 杜比视界后处理色调映射（对已提取人脸）

**数据集工具（`mainscripts/`）：**

| 工具 | 用途 |
|---|---|
| `FacesetResizer.py` | 人脸集批量缩放 |
| `FacesetEnhancer.py` | 人脸增强/修复 |
| `Sorter.py` | 人脸排序（按模糊/相似度/人脸质量等） |
| `VideoEd.py` | 视频裁剪/合并/切片 |
| `XSegUtil.py` | XSeg 多边形遮罩标注管理（复制/移除/查看） |
| `Util.py` | 数据集打包/解包/去重等工具 |
| `ExportDFM.py` | 导出 DFM 模型格式 |

![数据处理](assets/screenshots/data_process.png)

### 🎨 遮罩绘制与数据增强

**XSeg 遮罩编辑器（`MaskProcessor/`）：**
- Web UI 交互式多边形遮罩标注
- 遮罩复制 / 移除 / 查看
- SAM / BiseNet 等多种自动遮罩模型
- 适用于训练自定义 XSeg / XSegLite 模型


**DataAugmenter（`DataAugmenter/`）：**
- XSeg（高精度） / XSegLite（快速） 两种模型
- TensorRT / ONNX Runtime / CPU 三种后端
- 多线程并行处理（支持 GPU 加速）
- 遮罩反转、编码优化

### 🛠️ 工具脚本

| 脚本 | 用途 |
|---|---|
| `tools/tonemap_aligned_faces.py` | 对已提取的人脸批量做 HDR→SDR 色调映射 |
| `tools/export_onnx_to_trt.py` | ONNX 模型编译为 TRT engine |
| `tools/export_dfm.py` | 模型导出为 DFM 格式 |
| `tools/unpack_pak.py` | PAK 文件解包 |
| `tools/clear_Iter_str.py` | 模型 data.dat 清理工具 |
| `update_ffmpeg.bat` | 自动下载更新 FFmpeg |

---

## FFmpeg

推荐使用 **gyan.dev full 静态版**（含 libplacebo，支持 HDR 色调映射）。

运行 `update_ffmpeg.bat` 自动下载，或手动下载：
- **百度网盘：** https://pan.baidu.com/s/13enDtjFNudUZYvnFmGA1xQ?pwd=cjwj
- **gyan.dev 官方：** https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-full.7z

## TensorRT

编译 TRT engine 需要安装 TensorRT：
```bash
# 安装 TensorRT（Windows）
pip install tensorrt==10.0.1
# 编译模型
python tools/export_onnx_to_trt.py --name model_name --batch 1
```

## 常见问题

**Q: 模型从哪里下载？**
A: 百度网盘 https://pan.baidu.com/s/1u7WULEl2glQmVCQXEkpX_g?pwd=cjwj

**Q: 需要哪种 FFmpeg？**
A: gyan.dev 的 full 静态版（含 libplacebo）。运行 `update_ffmpeg.bat` 自动下载。

**Q: HDR 视频颜色不对？**
A: 在「人脸提取」→「HDR 模式」选择「HDR 精确模式」使用 libplacebo 管道内色调映射。

**Q: 训练时显存不足？**
A: 降低 batch_size、开启梯度检查点、使用 BF16 混合精度。


**Q: TensorRT 怎么用？**
A: 安装 TensorRT 后，在训练/提取界面勾选「启用 TRT」即可。

---

## 交流

- **QQ 群：** 191017993
- **Bilibili：** https://space.bilibili.com/500398541

---

## 许可

本项目采用 **GPL-3.0** 协议。详情见 [LICENSE](LICENSE)。

---

## 鸣谢

- 原版 DeepFaceLab (iperov) — https://github.com/iperov/DeepFaceLab
- UI 框架 PyQt-SiliconUI (ChinaIceF) — https://github.com/ChinaIceF/PyQt-SiliconUI
- PyTorch 社区
- 所有贡献者
