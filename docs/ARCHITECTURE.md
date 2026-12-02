# 项目架构

本文面向开发者，描述 `ui-dark` 上已核实的代码结构。首版核对基线为 `8b64c77`；这是代码走查，不是端到端验收。历史设计稿、演示和未跟踪文件不作为功能已交付的依据。

## 入口与模块职责

```mermaid
flowchart LR
    Desktop[Qt 桌面] --> Training[训练核心]
    Browser[浏览器] --> Gateway[Web 网关]
    Gateway --> MergeStudio[MergeStudio 合成工作台]
    Gateway --> Gallery[脸册]
    Gateway --> Monitor[独立训练监控]
    Monitor -->|启动与状态管理| Training
    Training -. 模型产物 .-> MergeStudio
```

| 模块 | 职责和代码入口 |
| --- | --- |
| 桌面端 | [`ui/start.py`](../ui/start.py) 启动 Qt 应用，[`ui/ui.py`](../ui/ui.py) 组装各工具页。桌面训练页可启动训练子进程。 |
| Web 入口 | [`WebUI/launch_gateway.py`](../WebUI/launch_gateway.py) 启动网关，[`WebUI/gateway.py`](../WebUI/gateway.py) 路由和转发请求。[`WebUI/launch_center.py`](../WebUI/launch_center.py) 是控制中心的启动入口。 |
| 服务管理 | [`service_launcher.py`](../WebUI/service_launcher.py) 按需启动可托管服务，[`service_registry.py`](../WebUI/service_registry.py) 记录服务地址与进程信息。控制中心不直接启动或停止训练；训练进程内嵌的看板也不能由网关单独启动。 |
| 训练 | [`mainscripts/Trainer.py`](../mainscripts/Trainer.py) 执行训练，[`models/`](../models/) 提供模型实现。Web 侧的独立监控由 [`monitor_server.py`](../WebUI/monitor_server.py) 提供，训练启动和停止请求由 [`training_launcher.py`](../WebUI/training_launcher.py) 处理。 |
| 脸册 | [`service_host.py`](../WebUI/service_host.py) 承载网页脸册服务，入口实现见 [`tools/faceid_browser.py`](../tools/faceid_browser.py)。脸册面向本地人脸数据集，和 MergeStudio 的合成项目是不同工作入口。 |
| MergeStudio | [`MergeStudio/ui/`](../MergeStudio/ui/) 负责编辑界面与交互，[`api/server.py`](../MergeStudio/api/server.py) 组装 API，[`core/`](../MergeStudio/core/) 承载项目、分析、预览和导出的业务逻辑。 |

## MergeStudio：从导入到导出

1. **导入。** [`media-loading.js`](../MergeStudio/ui/js/media-loading.js) 负责前端素材导入；[`routes_project.py`](../MergeStudio/api/routes_project.py) 提供项目打开及模型加载相关接口。视频素材和模型各自加载，不是项目文档本身。
2. **分析。** [`routes_analysis.py`](../MergeStudio/api/routes_analysis.py) 提供分析任务启动、状态、取消和结果查询，以及修复预览、应用和撤销接口。分析结果与最终导出决策不是一回事，不能假定每种结果都会自动应用到导出。主检测器整帧漏检而无脸扫描看到过脸时，[分析主循环](../MergeStudio/core/analysis_jobs.py)当场用另一把检测器（RetinaFace_10g）重检一次，检出后身份仍按正常阈值判定，帧证据记 `scan_retry`；没有扫描证据时与旧版行为一致。分析完成后，成簇的「像目标却不达阈值」的未匹配脸会以 `referenceHints` 提示补参考——补参考后机器逐帧各自重判，不是整组认可。检测框进关键点器之前过一道几何门槛（[detector/plausibility.py](../MergeStudio/core/detector/plausibility.py)，由 `detect_evidence` 套在检测器上）：双眼间距/框宽须在人脸量级、检测五点须摆成脸；纹理误检框（渔网袜类）因此不再进标点/特征，也不再把「有一张好脸+一个垃圾框」的帧毒化成 alignment_failed（已实现；32501 帧基准素材重放实测 alignment_failed 预计 −55%，≥0.25 真脸零拦截）。检测分数与最小边过滤仍归检测器自己的 `threshold`/`min_face_size`，身份判定阈值不涉及。
3. **预览。** [`routes_preview.py`](../MergeStudio/api/routes_preview.py) 提供取帧、对齐和模型预测相关接口；[`workspace-project.js`](../MergeStudio/ui/js/workspace-project.js) 管理项目编辑状态，并在序列预览时按当前片段切换素材。
4. **导出。** [`routes_export.py`](../MergeStudio/api/routes_export.py) 在处理项目导出时编译项目计划，按请求进入序列或普通导出流程，并提供状态、取消和下载接口。预览与导出是不同调用链，修改合成规则时应分别验证。

人物分析由 [顶栏入口](../MergeStudio/ui/js/auto-identity.js) 显示任务进度并打开详情。收起详情时任务继续运行，取消操作位于进度条旁。分析结果可进入 [审阅页](../MergeStudio/ui/js/review-page.js)，其中列表和时间轴共用片段定位及决定记录。

**分析记录与收尾（已实现）。** 首轮诊断记录每 32 帧提交一批，进入后续阶段前提交最后一批。分析与身份重放在证据和几何更新提交后，共用同一数据库连接，按帧键分批读取并回写 `records`，同时累计帧状态。收尾事务期间，其他连接仍能读取已提交的前序结果。收尾提交后，所有更新后的帧一起可见。提交前取消或失败只回滚收尾，完成状态在提交之后发布。收尾沿用连接默认的 5 秒锁等待。

**身份特征会话（已实现）。** ArcFace 按线程选择设备，CPU 和 CUDA 会话分别按需创建并复用。人物分析线程可在参考处理已创建 CPU 会话后使用 CUDA；未申请 CUDA 的线程使用 CPU，CUDA 初始化失败时回退 CPU。模型和裁剪版本不变。

**入口页训练（已实现）。** 网关看板卡片列出工作区各模型目录中的训练检查点。上次续训目标在列表中时排在首位，其余按保存时间排序。确认所选模型后，网关通过训练启动器恢复训练，前端再打开看板。训练启动器使用该目录记录的训练数据和设备参数，缺少记录时使用默认工作区数据目录。已有其他模型在训练时拒绝切换。

轻量人物分析在当前任务内缓存首轮已计算的裁剪特征，补算时只有形状、类型和像素摘要完全一致才复用。缓存最多保留 8,192 个向量，补算完成后释放，未命中仍使用当前任务的特征会话。

**身份恢复的运动计算复用（已实现）。** 全量人物分析和身份重放在轨迹恢复与短闪断恢复之间共享同一任务内运动缓存（`MotionCache`，由 `analysis_jobs.analyze` 与 `identity_plan._replay` 各自创建，并在 gaps 阶段后释放）。只有帧标识、方向、灰度图像素摘要和缩放后的两组关键点完全一致，才复用同一次运动判断；原图、轨迹和身份判定都不进缓存。镜头边界与多人冲突仍由各阶段各自判断。

轻量人物分析在连续的已确认跟踪帧上，用单个后台线程提前计算相同的双向运动判断，并写入该任务的运动缓存。后台队列有界，队列满时由恢复阶段正常计算。恢复仍读取源帧并校验像素和关键点，缓存未命中时沿用原有判断；任务结束或取消时关闭线程。

### 工程归档

工程归档使用 `project.merge.json` 清单，目标视频放在 `dst/`，分析快照、无脸扫描证据和人工修复记录放在 `analysis/`，成片可放在 `exports/`。清单保存相对路径与文件 SHA-256。导入会创建新的本地项目和分析任务 ID，并重新计算搬迁后的分析签名。检测或特征模型版本变化时，该素材需要重新分析。导入后的项目直接引用归档里的视频。

网页后端通过 `/api/project-archives` 访问本机工作区内的固定工程库。创建归档使用已保存的项目 ID，预览与导入使用归档 ID。「换脸」的固定图标栏只负责工具导航。可调宽度的中栏左边是集合，右边的浏览器分组显示带封面的项目和独立视频。单击项目或视频在原画区直接预览，项目预览按剪辑顺序连续播放源视频区间。双击项目打开项目时间线，双击视频或收藏片段选择导入方式后追加到时间线。操作底部时间线或按 Esc 结束浏览器预览。项目模型在右侧检查器，剪辑工具和时间线横跨底部。

浏览器可在卡片与列表模式间切换，并在本机浏览器中记住模式。列表模式上方的素材胶片条和下方的条目表格可拖动分隔，条目可按名称或媒体时长排序。浏览器和审阅条目使用相同的两种灰色行底色，项目选中描边沿用时间线片段的黄色。

项目右键菜单通过 `DELETE /api/projects/{id}` 将项目文档移到 Windows 回收站。视频文件、资源库登记和收藏保留，回收站还原项目文档后可重新打开项目。删除标记防止旧窗口把已删除的项目重新保存到项目库。中栏集合导航的右键菜单可以从剪贴板导入视频，重新链接和草稿恢复在加号菜单的「素材与恢复」中打开。

中栏卡片和列表共用右键菜单，可选中项目或片段，在资源管理器中定位对应文件。右键片段可从当前选区新建项目，右键空白处可新建空项目。单击列表上方的片段胶片条可定位原画播放点，细线跟随播放。定位文件的接口仅接受本机同源请求，通过项目 ID 或视频索引 ID 查找文件。

项目库的 `/api/project-index` 维护逻辑文件夹、视频索引和收藏标记。视频以标准化源路径标识，新建项目以素材引用指向该源文件。F 收藏、U 取消收藏，仅在中栏浏览器的视频条目上生效。单击选中整段视频，拖动胶片条选中源视频的左闭右开帧区间。胶片条顶部的绿线标出已收藏的范围，点击绿线可重新选中该范围。「个人收藏」中的片段只显示和播放标记区间，并与原始条目共用同一个源记录。项目卡片通过 `/api/projects/{id}/cover` 读取首个可用剪辑画面，缺少可读素材时显示占位提示。

全局设置的「目录管理」通过 `/api/library/directories` 配置多个模型及视频源目录。添加、重新启用或访问已过期的扫描结果会触发后台扫描。模型库沿用原有默认目录，停用或移除目录后，已有项目仍可通过原模型 ID 解析原路径。视频扫描只读文件和预览所需的媒体信息，结果按路径与原有素材索引合并。手动导入、项目引用和收藏仍由项目索引保存。

「缓存清理」通过 `/api/library/cache` 查看内存与磁盘占用，并按类别清除生成的预览图像和缩略图缓冲。扫描结果、项目、模型、脸图和原始素材采用各自的存储流程。

本机路径导入可引用、复制或移动。复制与移动使用 `projects/<项目 ID>/media/` 保存项目素材，并记录副本的路径和指纹。移动在新路径写入项目后才尝试移除原文件，已有磁盘项目引用的素材须使用引用或复制。浏览器文件上传直接写入项目素材目录，引用和移动须通过后端可访问的本机路径选择文件。

### 人物分析模式

人物分析接口支持 `analysis_mode`。全量分析是默认模式。实验性的轻量分析仅在已有参考人物且没有导入 DFL 几何时跳过部分检测。连续三个完整检测帧确认同一个人后，使用光流重建随后两帧的几何，目标身份与下一次完整检测均通过验证后再保存。切镜、读帧失败、跟踪失败和人工设置会中断跟踪，暂存帧回到完整检测。分析任务按模式分别索引，诊断记录带有跟踪几何来源。全量分析和合成共用相同的逐帧数据格式。

轻量分析使用基于相邻帧差突变的切镜评分。若跟踪帧的相似度接近自动参考入选门槛，该帧回到完整检测，以降低标点差异影响整段参考扩充的风险。运动缓存每次按当前像素和当前人脸关键点生成键，不持有灰度图数组；同帧不同人脸分别计算，缓存条目按容量淘汰。

启用稀疏身份采样时，轻量模式在稳定单目标段最多暂存五个跟踪帧，由两端完整检测验证身份与几何。定期身份采样帧仍走完整检测。跟踪失效或端点不一致时补检暂存帧。轻量任务索引单独更新，重新分析时会生成新结果。

**验收状态（2026-11-30）。** 轻量模式仍为实验选项。端点核验版本在 5,395 帧样本上保留全量的全部匹配，较上一版轻量省约 38 秒。新增匹配及逐脸几何差异待复核。原图共享目前停留在隔离实验。详见 [分析优化验收记录](MERGESTUDIO-ANALYSIS-VALIDATION-2026-11-30.md)。

短闪断恢复先从帧记录找出可能组成同人物双侧锚点的连续窗口，再读取画面验证光流。窗口内保留所有参与一对一几何竞争的人脸，然后沿用原来的身份确认和恢复规则。

正式人物分析的轨迹恢复由单独的线程按源帧顺序预读一帧，使下一帧解码与当前光流计算并行。该阶段结束或取消后，线程退出，再继续后续阶段的读帧。

### 特征空间与阈值校准（已实现，2026-11 切换）

- **特征空间：五点对齐 112×112 + `w600k_r50.onnx`**（[face_embedder.py](../MergeStudio/core/face_embedder.py)）。裁剪来自 ceiling-lab 实验（已在重扫库 2.1 万张脸复现验证）；旧 `w600k_mbf`+整脸 128 只作五点失败时的回退。CPU 与 CUDA 会话按需分别复用，线程各自选择设备；分析跟随诊断设备，预览等未选择 CUDA 的线程继续使用 CPU。历史 CPU 单例设计已被此策略替代。重扫库实测 CPU 4 线程 46.6ms/张 vs CUDA 10.3ms/张，基准脚本 `work/ceiling-lab/bench_r50_session.py`。
- **参考重提**：人物参考在项目文档里存的是创建当时的特征空间；所有构造 `face_db` 的地方（[identity_plan.settings_for](../MergeStudio/core/identity_plan.py) 与 [project_document.compile_plan](../MergeStudio/core/project_document.py)）都经 [reference_vectors.document_reference_vectors](../MergeStudio/core/reference_vectors.py) 换到当前空间——按「素材指纹+特征版本」缓存在 `diag.ROOT/reference-vectors/`，从参考的 frame/rect 重定位提特征。重提失败（素材读不了、帧上找不到脸）直接报错让用户重新选参考，绝不把旧空间特征混进判定。
- **版本签名**：特征模型文件与裁剪方式都进 [identity_signatures.detector_versions](../MergeStudio/core/identity_signatures.py) 的 `arcface` 项（`{model, crop}`）。切换特征空间后旧分析按设计整片重扫（UI 已有提示），属预期行为。
- **阈值自动校准**：L1 用文档阈值建立锚点后，对「只用用户原始参考直认出（`assignment_source=reference`、清晰度≥60）」的脸取其对原始参考相似度的 0.5% 分位，夹在 [0.30, 0.50]，作为对仍未匹配脸的二次判定阈值；防漂移下限 0.25 不变（二次判定认出的脸对原始参考不足 0.25 仍拦回）。校准值写进 job 元数据（`calibrated_threshold`/`calibrated_population`/`calibrated_matched`），并出现在 `identity_plan.result`（`calibratedThreshold` 等字段）。实现：纯函数在 [identity_policy.py](../MergeStudio/core/identity_policy.py)（`calibrate_threshold`/`identify_with_floor`），接线在分析主循环与 L1/L2 重放（`identity_plan.calibrated_second_pass`），规则照 `work/ceiling-lab/levers/阈值按已认回脸校准` 与 `levers/换ResNet50特征模型/embed_r50.py` 两份实验的可运行实现。
- **自动参考选法（已实现，2026-11 切换）**：`identity_plan.enrich` 不再「按帧序取满 5 张」（旧法参考全来自开头同一角度），改为实验验证过的「分散取样 + 链式扩充」（规则照 `work/ceiling-lab/levers/参考链式扩充重选` 的 5 轮产品化变体，与 `work/ceiling-lab/eval_ceiling.py` 内置 multiround 同一套常量）：一级候选=用户参考高置信认出的脸（对本人原始参考 ≥ 局部阈值+0.1、清晰度≥60）；二级候选=运动轨迹证明过的脸（`assignment_source=track`，另过一道「对本人原始参考 ≥ 局部阈值」的门）；两级都按长相分散取样（与已有参考相似度 ≥0.75 的不算新长相，候选互相 ≥0.55 的同簇只取最清晰一张，每级最多 12 张，`identity_plan._pick_diverse`）；链式扩充最多 5 轮（实验结论：链式不收敛、轮数越多 `weak_outside` 越高，5 轮是产品化上限），候选门槛 max(局部阈值+0.1, 0.6)，链式判定中新认回且过了防漂移下限的脸才有资格当下一轮的锚；抬线（`identity_unmatched`→`auto_reference`）全程带防漂移下限 0.25（`identity_policy.identify_with_floor`），照旧。L1 全量分析与重放共用 `enrich`，改一处两处生效；轮数等常量在 `identity_plan` 模块顶部（`CHAIN_ROUNDS` 等）。
- **簇锚定二次判定（已实现，2026-11 切换）**：全部恢复源（邻帧/按线/延迟补算/阈值校准/闪断/几何）处理完之后，[identity_clusters.cluster_anchor_pass](../MergeStudio/core/identity_clusters.py) 对仍未匹配的脸做最后一次按簇整体判定。锚=「紧锚」：`assignment_source ∈ (reference, auto_reference)` 的已认回脸；track/continuity/neighbour/geometry 来源不当锚（实验证实松锚会把 track 自证当增益）。全片 `identity_vectors` 用 `analysis_jobs.auto_person` 同款贪心 leader 聚类（簇阈值 `CLUSTER_SIM=0.45`，常量在 `identity_clusters` 模块顶部，便于调整）；残差脸所在簇须同时满足：簇内紧锚 ≥3 张且占比 ≥0.5、紧锚同属一个人物（单人实验的收紧，多人同簇宁可不提）、该帧在 `face_data` 恰一张脸、同框无任何已认回脸（不限来源）、对本人物用户原始参考相似度 ≥0.25（防漂移下限照旧）。提为匹配的帧各写各的 `assignment_source=cluster_anchor` 与自己对锚的分数；analyze 与 `_replay` 都在 `recover_geometry` 之后调用（`recovery.cluster_anchor_faces`、`stage_timings.cluster_anchor`），并计为正式自动恢复来源（`recoveredBySource.cluster_anchor`）。规则照 `work/ceiling-lab/levers/簇锚定二次判定/c2_rescan.py`（重扫底座紧锚口径：段内 +30、同框双认 0、段外 +8/weak 5）。
- **纯向量快速重放与审阅联动（已实现，2026-12）**：当分析库内已保存 `identity_vectors` 与 `track_id` 且仅人物参考或阈值变化时，[identity_plan._replay](../MergeStudio/core/identity_plan.py) 默认走纯向量快速路径（不解码视频、不算光流）：按新参考重跑 L1 判定（保留 `manual` 与 `sequence_ignore`）→ `enrich` → [identity_tracks.reapply_saved_tracks](../MergeStudio/core/identity_tracks.py)（按已有 `track_id` 重新投票，保住 `track_sampled`）→ `calibrated_second_pass` → `cluster_anchor_pass` → 批量 `merge_evidence_into_records` 回写统计。审阅页（[identity-review.js](../MergeStudio/ui/js/identity-review.js)）提供「确认并加入参考」，把当前未匹配脸的已存特征直接加入人物参考（单步可撤销），随后自动触发快速重放，顺带救回全片同角度漏判。
- **局部修复消费期叠加（已实现，2026-12）**：[identity_signatures.analysis](../MergeStudio/core/identity_signatures.py) 不再包含 `repair_revision` 与 `corrections`，小范围重检/对齐修复不再作废整片人物分析；[identity_plan.faces_at](../MergeStudio/core/identity_plan.py)、`populate_database` 与 [identity_review.review](../MergeStudio/core/identity_review.py) 在消费期按源帧叠加 `alignment_corrections` 与 `repair_store`，保证预览、审阅与导出看到一致结果，且 `review_items._confirmed_repair` 在修复落盘后立即将 `queued` 转为 `applied` 放行导出。

顶栏「分析」在同一张卡上显示当前步骤、分析结果和操作。换脸素材会排队逐帧检查并复核运动模糊。缺少结果或检查中断时，可在分析卡继续并复用已有缓存。审阅页显示待审条目及其操作。人物匹配使用已有检查结果，并将分析摘要保存在项目素材中。

工具栏的资源库和模型库图标切换同一个中栏。[模型库](../MergeStudio/ui/js/candidate-models.js)沿用项目文档中的备选列表和人物绑定。中栏左栏与资源库同构：根节点「模型库」可收起，「范围」「分辨率」「模型架构」分组下展开筛选。列表支持按最近使用、名称和文件大小排序，可按个人收藏、脸图、分辨率及 DF／LIAE 架构筛选。浏览器记录成功加载或绑定的最近使用顺序。单击模型查看参数，显式选择加载、应用或加入备选。多人项目继续在人物卡片指定各自的模型。

已确认的人物与模型绑定后，预览中实际合成的人脸直接显示对应人物与模型；只有未匹配到人物的配角保留「分配模型」等待手动选择。全片同一人等只给模型、不给人物的模式按实际合成模型回落到唯一绑定该模型的人物。

[模型库 API](../MergeStudio/api/media_library.py)按模型目录 ID 提供参数、脸图和收藏接口。参数接口读取 DFM 输入尺寸，架构来自 ONNX 元数据、可识别的图结构或文件中标注的模型类型。缺少可靠信息时界面显示「未记录」。脸图和收藏标记存入工作区的 `merge_model_faces` 目录，供同一模型在各项目中复用。暂停后可在[合成预览](../MergeStudio/ui/js/model-face-capture.js)右键保存实际合成人脸为模型的展示图。序列预览结果里每张已合成的人脸携带实际应用的模型 ID，捕获时按输出帧几何裁切。

「多人物」显示已确认的人物、分析发现的候选及当前帧尚未归属的人脸。人物卡片从左栏备选模型中选择，显示「None」时保留原画。两人或以上绑定模型后，时间轴显示人物轨。工具栏的人物分析入口位于播放模式按钮左侧。

「原片播放」使用浏览器视频播放器，按时间线剪辑范围播放原画和原声，即使项目已绑定模型也一样。「逐帧预览」在每帧的换脸结果画好后推进播放头。审阅选中区间后，两种模式都在该区间内循环。

人物卡片的参考脸列表直接展开。新增参考的候选取自当前素材的原片帧，缩略图按源帧和检测框裁切，修复预览不提供候选。

人物卡片可通过悬停菜单或右键合并和删除。已确认人物沿用项目的合并、删除与撤销逻辑。分析候选可合并到已确认人物，也可与另一候选合为一张未绑定模型的人物卡片。

暂停在编辑预览中的一帧时，检测到的人脸可直接点框分配模型或忽略。已识别的人物按人物着色。未选择模型时，预览自动检测原片帧。

### 导出性能

导出建库时保存人脸关键点。分模型换脸、遮罩和合成使用这些记录来计算各自的对齐变换。CPU 遮罩处理对小尺寸腐蚀和膨胀按核半径留边，高斯模糊沿用固定留边以维持像素结果。

`identity_vectors` 表按 (frame_idx, face_idx) 建索引（[merge_diagnostics.ensure_vectors_index](../MergeStudio/core/merge_diagnostics.py)，消费方在跑 JOIN 前幂等补建）：缺索引时 SQLite 对每张脸全表扫特征向量，而每行是 ~7KB 的 JSON 特征串——基准素材实测一次 JOIN 74 秒、强制索引后 0.74 秒；恢复阶段（邻帧/按线/延迟补算）与导出建库的逐帧向量查询共享这一修复。邻帧复认阶段有独立进度标签（`neighbours`，占 72–74% 进度段），LazyFrames 的小间隔顺序读策略避免恢复阶段来回寻址。

序列导出把被「保留原画」区间切开的同一片段子行合回一趟（[sequence_export.py](../MergeStudio/core/sequence_export.py) 的 `_coalesce`）：每个片段只解码一次、换脸流水线只启动一次，合并行携带 `original_ranges`，这些源帧不写入导出人脸库（[identity_plan.populate_database](../MergeStudio/core/identity_plan.py) 的 `skip_frames`），换脸与合成都会跳过它们，导出画面即切帧原样。预览与审阅仍按切开的子行读取，不受影响。合成阶段（就地写回模式）跳过没有分配到脸的帧，不再「读出→原样写回」重压一次 JPEG；DFL merged/ 目录与并行编码管线仍逐帧产出。此前每个子行都从素材第 0 帧解码并重启换脸进程池，保护区间越多导出越慢，增长接近平方。

隔离片段导出可设 `MERGE_OVERLAP_ENCODE=1` 试用合成与编码重叠。DFL 合成帧或 PNG 中间帧按源顺序成批送给 FFmpeg，下一批可同时合成。普通导出与 JPEG 中间帧沿用串行编码。片段帧数校验、拼接和原声处理仍由片段及序列导出负责。实验默认关闭，真实项目的整体耗时待验证。

### 提取链与诊断开关

提取主路管道默认把 FFmpeg 输出从 rgb24 改传 NV12（每帧数据量减半），本地按 NV12 布局解码。两条提取路（解码线程与 FFmpeg 管道）收尾时拿容器标称帧数对账：差超过 2% 且至少 3 帧判「没跑完」，避免源片截断或解码中途死掉时产出缺一截的数据集还报「完成」。

诊断开关（默认关）：`DFL_DUMP_FACE_DIR=目录` 把每张脸实际送进合成的 pred/遮罩/变换矩阵落盘为 npz；`DFL_DEBUG_FACES=1` 每帧打「分配/实际换上/失败」计数。XSegLite 缺失、68 点关键点回退检测坐标系时合成日志会显式告警。

### 作为扩展件分发

MergeStudio 可以只发自己的代码（约 0.8 MB zip），复用深变已有的 `python\`（含 torch）、`modelhub\`、`ffmpeg\`、`core\`/`facelib\`/`DFLIMG\` 与模型库。打包入口是 [`tools/package_mergestudio_ext.py`](../tools/package_mergestudio_ext.py)，产物含 `MergeStudio/` + `安装.bat` + `说明.txt`。

关键约束：扩展件必须解压到深变根目录下一层（与 `main.py` 同级），因为共享资源按 `parents[2]` 向上解析；用户数据（项目、预览缓存）落在 `MergeStudio/workspace/`。`WebUI` 是可选依赖，缺省时 `/api/ui-status` 与 `/api/ui-launch` 降级返回而不是 500。打包排除规则、安装脚本步骤与已知陷阱（旧字节码、`netstat` 解码）见 [`MERGESTUDIO-EXTENSION-PACKAGING-2026-12-02.md`](MERGESTUDIO-EXTENSION-PACKAGING-2026-12-02.md)。

## 数据与文档边界

- **项目文档**保存可编辑的项目状态和素材引用；[`project_document.py`](../MergeStudio/core/project_document.py) 负责素材探测、校验、按版本保存与计划编译。浏览器本地草稿用于恢复编辑状态，不是素材或模型的备份。
- **分析任务、预览和导出**是独立处理环节。修改一个环节时，应核对它的结果是否需要写入项目、是否被其他环节读取，以及是否需要兼容旧项目。
- **历史记录**见 [界面设计记录](DESIGN.md) 和 [MergeStudio 管线审查](MERGESTUDIO-PIPELINE-AUDIT-2026-11-06.md)。它们记录当时的设计与发现，不替代对当前代码的核实。尤其不能仅凭审阅页或时间轴设计稿判断端到端流程已接通。

## MergeStudio 变更与恢复记录

逐次迭代、原始会话证据和当前差异见 [11 月 23–27 日变更日志](MERGESTUDIO-CHANGELOG-2026-11-23--27.md)。

维护此节时，记录改动日期、提交或验证过的副本、受影响的调用链和实际验收结果。日期和时间使用北京时间。主仓库的提交、隔离副本中的恢复成果与运行中服务的版本各自核对。

| 日期 | 变更 | 核实状态 |
| --- | --- | --- |
| 2026-11-24 | `cc6a292` 保存审阅页改造前的工作快照。`6f04fb8` 将无脸扫描改为逐帧覆盖，风险处用强检测复检，输出只作候选。`7e3800b` 统一审阅清单与决定记录。 | 已提交。审阅决定和导出前的拦截逻辑分别核对。 |
| 2026-11-25 | 在工作区实现主角确认、导出预检、主轨问题标记、同帧修复对比和单行工具栏。随后把剪辑选择改成打开时默认不选中，删除后清空选择。 | 历史工作区编辑。界面行为见 [11 月 25 日界面改造记录](MERGESTUDIO-UI-REWORK-2026-11-25.md)。 |
| 2026-11-26 20:04 | `8b64c77` 提交五步新手引导及其测试和文档。 | 该提交只更新了 8 个文件中的引导改动。其余文件沿用各自之前的已提交版本。 |
| 2026-11-26 21:33 | 主工作区在历史清理过程中被重置。21:10 保存的 Git 状态确认当时有 61 个已跟踪文件带未提交差异。 | 61 是有逐文件证据的范围。之后新增的差异与未跟踪文件的旧内容仍缺完整、可核对的快照。 |
| 2026-11-26 至 27 | 从 Codex、ZCode 和 DSH 的原始补丁、编辑脚本与检查点重建。第二版有 59 个已确认路径产生净差异。随后找到同帧修复身份处理和剪辑选择测试的原始编辑，第三版在此基础上补齐调用链。 | 第三版隔离副本通过 161 项前端测试和 20 项后端专项测试。独立服务成功加载页面、导入合成测试视频并返回预览帧。真实模型的换脸与淡入效果仍待浏览器验收。第三版恢复代码已在独立克隆复测，并按清单回填主仓库。运行服务的版本应在重启后另行核实。 |

### 恢复后的关键调用链

以下行为已在第三版隔离稿中接通。链接指向仓库中的对应模块，维护或回填时可按这些路径定位。

- **同帧修复对比。** [修复面板](../MergeStudio/ui/js/analysis-ui.js) 通过 [帧加载入口](../MergeStudio/ui/js/app.js) 和 [项目预览](../MergeStudio/ui/js/workspace-project.js) 请求 [序列预览 API](../MergeStudio/api/routes_sequence.py)。接口将配对的 `repairJob` 与 `repairPlan` 传给 [帧渲染器](../MergeStudio/core/sequence_preview.py)，再由 [预览身份处理](../MergeStudio/core/preview_identity.py) 叠加当前帧已保存和待应用的修复。预览和保存共用按锚点替换逻辑。预览校验素材、帧范围和修订号，缓存区分预案及画布尺寸。只有点击「应用修复」才保存。关面板时，[返回位置逻辑](../MergeStudio/ui/js/repair-return.js) 用片段实例判断回到哪一处，同一素材重复使用时尤需验证。
- **主角确认与导出预检。** [主角确认逻辑](../MergeStudio/ui/js/confirm-primary.js) 按当前帧的有效人脸决定一键确认或先点人。确认写入人物绑定，可撤销。[导出界面](../MergeStudio/ui/js/export-flow.js) 在设置页显示主角、扫描或审阅阻塞项，「去预览确认」返回对应入口。[合成反馈](../MergeStudio/ui/js/preview-feedback.js) 把失败原因和重试留在合成窗。
- **切帧与时间轴。** [帧加载入口](../MergeStudio/ui/js/app.js) 先显示原帧。请求原片几何时，合成帧使用同一源尺寸和 JPEG 质量，遮罩以外沿用原帧像素。淡入期间，原帧覆盖层跟随合成画布的位置和缩放，人脸加载动画在最上层。项目级取帧序号在素材切换开始时更新，并传给底层画面加载，防止旧请求在新素材打开期间提交。局域网 HTTP 缺少 `crypto.randomUUID()` 时，使用 `getRandomValues()` 生成预览进度请求 ID。[剪辑模型](../MergeStudio/ui/js/cut-sequence.js) 打开时默认不选中，删除后清空选择，显式选择后仍能编辑。
- **服务空闲判定。** [服务宿主](../WebUI/service_host.py) 在预览、导出、人物分析、无脸扫描或修复预检仍有工作时继续运行。闲置退出前清理所属登记，供 [启动器](../WebUI/service_launcher.py) 冷启动下一实例。启动与登记表各用独立的跨进程文件锁。登记表在锁内完成读取、更新和原子替换，避免不同服务同时登记时丢失条目。
- **维护验证。** 预案传递和预览进度见 [后端专项测试](../MergeStudio/tests/test_plan_preview.py)。导入、修复对比请求与导出门禁见 [单视频流程测试](../MergeStudio/tests/test_single_video_flow.cjs)，画面切换与重试见 [帧加载测试](../MergeStudio/tests/test_media_loading.cjs)，无选中状态和撤销见 [剪辑序列测试](../MergeStudio/tests/test_cut_sequence.cjs)。隔离稿的 UI 检查仍有 11 条既有报告，其中一条来自注释里的 `!important`。

### 后端缺口回填

- 审阅接口用 `absent` 表示尚无扫描证据，用 `partial` 表示逐帧扫描或长无脸段复核尚未完成。导出设置页消费同一份门禁结果。后端对有换脸任务的导出执行门禁，全原画计划可直接导出。重扫先清除该素材的证据和检查点，并使预览缓存失效。
- 已保存的修复覆盖完整事项且区间内没有未解决的身份事件时，审阅清单和导出预检按「已处理」计算。撤销修复后从项目保留的原决定重新计算。无脸区间仍作为候选。
- 无脸扫描逐帧复核同一镜头内的[运动模糊](../MergeStudio/core/motion_blur.py)。复核检查画面多处的方向性拖影。较弱的信号需要在两个图像尺度上出现，并得到相邻帧的印证。极短漏检也可通过前后人脸位置复核局部模糊。审阅页只自动跳过有证据的连续帧。已有的整段人工决定优先。扫描缓存记录复核版本和匹配区间。旧缓存可在「运动模糊」页单独补跑复核。审阅选中片段后在区间内循环播放。
- [审阅清单](../MergeStudio/core/review_items.py)把仅凭两侧检出人脸推断的短空档列为「待定」。[身份复核](../MergeStudio/core/identity_review.py)沿用人物分析的光流轨迹。约 0.8 秒以内的身份缺口两侧须匹配到同一换脸目标，且每个待检查帧中都有同轨迹的人脸，才归入「闪脸」。缺少轨迹的旧分析仍可审阅。已手动标记或确认补全的事项沿用已有决定。
- 复核归组：同镜头内同原因、间隔不超过两帧、整组不超过一秒的异常合成一条审阅事项，实际异常区间记在 `members`。审阅页的循环播放覆盖整组；「保留原画」等决定只作用于成员区间，组内的正常帧不受影响。审阅页「待定」页签提供「全部保留原画」批量动作，一次可撤销命令覆盖当前列出的全部待定事项。
- 更换参考脸后，[身份计划](../MergeStudio/core/identity_plan.py) 复用现有分析库执行轨迹、邻帧、补算和几何恢复。已发布的旧计划在新任务失败或取消时仍可读。

### 回填与后续维护

按 [工作区操作约定](../AGENTS.md) 保存已暂存、未暂存和未跟踪的工作内容。历史改写前先验证独立备份，再在拥有独立 `.git` 的可丢弃克隆执行。功能回填前核对主仓库有无后续改动，按审核过的文件清单合并。上线验收应在实际服务验证素材导入、首次切帧、确认主角、同帧对比、导出预检和快速刷新，再记录上线提交与验收结果。
