# MergeStudio 管线与 UI 审查 · 2026-11-06

**方法**：先从用户视角立一条「理想换脸管线」作为标尺，再倒查代码——第一方面审底层工具（哪些对口、哪些冗余、哪些有副作用、哪些是转植残留）；第二方面审 UI 暴露（哪些该给用户看、哪些该包起来、哪些该删）。所有结论附 `file:line` 证据，关键结论均经二次抽查验证。

**审查方式**：6 个并行子代理分别梳理 identity 族、导出管线族、API 路由与 UI 引用、UI 面板控件、用户操作路径、端到端数据流；交叉核对后汇总。

---

## 1. 这个模块为什么存在（需求重述）

传统 DFL merge 流程的痛点：

1. 先从 dst 视频切帧图、再从帧图切脸；
2. 错检脸和闪脸（漏检帧）需要**一张张手动删图**，重切脸，工作量巨大；
3. 全程产生海量帧图，**非常占硬盘**。

MergeStudio 的立项目标：

- **直接从视频切人脸**，不落帧图；
- 用**身份识别 + 连续性识别**等工具，通过调参快速筛错脸/闪脸，替代手动删图；
- 能**标记无法处理、应直接跳过的片段**；
- 以上全部包装进一个 WebUI。

下文所有判断都以这四条为标尺。

---

## 2. 理想管线（用户视角的标尺）

> **2026-11-07 修订**：用户明确理想体验应**接近成熟剪辑软件**——以时间轴+视频预览为中心工作。修订后的六步：

| # | 步骤 | 用户做的事 | 用户看到的 | 系统在做的 | 不该让用户做的 |
|---|------|-----------|-----------|-----------|---------------|
| 1 | **导入** | 把视频拖进时间轴（或粘贴路径） | 素材铺满时间轴，预览出现画面 | 建项目；**导入即自动开始体检**（人物粗扫→全片身份普查，无需先选模型） | 理解"工作区/项目/外部引用"，先选模型才能分析 |
| 2 | **指定换谁** | 在左侧模型列表**点一次模型** | 人物卡自动出现：体检出的「第一候选」（出现最多的脸）× 该模型，待检查徽标秒级点亮 | 自动建人物+参考（用体检已存特征），**按新人物重放判定**（L1/L2，秒级），不重扫 | 手动建人物/挑参考脸/选检测器；等全片重扫 |
| 3 | **复核异常** | 拖时间轴/看预览，异常处三选一：**换（确认）/ 保留原画 / 忽略误检** | 时间轴异常标记 + 上下文帧 + 候选框 | 人工决定作为叠加层，**不触发重扫** | 理解签名/分层/policy |
| 4 | **预览抽查** | 拖动播放头（跟手）、播放 | 合成帧 + 检测框 | 计划缓存 + 句柄复用 + 成品帧 LRU，与导出同一份逐帧判定 | — |
| 5 | **剪辑**（可选） | 时间轴上 I/O/切分/删段 | 剪辑即所得 | 剪辑结构与分析结果正交，改剪辑永不重扫 | 在两套剪辑实现间选择 |
| 6 | **导出** | 选输出位置，点开始 | 进度 → 完成 | 复用体检结果逐帧换脸；无法处理的区间自动保留原画；磁盘不够自动分片 | 选"标准/分片导出"、配缓存上限、进程数 |

### 2.2 用户只需要懂的五个概念

1. **人物 + 模型**：要换的是谁，用哪个模型换（第一候选自动预绑定）；
2. **异常清单**：漏换 / 错换 / 无法处理 三类；
3. **三个复核动作**：确认换 / 保留原画 / 忽略误检；
4. **匹配阈值（灵敏度）**：唯一需要"调参"理解的东西；
5. **时间轴 + 预览**：一切操作围绕它，像剪辑软件一样。

### 2.3 理想管线对系统的四条硬性要求（由立项目标导出）

| 要求 | 出处 |
|------|------|
| A. 分析不落全尺寸帧图，或落了必须有清理机制 | 立项目标 1、3 |
| B. 分析结果按"依赖"分层失效：调阈值/换参考**秒级重放**，只有换检测器才重扫 | 立项目标 2 |
| C. 人工复核动作是叠加层，永不作废、永不触发重扫 | 立项目标 2 |
| D. 预览与导出消费同一份逐帧判定（所见=所得） | 减少"预览好导出闪"的返工 |

**2026-11-07 落地情况**：B 已实现（`identity_plan.replay`）；导入即体检（survey）+ 第一候选自动绑定（`bindCandidate`）已实现；survey 模式不落诊断帧（A 的增量改善）；预览三层缓存 + 拖动跟手（skimmer）已实现。全量分析的诊断帧缓存生命周期（A 的存量部分）仍待做。

---

## 3. 第一方面：底层工具审计

### 3.1 对口且应保留（管线骨架是对的）

| 理想环节 | 模块 | 证据与评价 |
|---------|------|-----------|
| 直接从视频切脸（不落帧图） | `core/detector/pipeline.py:203-238` | `detect_and_align` 收单帧 BGR，调用方 `cv2.VideoCapture` 逐帧读（`core/analysis_jobs.py:281`）；检测结果只进 sqlite（`face_data/identity_evidence/identity_vectors` 三表，`analysis_jobs.py:372-378`）。**对口**——但见 3.3-①，诊断帧缓存破了这条 |
| 身份识别 | `core/face_embedder.py`（ArcFace w600k_mbf 单例）+ `core/identity_policy.py`（人物↔模型绑定、`identify()` 唯一打分尺）+ `core/face_cluster.py`（DBSCAN 参考聚类） | 全仓统一特征件；"一把尺子"的设计在 `identity_policy` 和 `identity_recall.py:4-10` 都有明确约束。**对口** |
| 连续性识别（筛闪脸） | `core/identity_continuity.py:1-6` | 两端同参考 + 外观/光流/landmark 三检查才桥接，恢复行不作新锚点，防弱证据扩散。**对口** |
| 阈值调参 + 局部放宽 | `core/identity_recall.py`（三档召回 auto/review/unresolved，`ranges_for` 直接喂导出的局部阈值区间）；`core/identity_signatures.py:53-136`（analysis/policy/composition 三层失效） | "不全局降阈值、只对被邻居包围的帧有界放宽"是对口闪脸问题的正确思路；三层签名满足硬性要求 B/C 的设计（但实现有缺口，见 3.3-③） |
| 人工决定叠加层 | `core/identity_decisions.py`（`identityIgnored/identityConfirms` 逐帧 `{frame,rect}`，IoU 匹配 + 歧义保护，预览/导出共用 `apply()`，`core/identity_plan.py:326-329`） | "分析只读、人的决定盖在上面"，重分析不抹决定、点确认不重扫。**直接满足要求 C** |
| 跳过/保留原片标记 | `project_document.py:106-112`（`identityOriginalRanges`）→ `compile_plan:189-283` 生成 `mode='original'` 行 → `sequence_export.py:81-105` / `segment_export.py:72-81` 原画直编；`no_face_scan.py`/`people_scan.py` 提供建议区间 | **对口**。原画段不产生图像序列、直接 ffmpeg 重编码，语义正确 |
| 预览=导出 | `identity_plan.faces_at` + `identity_decisions.apply` + `merger.MergeMaskedFace` 为预览（`sequence_preview.py:84-88,151`）与导出（`identity_plan.py:333-355` `populate_database` 逐帧调同一个 `faces_at`）共享 | **满足要求 D**（这是 2026-10-28 重构的成果，值得保住） |
| 导出复用分析（不重扫） | 有 `identity_plan` 时导出 Stage2/3 纯回放，不重检测（`identity_plan.py:333-355`）；无计划时才会全片重检测（`export_pipeline.py:1312-1358`） | 对口 |
| 省磁盘的分片导出 | `chunked_runner.py` + `chunked_export.py`（峰值≈单片，`chunked_export.py` docstring：4K50 全量切帧 ≈10GB/分钟） | 对口立项目标 3，但见 3.3-④ 清理缺口 |

**小结**：架构主干（检测→特征→判定→叠加→回放导出）与立项目标严丝合缝，尤其是「决定叠加层 + 三层签名 + 预览导出同源」这三件 10 月底的重构方向是对的。问题在**尾巴**——下面三类。

### 3.2 冗余与死代码（应删 / 应合并）

| 项 | 证据 | 处置 |
|----|------|------|
| `core/arcface.py` 整文件 | 全仓零引用（仅自身定义，已 grep 验证）；与 `face_embedder.py` 重复加载同一个 w600k_mbf ONNX，还带一个没人用的 TRT BF16 分支 | **删除** |
| `core/identity_recommend.py` | 无任何 Python 调用方；唯一提及是 `ui/js/identity-fix.js:9` 的注释"推荐算法在 identity_recommend.py（服务端同款逻辑）"——即**前端有一份复刻，服务端这份没人调**；功能域与 `identity_recall.py` 重叠（`ranges_for` 已覆盖其输出） | 删除，或反过来让 identity-fix.js 改调服务端（二选一，别留两份） |
| `identity_plan.py:22-48` 的 `digest/file_version/model_versions/dfm_versions` | 只是对 `identity_signatures` 的转发壳 | 清除，统一走 signatures |
| `ui/js/project-editor.js`（408 行）+ `ui/js/face-embedder.js` | 两个文件在磁盘上但 **index.html 从未加载**（已 diff 验证）；`editor.html` 只剩重定向存根（`editor.html:12`）。`face-embedder.js` 还是 `/preview/face-thumb` 端点的唯一消费者 → 端点成死链 | 删文件；`/preview/face-thumb` 一并评估 |
| `index.html:462-463` `#project-name` + `.project-actions` 四按钮 | hidden 且全 JS 无处 unhide；四按钮绑了 onclick 但永远点不到 | 删 |
| `#export-scope` 影子 select | `index.html:362` hidden+disabled，仅 `identity-ui.js:65` 程序写值；`export-flow.js:133` 还对 disabled 元素 focus（no-op） | 用 JS 变量替代，删元素 |
| app.js 幽灵 id | `zoom-slider/zoom-label/zoom-reset/zoom-controls`（`app.js:1398-1404`，整个缩放 IIFE 因 null 守卫全灭，功能已由 `#pz-hud` 取代）、`btn-open-workspace`（:111）、`empty-open-workspace`（:2151）、`model-section`（:354-357）；`toolbar.js:35-45` 死块 | 删 |
| 检测循环三份同构实现 | `no_face_scan.scan_video`、`people_scan.scan_video`、`project_analysis.py:148` 的 `scan_video` 各写一遍 TinyMog+2d106det+ArcFace 逐帧循环；`no_face_scan.py` 同时承担框架（任务管理/缓存）+ 一种具体扫描双重职责 | 抽公共"逐帧检测内核"，三处复用 |
| `merger.py`（预览用）vs `export_pipeline._phase_merge_worker`（`export_pipeline.py:718-905`） | **合成逻辑两套实现**：mask_mode 语义、erode/blur、色彩迁移在两处各维护一份；预览路径走 `merger.py`（`routes_preview.py`、`sequence_preview.py:61,151`），导出路径自己重写 | 至少把 mask/color 语义抽到一处；理想是导出复用 `merger.py` |
| `people_scan` 反向依赖 `export_pipeline._identity_crop` | core 内部扫描件 import 导出引擎的私有工具 | 挪到公共工具模块 |
| `analysis_jobs` import `identity_continuity` 的私有符号 `_gray/motion_agrees`（`analysis_jobs.py:499,591`） | 跨文件私有依赖 | 拆公共光流工具 |
| `cut-segments.js`（220 行） | 已不是 UI 编辑模型，仅剩 `cut-sequence.js` 以 `legacy` 引用做数据迁移和区间算法 | 保留但标注"迁移兼容层"，迁移期后删 |
| 端点：`/videos/clipboard`（`media_library.py:228`）、`/models/export-to-dfm`（`routes_project.py:222`）、`/preview/debug` | UI 无调用（clipboard 已被 `openFromClipboard → /videos/open` 取代）。注意 export-to-dfm 不是废物——是"pth 转 dfm"的真实能力，只是**有 API 没 UI** | clipboard/debug 删；export-to-dfm 见 4.3（建议包装进 UI） |

### 3.3 副作用清单（会咬人的）

1. **诊断帧缓存违背立项初衷（最重要）**：`analysis_jobs.py:287-290` 把**每个分析帧写成原分辨率 JPEG（质量 95）**到 `workspace/merge_diagnostics/<job>/frames/`，且**无任何清理/过期机制**（修复预览 `analysis_jobs.py:521,571` 依赖回读）。一个 400s 视频一次分析 ≈ 12000 帧 × 数 MB。**这个模块就是为了不产生海量帧图而生的**，现在最大的帧图生产者却是它自己。连同 `<job>/analysis.sqlite`（逐帧一行 JSON payload）一起永久累积，`merge_diagnostics/` 是 workspace 里唯一无界增长的目录（对照组：`no_face_scan.py:159` 的扫描缓存知道保留最新 8 个；`preview_cache/frames` 启动时清、导出时清 `export_pipeline.py:1220-1231`）。
2. **`identity_plan` 复用条件过严 → 调阈值仍会全片重扫**：`identity_plan.py:141-143` 索引虽按分析层去重（注释：改参考/阈值/DFM 不该逼出全新分析），但复用还要求 `policy_signature` 一致——换参考/调阈值后再点"自动分析"就是**整片重跑**（分钟级 CPU）。注释写明是"宁可重跑，不静默沿用过期证据"的保守选择——根因是三层签名设计了 L1（判定层重放）但**从未实现**（`docs/MERGESTUDIO-DECISIONS-2026-10-28.md` 自己也承认"接上 L1/L2 重放是下一步"）。当前实际行为分两半：预览/导出经 `faces_at` 消费期自动用新阈值（不重扫）；但**异常清单（待检查）来自 job 产物，不重跑就不刷新**。
3. **合成双实现的漂移风险**：见 3.2。预览修好、导出闪回的排查成本，最终会落回用户头上。
4. **chunked 导出中断残留**：`chunked_runner.py:176-186` 每片删中间产物、`:201` 成功收尾 rmtree，但**无 try/finally**——中途异常/取消时整个 `.chunked_<stem>/` 留在输出目录旁，只靠下次启动 `:84-85` 兜底删。DFL 模式的 `merged/`（`export_pipeline.py:1246`）同样导出后不删。
5. **预览无缓存**：`sequence_preview.render_frame:56-179` 每次请求都 deep-copy 文档 + 全量 `compile_plan` + 开 sqlite + 全帧重合成，拖时间轴逐帧代价大（旧预览好歹有 `_prediction_cache`，`routes_preview.py:987-1009`）。`heat_scheduler.py` 的热区预取只覆盖**原帧 JPEG**，不覆盖合成。
6. **静默失败点**（catch 后无 UI 反馈）：`media-controls.js:109-115` 视频库加载失败无提示；`export-flow.js:152` 页面刷新后恢复进行中导出失败是静默的；`app.js:280` 全应用唯一的 `alert()` 风格与 setStatus 不一致。
7. **旧流半死不活**：`App.selectVideo` 被 `workspace-project.js:78` 整体替换且从不回退（`originalSelect` 只赋值从未调用）；但旧流的一整套端点（`/select-video`、`/preview/analyze`、`/preview/remerge`、`/preview/recomposite`…）和 app.js 里大段旧流状态（`selectedModels/faceModelMap/faceEmbeddings/faceClusters/mergePlayRate` 等仅旧流使用）仍在维护。**双轨拖着的成本比删掉高**。

### 3.4 转植残留与"无脑引入"

| 项 | 问题 |
|----|------|
| `merger.py` "Transplanted from merger/MergeMasked.py - preserving exact flow" | 转植本身合理（合成保真），但"原样保留"导致导出侧又重写一份（3.2）——转植策略没有收敛到单一实现 |
| `arcface.py` 的 TRT BF16 路径 | 从 FacesetProcessor 抄来的性能分支，零调用；且 10-28 实测结论是"TensorRT 现在不建议装"（收益 5-10%，代价 engine 绑卡绑驱动） |
| 检测器 14 个、色彩迁移 9 种、合成方式 4 种、脸型 5 种全部暴露 | DFL 的配置面板直接倒进 UI（见 4.2），这是"底层有什么就露什么"，不是"用户需要什么" |
| `#layer-export-mode`（标准/分片）、freefrac/maxgb/编码器/GPU/进程数/缓存帧格式 | chunked 导出的**内部工程参数**直接变成用户选择题——理想管线第 6 步明确这该是自动的 |
| `project-editor.js`/`face-embedder.js`/`#export-scope` 等 | 半成品/被替换方案的尸体留在仓库里 |

### 3.5 底层结论

> **骨架对口，尾巴失控。** identity/decisions/signatures/plan 这条判定链和"预览导出同源"是项目最有价值的部分，直接命中立项目标；失控的是三类尾巴——(a) 转植后没有回收的重复实现（合成双轨、扫描三份、ArcFace 两份、前端推荐算法两份）；(b) 无界的诊断帧缓存（与立项初衷正面冲突）；(c) 旧单视频流的端点与状态没有随 sequence 流上位而拆除。

---

## 4. 第二方面：UI/UX 暴露审计

### 4.1 现状量化

- **28 个 JS 文件**（26 个被加载、2 个孤儿）；`app.js` 2167 行；index.html 约 **230 个控件 id**；
- 检查器 4 个页签（合成/检测/人物/片段）+ **1 个非页签的第 5 面板**（`#insp-review`，整栏替换式出现）；
- 9 类浮层：3 个 `<dialog>` + 2 个动态 dialog（对齐、诊断）+ identity-fix popover + 时间轴右键菜单 + 导出伪模态两层 + onboarding 气泡；
- 用户可操作参数 **35+**：合成 15（`params.js:136-206`）+ 检测 5 + 导出设置 8（`index.html:362-396`）+ 全局 2 + 阈值/对齐传播/诊断 chip/作用范围等；
- 入口重复：诊断 **3 入口**（顶栏 `#analysis-open` / `#track-faces` 右键 / identity-fix 弹层"去诊断" `identity-fix.js:247`）；身份阈值修复 **3 条并行路径**（identity-fix popover / 诊断 chip `analysis-ui.js:20` / recall 区"应用局部阈值" `analysis-ui.js:195-201`，殊途同归 `MergeIdentityFixApply`）；时间轴缩放 **4 控件**（`index.html:159-166`）；视频导入 **4 入口**。

### 4.2 对照设计原则的问题

| 原则 | 违反点 |
|------|--------|
| **清晰**（去除不必要，各得其所） | 35+ 参数里约 2/3 是 DFL 老手术语（overlay/hist-match/seamless、prd×dst、RCT/LCT/MKL/IDT/SOT-M、whole_face/midfull_face、erode、bicubic degrade、RetinaFace_10g×14…`params.js:21-31,58-73,146-170`）。对目标用户（想快点筛完脸的人）这些是噪音，不是能力 |
| **熟悉感**（用已知概念） | "人物 / 模型 / 待检查 / 保留原画"是好概念；"检测模式=DFL 标准跳过""缓存帧格式 JPEG/PNG""分片导出 freefrac"是工程内部概念外泄 |
| **一致性** | 合成面板的数值控件是自绘拖动文本框，导出设置的是原生控件；反馈有 setStatus/toast/MediaLoading/alert 四套并存；`#insp-review` 不占页签位置却整栏替换页签区，破坏"我在哪个面板"的方向感 |
| **反馈** | 3.3-⑥ 的静默失败；另外**没有任何地方告诉用户"改了阈值不用重扫"或"改了检测器需要重分析"**——三层签名是用户最该感知的机制，UI 上却不可见（用户只能靠"重新分析"按钮猜） |
| **简洁**（仅必要内容） | 导出设置 8 参数应折叠为 1（输出路径）+自动；诊断三修法（补闪断/再认身份/重标五官）与 identity-fix、待检查面板三套"修身份"的界面并存 |
| **层级** | 检查器 4+1 页签中，"片段"页签（`#cut-list`）与时间轨上的剪辑操作（I/O/B/右键）功能重叠；"检测"页签 5 个控件全是一屏深的专业项，默认可见性却与"人物"等同 |

### 4.3 暴露策略总表

**① 核心暴露（一等公民，主界面常驻）**

| 概念 | 现状 | 建议 |
|------|------|------|
| 人物卡（参考脸+绑定模型） | `#insp-face` 已是默认页签，onboarding 第 2 步引导 | 保持；导入后若 0 人物给更直接的"把 DFM 拖到这里建人物"入口 |
| 待检查（异常清单） | `#identity-review-open` 在时间轴工具栏 | 升格：分析完成后异常数徽标主动提示（现在要用户自己发现按钮） |
| 三动作（确认/保留原画/忽略误检）+ 批量 | identity-review 面板已有 | 保持；三处阈值修复入口收敛到这里的"建议修法" |
| 匹配阈值 | `#identity-threshold` 带解释文案 | 保持；**加联动提示**：改动即生效于预览/导出，无需重扫（把三层签名翻译成人话） |
| 时间轴 + 预览三联画 | 已有 | 保持（三联画+缩放 HUD 是全应用最成熟的部分） |
| 导出 = 输出路径 + 开始 + 进度 | 现有 8 参数 | 收敛 |

**② 包装（能力保留，换成人话/自动）**

| 现在 | 包装成 |
|------|--------|
| 合成方式 4 选 + 遮罩 4 选 + XSeg 3 选 + 色彩迁移 9 选 + 侵蚀/羽化/缩放/超分/锐化/动态模糊/降噪/双三次（15 控件） | 「画质」页签：**2-3 个预设**（自然 / 锐利 / 原样）+ 一个"自定义"折叠展开全部（DFL 老手路径不删，但默认收起） |
| 检测器 14 个 / 标记器 / 脸型 / 留边 / 检测模式 / 检测分辨率 | 默认全自动（RetinaFace_10g + 2d106det + whole_face，代码里本就是默认值 `analysis_jobs.py:254-256`）；收进"高级"折叠 |
| 导出模式 标准/分片 + freefrac + maxgb + 编码器 + GPU 解码 + 进程数 + 缓存帧格式 | **全自动**：按剩余磁盘空间自动决定是否分片（chunked_export 本就会算 25% 封顶）；NVENC 有则用；"高级"里保留覆盖项 |
| pth→dfm 转换（现有 API 无 UI） | 选模型时对 .pth 文件自动提示"需要转换，点此转换"（`/models/export-to-dfm` 能力已在） |
| 诊断三修法 chip | 保留语义（补闪断/再认身份/重标五官是大白话），但作为异常详情里的**建议动作**出现，而不是独立对话框 |

**③ 隐藏（内部机制，不该见）**

- 三层签名/分析层判定层 → 只翻译成两条状态提示："改了参考/阈值：已生效，无需重扫""改了检测器：需要重新分析（约 N 分钟）"；
- `#export-scope` 影子 select、`detect_mode=skip_dfl` 的措辞、热区调度（heat）一切内部状态。

**④ 删除（死代码/重复入口）**

- 3.2 表中全部 UI 项：project-actions 四按钮、幽灵 id、影子 select、`project-editor.js`/`face-embedder.js`、toolbar 死块；
- 时间轴缩放 4 控件 → 保留 `+ / − / fit`；
- 诊断入口 3 → 1（时间轴右键"诊断此片段"最贴近场景，顶栏按钮保留、identity-fix 里"去诊断"改跳同一面板）；
- 旧单视频流的 UI 痕迹（`selectedModels` 多选模型逻辑、`#play-toggle` 的旧合成播放模式等）随 3.3-⑦ 一起拆。

### 4.4 目标信息架构（蓝图）

```
┌ 侧栏：素材(项目) ┐┌ 预览三联画（原/检测/合成 + 缩放HUD） ┐┌ 检查器 ┐
│  素材列表        ││                                      ││ [人物] │ ← 默认：人物卡+待检查+阈值
│  人物区(拖DFM)   ││        时间轴（轨+异常标记+剪辑）      ││ [画质] │ ← 预设+自定义折叠
└──────────────────┘└──────────────────────────────────────┘└─────────┘
浮层：导出（路径+开始+进度）｜对齐校正｜复核面板(异常详情+建议修法)｜全局设置
```

- 检查器从 **4+1 页签 → 2 页签**：「人物」（含原 insp-face + insp-review，复核状态就在人物页里切换）与「画质」（原 insp-merge + insp-detect 全部收进"高级"）；
- 「片段」页签删除（时间轨交互已覆盖）；
- 复核面板不再是"第 5 个整栏替换面板"，而是人物页内的一个状态（清单 ↔ 详情）；
- 所有删除/合并项都先于新功能做——**先做减法**。

---

## 5. 行动清单

### P0 · 正确性与磁盘（立项目标被违反的地方）

1. ~~**给 `merge_diagnostics/<job>/frames/` 加生命周期**~~ ✅ **已落地（2026-11-07 P0）**，比原方案更彻底——**分析永不批量落帧**：扫描期不再逐帧写 q95 JPEG（原来每帧一张、永不清理，400s 视频一次 ≈12000 帧）；闪断恢复期由 `analysis_jobs.LazyFrames` 按需从源视频抽取（读穿缓存），**恢复收尾即删**；修复预案（redetect/assign/scan）同样惰性化，预览结束即删；`prune_frames()` 在每次分析启动时兜底清理旧版本残留的存量帧。重放路径（`_replay`）复用同一 LazyFrames。
2. ~~**实现 L1 判定层重放**~~ ✅ **已落地（2026-11-07）**：`identity_plan.replay`——policy 变化（换参考/调阈值/绑定模型）时用已存 `identity_vectors` 重判 + 参考扩展 + L2 闪断恢复（帧图按需补抽），秒~十秒级出结论，不再全片重扫。见 `tests/test_survey_replay.py`。
3. ~~**chunked 导出 try/finally 清理** + DFL `merged/`~~ ✅ **已落地（2026-11-07 P0）**：`chunked_runner` 主循环+拼接包进 try/except，中途失败/取消也 rmtree 工作目录；导出诊断任务成功/取消即时回收、失败保留作排查证据，且启动新导出时兜底只留最近 5 个（`routes_export._prune_export_diagnostics`）；DFL 模式 `merged/` 导出后打印体积与归属提示（文件归用户 DFL 工程，程序不删）。

### P1 · 拆双轨、删死代码（一次大扫除）

4. ~~删 `core/arcface.py`；`identity_recommend.py` 二选一；清 `identity_plan.py:22-48` 转发壳~~ ✅ **已落地（2026-11-07 P1 批次1）**：三个文件已删（`arcface.py`/`identity_recommend.py` 零引用；identity-fix.js 注释改为指向消费期阈值机制）；`identity_plan` 的 digest/file_version 改为直接从 `identity_signatures` 导入，`model_versions/dfm_versions` 壳删除、调用点直连 `detector_versions/dfm_versions`（测试打桩点同步迁移）。
5. **部分落地（同批次）**：删 `ui/js/project-editor.js`、`ui/js/face-embedder.js`、`/videos/clipboard` 端点（含 ctypes 剪贴板 helper）、index.html `#export-scope` 影子 select（identity-ui 写入点与 export-flow 焦点选择器同步清理）、toolbar.js 死块。**保留**：`/preview/face-thumb`、`/preview/debug`（仍被旧预览 payload 的服务端 URL 引用，autoload 场景还活着）；`#project-name/.project-actions` 隐藏块（JS 绑定依赖它，删除会抛错——留待 P2 决定「露出还是连绑定一起拆」）。
6. ~~抽公共"逐帧检测内核"~~ ✅ **已落地（2026-11-07 P1 批次2）**：`no_face_scan.iter_frames` 统一三份 scan_video 的开视频/校验/取消/进度节流骨架（no_face_scan、people_scan、project_analysis 各自保留业务聚合）；`_identity_crop` 挪到 `face_embedder.identity_crop`（export_pipeline 保留别名，消除 people_scan/project_analysis 对导出引擎的反向依赖）；`identity_continuity._gray` 公共化为 `to_gray`。（合成双实现收敛与旧流拆除仍待做——后者需先确认 autoload 退役）
7. **决定旧单视频流的去留并执行**：要么删（推荐——sequence 流已是唯一可达路径），要么明确冻结；连带清 app.js 旧流状态与 `/select-video /preview/analyze /preview/remerge /preview/recomposite` 端点。
8. 合成双实现收敛：mask/color 语义抽到一处，导出与预览共用（先抽语义表，再谈合流）。

### 本轮落地（2026-11-07）· 导入即体检 + 第一候选自动绑定 + 预览性能

| 改动 | 位置 |
|------|------|
| 修复空 face_db 时 `crop` 未绑定的 NameError（无模型分析第一张脸即崩） | `core/analysis_jobs.py`（主循环 else 分支） |
| survey 模式：无人物/模型即可全片体检；不落诊断帧、不盖自动参考、不做恢复；产出 `auto_candidates`（前 3 个候选身份，各含 count/cohesion/≤5 张代表脸含 embedding） | `core/analysis_jobs.py`（`settings['survey']`、`_collect_candidates`）、`core/identity_plan.py`（`settings_for(…,survey=True)`） |
| L1/L2 重放 `identity_plan.replay`：作废旧派生行→按当前人物/阈值重判→enrich→闪断恢复（`_LazyFrames` 按需从视频补抽帧）→合并回 records→更新 job 签名；survey 进行中绑模时经 `replay_to` 自动衔接 | `core/identity_plan.py`、`core/analysis_jobs.py`（`_run` 链式重放、`merge_evidence_into_records` 公共化） |
| `result()` 附 `autoCandidates`/`survey`；`identity_review` 修复 `shot_boundaries`→`shots` | `core/identity_plan.py`、`core/identity_review.py` |
| 原画行也尝试附 identityPlan（预览检测面板直读体检结果，不再逐帧活检测；失效静默回退） | `core/project_document.py`（compile_plan） |
| 预览性能：compile_plan 按文档摘要缓存（LRU 2）、VideoCapture 池复用、faces_at 线程本地只读连接、成品帧 LRU 8（键含修复版本）、`reset_caches()`（导出前/测试收尾释放句柄） | `core/sequence_preview.py`、`core/export_pipeline.py` |
| API：`/sequence/analysis` 透传 `survey` | `api/routes_sequence.py` |
| 导入即体检：switchTo 钩子在 peopleScan 完成后自动 `AutoIdentity.startSurvey()`（无 identityPlan 时） | `ui/js/workspace-project.js` |
| `startSurvey()`（免人物/模型，survey:true，轮询/取消/候选存 `asset.identityCandidates`）；replay phase 文案 | `ui/js/auto-identity.js` |
| `CutEditor.bindCandidate(candidate,modelName)`：可撤销命令——建人物（参考=候选脸 embedding/frame/rect/thumb）+绑模+`identityScope='selected'` | `ui/js/cut-editor.js` |
| 侧栏点模型在项目模式=自动绑定第一候选（`_projectSelectModel`；已有绑模人物则提示去人物卡更换）；人物面板空态显示候选卡 | `ui/js/app.js`、`ui/css/people.css` |
| 拖时间轴跟手：`updateFrame` 内接 `_skimmer.move(f)`（现成单飞协程，过期帧自动丢弃） | `ui/js/timeline.js` |
| 测试：survey 无模型跑通（回归 crop bug、不落帧、候选含 embedding）、绑模/换参考走重放不重扫（打桩 `jobs.start` 断言） | `tests/test_survey_replay.py`（2 用例，全绿） |

### P2 · UI 减法与包装（按 4.4 蓝图）

9. 入口收敛：诊断 3→1、阈值修复 3→1、缩放 4→3、导入 4 入口收进一个菜单 + 主推拖放/剪贴板。 ✅ **已落地（2026-11-07 深夜）**：诊断只留时间轴右键「诊断此片段」（顶栏 #analysis-open 删、identity-fix "去诊断"改直开同一面板）；缩放删滑杆留 +/−/显示全片；导入删视频下拉的「上传视频…/打开路径…」与死绑定 #empty-open-workspace，只留预览空态主按钮（剪贴板）+ ⌄ 菜单（上传/浏览）；阈值修复在待检查面板详情新增「建议修法」行（按 reason 直达：身份未认/歧义→openForRange 预填放宽阈值，对齐/未检出→诊断此片段，处理失败→重试），顶栏 #identity-fix 按钮退役、弹层保留（init 不再要求按钮存在，仍由右键"修复闪脸"与建议修法打开）。
10. 检查器 4+1 → 2 页签；insp-detect 收进"高级"；片段页签删除。 ✅ **已落地（2026-11-07 深夜，浏览器实测）**：「人物」（默认；#insp-face-main 与页内嵌套 #insp-review 互斥显隐，复核不再是第五整栏面板）+「画质」（合成参数 + `<details id="detect-advanced">` 收纳全部检测项）；片段页签与 #cut-panel/#cut-list DOM 删除，「本片段目标人物」「清除局部高级参数」补进时间轴右键菜单；孤儿 CSS（.cut-row*/.clip-local-settings/.timeline-zoom-control）已清。
11. 合成参数预设化（自然/锐利/原样 + 自定义折叠）；检测参数默认全自动。 ✅ **已落地（2026-11-07 深夜，浏览器实测）**：`#quality-presets` 四档段控（自然=App 默认 config 逐键定义；锐利=box 锐化 40；原样=不做色彩迁移；自定义=状态而非动作——不匹配任何档时点亮并自动展开 `#merge-advanced`）。档位同步三路兜底：预设点击、容器 change 捕获、`App._commitParam` 包装（仅 app.js 定义、无覆写链）。App 默认 config 补齐 sharpen_mode/blursharpen_amount 键（undefined 会让初始档位判定失败）。
12. 导出设置 8 参数 → 路径 + 开始，其余自动 + 高级折叠。 ✅ **已落地（2026-11-07 深夜）**：默认视图=概览+人物处理+输出路径；导出模式/编码器/分片缓存/GPU 解码/进程数全部收进「更多选项」details。
13. 反馈补齐：静默失败点加提示；alert 统一为 setStatus；阈值/检测器改动给出"是否需要重分析"的人话提示。 ✅ **部分落地**：阈值提示（identity-ui.js changed()「阈值已生效：预览与导出即时按新阈值重算」）、检测器提示（params.js「检测器已更改：人物分析将按新检测器整片重扫」——检测器在层签名里，改动必然整片重扫，与阈值秒级重放不同，如实告知代价）；静默失败全集与 alert 统一仍待做。
14. pth→dfm 转换接进 UI（选模型时自动提示）。 ✅ **已落地（2026-11-07 深夜）**：`/models/export-to-dfm` 从壳变真任务（子进程跑 `core/model_converter`（补了 `__main__` CLI，SAEHD→AMP 自动尝试），线程+job 轮询，崩溃不连累服务）；catalogue 扫 `.pth`（format:'dfl'）——只收完整检查点 `*_<SAEHD|AMP>.pth`，滤掉 encoder/decoder 组件权重与 autobackups，同名 .dfm 已存在则不再列 .pth；模型菜单显示「（.pth 未转换）」项，选中即转换（状态栏进度→完成自动刷新列表并加载新 DFM）。验证：catalogue 合成目录测试（含去重）、端点 404/400/未知 job 路径、JS 13/13；用户模型库当前无待转 .pth（全是 .dfm），真实转换 E2E 留待首个真实 checkpoint。
15. `#project-name/.project-actions` 隐藏块（新建/另存副本/导出项目文件/从文件打开）：**用户拍板（2026-11-07）＝继续隐藏**，等真实使用需要时再露。

---

## 附：本次审查覆盖与局限

- 覆盖：`MergeStudio/core`（全部 40 文件）、`api`（9 文件）、`ui`（index.html + 28 js + css）、workspace 落盘行为、端点↔UI 引用逐条核对。
- 关键结论经手验：arcface.py 零引用、identity_recommend.py 无服务端调用方、`App.selectVideo` 覆写、merger 双实现、两个孤儿 JS、诊断帧 JPEG q95 逐帧落盘、policy 签名复用条件。
- 未覆盖：`WebUI/` 外壳（control_center/gateway）与 MergeStudio 的关系、真实视频回归测试、css 文件间重复的量化。

### P3 · 真砍（2026-11-07 用户反馈「P2 只是收纳没砍掉」后追加，首批已落地）

背景：P2 的折叠/收敛没有降低可见复杂度。用户拍板 P3 全做。**已落地（浏览器截图验收）**：

1. **空态收敛** ✅：`#app.is-empty`（App.refreshEmptyChrome，挂钩 CutEditor.loadVideo/loadDocument/init/workspace 观察器）——未载入素材时隐藏预览三联其余两画布+分割条、传输条、整个时间轴、顶栏动作（导出/对齐/布局/播放切换），只剩居中欢迎卡（导入按钮）+ 人物页签。素材进来才长出工作台。
2. **工具栏 10→7** ✅：「反转保留范围」「自动保留无脸区间」两个按钮删除，挪进右键菜单（片段右键加反转；人脸轨右键加无脸扫描，CutEditor.scanOriginal/scanning 暴露）。剩 入/出/切分/加/角度/删除/撤销/重做。
3. **identity-fix 弹层退役** ✅：弹层 HTML、顶栏按钮、框选（marquee）、Tab 陷阱全部删除；identity-fix.js 从 355 行瘦身为纯数据模块（describeState/recommend/区间存取/MergeIdentityFixApply——workspace/export/auto-identity 仍消费）；孤儿 CSS（.idpop/.tl-marquee）清掉。身份问题的修法=待检查面板的确认/保留原画/忽略误检（建议动作行已相应收敛：只给 alignment/not_detected/processing_failed 指诊断）。
4. 浮层计数 8→7（弹层删 1）。**下一步（P3-2，未做）**：诊断对话框退役——需先把三修法（补闪断/再认身份/重标五官）改成复核面板内的无头执行（/analysis/jobs + repair-preview + apply，两步确认保留），是大改动，下一轮干净上下文做。app.js legacy 分支删除（P3-6）同样待做。

### P3 补充（2026-11-07）：空态的阶段化 UI

用户原则：**每一个阶段屏幕上都显示有用的 UI**——空态不是空白，是「换成这个阶段有用的东西」。落地：欢迎卡在导入按钮之下加了 ① 拖放+流程提示（拖视频进窗口任意位置 · 导入后自动体检，点一次模型即开始换脸）；② 「最近打开」最多 5 条（ms-recent-videos，App.renderEmptyRecent，点击直接 selectVideo 全链路进工作台——真实视频 E2E 验证）。载入后英雄卡随 has-workspace 隐藏，工作台接管。

### P3 补充 2（2026-11-07）：按 Apple 三原则的字词与层级落地

用户引用原文校准方向（突出主要信息/简洁/建立层级）后落地：① **阶段主信息卡 `#stage-card`**——体检/重放/恢复进行中盖在换脸结果画布上，「正在体检素材 · 42%」+ accent 进度条成为屏幕最大元素（auto-identity.js 两个轮询循环剥离百分比进 _percent，render() 驱动；不确定进度用 indeterminate 动画，reduced-motion 适配）；② **面板标签改人话**：原图/检测/合成→原画/人脸/换脸结果（JS 无硬编码依赖，identity-review 的存回逻辑安全）；③ **检查器页签图标→图标+文字**（人物/画质）；④ **播放模式措辞**：合成逐帧→逐帧预览。截图验收：进度卡为最大元素、候选卡文案（主要人物·出现 N 帧→点模型即绑定）已是人物页主内容。

### P3 补充 3（2026-11-07）：用户对照后推翻两项、恢复两项

用户开旧版服务（8003，git worktree @ HEAD）对照后拍板：**① 片段页签恢复**（审计判"与时间轴重叠"是误判——时间轴是操作、片段页是总览，成熟剪辑软件两者并存）；**② 画质预设整套删除**（"自然/锐利/原样"档位值是拍脑袋的，对懂参数的人是伪选择+多一步，违背"触手可及"）；**③ 页签恢复四连纯图标**（合成/检测/人物/片段，检测页拆回独立页签，放弃 P2 的 2 页签+文字按钮方案）。连带：右键菜单里替代用的「目标人物/清除局部高级参数」撤掉（面板已回归）；片段列表+局部设置面板从本轮记录的删除前原文恢复（HEAD 不是删除前状态——**这轮全部改造从未 commit，8003 的"旧版"其实是 10 月末更老的版本**；改造完成后应立即 commit 建立快照）。保留未动（用户未反对）：原画/人脸/换脸结果措辞、阶段进度卡、空态收敛+最近打开、反转在右键菜单、工具栏 7 键。

### P3 补充 4（2026-11-07）：尾帧"待检查"是真 bug，已修

用户报"视频最后一帧被判待检查"。实证：914 帧样片（范围 0–913）的 job 数据里，第 913 帧记录为 `processing_failed "读取源帧失败"`，912 帧正常——**容器元数据虚报帧数**（VFR/尾帧缺损的常见产物），顺序解码到声明的最后一帧必然 `cap.read()` 失败，生成一条永远无法修复的待检查事件。修复（analysis_jobs 尾帧分支）：声明的末帧解码失败时先 `cap.set(POS_FRAMES)` seek 重试一次，仍失败按 `original` 记录（在 NORMAL 集合内，不生成事件，导出语义=原画）；范围中段的解码失败仍保留 processing_failed（那是真问题，值得复核）。**已分析的旧素材要重新跑一次分析才会清掉这类尾帧事件**（replay 复用存储记录，不重解码）。

### P3 补充 5（2026-11-07）：人物分析退出工具栏，复核上时间轴

用户点名"分析任务行占整栏工具栏多余、检查面板也多余，改时间轴交互"。落地：① #auto-identity 工具栏整行删除，压缩为 cut-toolbar 右下的**小徽标**（分析中=点击取消；有待检查=「待检查 N」点击进入复核；平时隐藏）——大进度仍由换脸结果画布上的阶段卡承担；② 复核改**时间轴决策条 #review-pop**：点片段上的黄色标记 → seek 到事件 + 就地弹出（‹ 2/5·身份待定·时间 ›，人脸候选 chips + [选人物][确认][忽略误检][保留原画] + 全部位置…），不再 showInspector 整栏接管；Esc/× 结束；「全部位置…」才进入旧面板（批量/列表保留为高级路径）；③ 入口迁移：重新分析人物/停用自动恢复→人脸轨右键；onboarding target 改指 #auto-chip。测试：test_identity_review_ui 改断言时间轴流（panel 模式单独测）、test_contextual_onboarding 节点改 auto-chip，13/13 通过，浏览器截图验收弹条定位/预览联动。

### P3 补充 6（2026-11-07）：小地图蓝框与实际视野对不准，已修

用户报"小地图显示的画面与预览窗不完全对应"。两处根因（app.js updateRegion）：① **人脸聚焦模式下每面板用独立 `_faceT` 变换**，蓝框却按共享 pz.ox/oy/scale 计算——聚焦/缩放时框与实际视野脱节；② **画布位图停留在改尺寸前的旧分辨率**（缩放中不重绘），fit 是位图像素却按新面板尺寸折算，且缩略图重画 key 不含面板尺寸（尺寸变了缩略图不刷新）。修复：effT() 解析画布当前实际 transform（_faceT 优先），fit 乘位图→面板折算系数（kx/ky），key 纳入面板尺寸。浏览器三态探针（fit/放大 3×/聚焦）验证蓝框与实际视野推导值误差 <2px，13/13 测试通过。

### P3 补充 7（2026-11-07）：聚焦失效 + 滚轮刻度，已修

① 用户报"聚焦模式好像失效"。根因不是检测器：序列预览管线的脸框字段叫 `rect`，聚焦代码 `faceFocusBox` 找的是旧检测链的 `align_rect`/`x,y,w,h`——字段不匹配→框列表恒空→永远回退整幅 scale(1)。修复：faceFocusBox 兼容 `rect`（[l,t,r,b] 帧像素）。实测：anntluv 草稿手算目标倍数 2.05 vs 画布实际 scale(2.04982)。特写素材脸已撑满卡片时聚焦倍数天然≈1（max(1,…) 钳制），属几何上限不是 bug。② 用户报"滚轮刻度太大"：滚轮从固定 15%/格改为指数平滑 `exp(-deltaY*0.001)`（一格 ≈±10%，触控板小增量细步进，Firefox 行模式 ×33 折算），±按钮保持 1.25/次。

### P3 补充 8（2026-11-08）：两页职责重定 + 片段页删除 + 参数归位

用户重定职责：**检测页保留**（全部检测参数唯一去处）；**人物页改为「多人换脸」专用**（默认单人档只换主角，出现多人才启用）；**片段页删除**（其自述用途"标出无脸片段 + 圈不换脸的段"已被时间轴完整覆盖：无脸区间落 originalRanges 画在视频轨片段底边，手动圈段用右键保留原画+拖拽修剪）。

已落地：
① **片段页删除**：页签 + #cut-panel/#cut-list DOM + renderLocalSettings + cut-row 样式（style.css/people.css 共 ~1.6KB）+ paintSelection/status 残留全清；app.js show() 的 cut-panel 分支与白名单移除；setEnabled 不再接管检查器；测试改走引擎命令验证「恢复项目设置」的撤销语义。检查器 4→3 页签（合成/检测/人物）。
② **参数归位**：检测分辨率（原全局设置）与人物匹配阈值（原人物页折叠）搬进检测页，保留原 id 与事件绑定，JS 几乎零改动；人物页的「高级识别设置」折叠删除、改为每次渲染同步阈值状态。
③ 问题轨去掉文字标签（短区间文字必被裁断），信息只留悬停提示与点击详情。
待做：人物页单人/多人档（默认空，体检出多人时提示启用）、无脸保留条加粗区分。

### P3 补充 9（2026-11-08）：人物页单人/多人档 + 问题轴降饱和

用户定的职责：**人物页 = 多人换脸专用**；默认单人档只换主角（出现最多的人），出现多人才启用。落地：
① **单人/多人档**（App._multiPerson/_setMultiPerson，文档字段 multiPerson，validate 直通）：单人档（默认）人物页不渲染「识别当前画面中的人物 / 添加替换人物 / 人物归属选择器」，只留主角卡 + 一个安静的「多人换脸」入口；体检候选里存在第二个"出现量可观"的人（≥主角 15%）时，该入口升级为「还检测到 N 个次要人物 · 一起换？」提示。多人档才长出多人控件，并给出对称的「只换主角」回退出口（已绑定关系保留）。说明文案随档位变化。真实视频实测两档按钮集符合预期，13/13 测试通过。
② 问题轴实心色块**降饱和**：opacity 黄/红 .9→.62、蓝 .75→.45，悬停恢复不透明（保留色相辨识，不再刺眼）。
③ 顶栏五个按钮（播放切换/五官校正/三栏/上下两栏/导出）**改为常驻**，空态不再隐藏——布局切换与导出入口在空态下也可用。

### P3 补充 10（2026-11-08）：进度条跑完却卡在"正在检查"——三个真 bug

用户报"工具栏进度条跑完了，但预览页还卡在正在检查；预估时间过长且不随进度更新"。实证三个独立缺陷：
① **进度语义错位**：`done/total` 只统计检测(analysis)阶段，之后的 references / repair 两阶段不更新它——`done==total` 时任务仍在跑（实测僵尸 job：`23407/23407` 但 `phase=repair, status=running`）。修复：引入跨阶段统一尺度 `progress`（analysis 0-70 / references 72 / repair 78-100 / complete 100），`recover_identity_gaps` 的 `tracked_gaps` 回调补上计数以支撑 repair 阶段进度；`identity_plan.result()` 白名单补 `progress` 字段（漏了这一条导致前端拿不到值）。前端 `_percent` 改用 `state.progress` 优先。
② **僵尸 job 永久占位**：服务重启后 job.json 仍写 `running`，新进程 STOPS 里没有对应句柄，`start()` 每次发现"同素材有 running job"→ cancel→报"旧的自动处理正在取消，请稍后重试"，**那条素材此后永久 409**。修复：`start()` 里主动清扫"job.json 标记 running 但本进程无 STOP 句柄"的死任务，标为 cancelled。
③ 预估时间不更新：随 ① 一并解决（百分比不再提前到 100，剩余时间推算才有意义）。
实测：11351 帧素材 progress 0.3→25.8 单调递增，阶段语义正确。

### P3 补充 11（2026-11-08）：双任务进度不同步 + replay 进度缺失

用户报"merge 预览显示完成了，剪辑区工具栏还在识别人物"。排查：导入素材是**串行两步**且各自独立更新 UI——① `CutEditor.scanPeople()`（工具栏「识别人物 N%」人物粗扫）→ 完成后才启动 ② `AutoIdentity.startSurvey()`（阶段卡「正在体检 N%」）。缺口：`CutEditor` 只暴露 `scanning()` 且**只查无脸扫描**（漏人物粗扫）、粗扫条的复位只在 `analyze()` 内部调用，**AutoIdentity 完成时不碰它**→特定时序下（页面切换/路径校验提前 return）条会残留成静态「识别人物」。修复：新增 `CutEditor.resetScanBars()` 复位钩子，AutoIdentity 两处 finally（survey/正式）都调用；`scanning()` 改为覆盖两种扫描。
附带发现并修复：**replay 路径的 L2 恢复没有进度**（`progress=check` 纯取消检查），导致重放时 `progress` 为 null——补 `_replay_progress`（78-100% 区间，与全量路径同尺度，注意本地 `check()` 是无参函数）。

### P3 补充 12（2026-11-08）：导出卡在"正在核对原视频帧数与剪辑范围…"

根因：`WorkspaceProject.inspect()` 逐素材调 `POST /sequence/assets`（`probe_asset` → `video_info` → **ffprobe**）。用户的素材在 `\NAS\...` 网络盘上，ffprobe 读元数据时可能长时间无响应；而 `subprocess.run(timeout=30)` 的超时**只对进程生命周期有效**，进程卡在内核 IO 等待时仍"活着"，超时不触发 → 前端 `await` 永不返回 → 状态栏永久停在核对中。
修复三处：① 新增轻量端点 `POST /sequence/assets/verify`——只比指纹（纯 stat），不跑 ffprobe；`inspect()` 改用它（实测 NAS 素材 **0.0s**，此前会卡住）。② `video_info` 的超时改为 60s 并捕获 `TimeoutExpired`/`OSError` 转成可读错误（"读取视频信息超时（素材可能位于网络盘且响应缓慢）"）。③ 前端 `_inspectVideo` 加 90s 兜底 Promise.race，任何卡死都给出明确提示而非无限等待。
