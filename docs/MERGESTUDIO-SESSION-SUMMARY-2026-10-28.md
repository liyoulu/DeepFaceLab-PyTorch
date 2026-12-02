# MergeStudio 阶段总结 · 2026-10-28

**一句话**：把"人工复核决定"从**分析期的输入**改成**消费期的叠加层**，用一段真实视频把整条链路跑通、量出六项指标，并顺手做了约 22% 的导出提速；交互上补齐了异常面板的三个动作和"看着能点"的候选框。

> 状态：批次 A（地基）、B（交互）已落地并通过真实浏览器验收；批次 C 的样片、真值、指标工具已就绪（单人素材六项指标已跑通、门禁通过）；多素材队列与正式 8002 发布**尚未开始**。

---

## 1. 为什么改

旧实现里，"机器算出来的结论"和"人做的决定"混在一起，导致三类用户劳动被静默作废：

| 现象 | 根因 |
| --- | --- |
| 换一个 DFM，整片身份结论作废 | DFM 文件版本被算进身份签名 |
| 面板上确认一处人物，立刻要求重新分析 | 手工修复版本号也被算进身份签名 |
| 换素材后"保留原画"无声消失 | 重新链接时直接清空人工区间 |

判定"换得对不对"也因此缺证据：确实存在"预览看起来修好了、导出又闪回原脸"的可能性，而没有数字能证明或否证。

## 2. 三处结构改动

### 2.1 三层签名（新增 `identity_signatures.py`）

一份决定只因为它真正依赖的东西变了才过期：

| 层 | 收什么 | 变了做什么 | 成本 |
| --- | --- | --- | --- |
| `analysis` | 源文件 stat、检测器/标记器实现与权重、ArcFace、几何参数、检测角度、DFL aligned | 重跑逐帧检测 + 特征 | 分钟级 |
| `policy` | 人物参考与特征、模型绑定、全局/局部阈值、忽略框、人工确认 | 用已存特征重算判定 | 秒级 |
| `composition` | DFM 文件版本、其余合成参数 | 只重做合成 | 秒级 |

配套：`validate()` 只校验 `analysis` 层；`policy` 的变化在**消费期**生效。

### 2.2 人工决定层（新增 `identity_decisions.py`）

规矩一条：**分析结果只读，人的决定盖在上面**。

- 记录写进项目文档（`asset.identityIgnored` / `asset.identityConfirms`），**逐帧**存 `{frame, rect}`；
- 由 `compile_plan` 塞进任务单，预览与导出调用**同一个** `apply()`；
- 匹配用 IoU + 歧义保护：分不清就不套用，并记进 `unresolved`；
- 忽略只作用于选中的框，**不会把整帧判成没有人脸**。

### 2.3 导出可审计（唯一触到主链路的改动）

原来序列导出创建了自己的诊断任务，但**逐帧证据从没写进去**（`diagnostic_job_id` 没传下去）。现在
`routes_export → run_sequence_export → run_segment_export → run_export_pipeline` 一路传到底，
导出会把自己的逐帧决定落盘，可以和预览逐帧比对。

## 3. 交互（批次 B）

- 异常面板三动作：**这段保留原画 / 忽略选中的框 / 确认选中框的人物**，外加"同类事件批量"；
- 候选框**画在预览图上**（百分比绝对定位），点图选框；确认与忽略都只作用于选中的框；
- 人物卡显示"还有 N 处需要检查"（按事件的人物归属聚合，不是参考张数）；
- 所有动作走 `cut-editor.js` 的命令层，因此**可撤销**；
- 重新链接素材不再清空人工决定，改为保留 + 标 `identityDecisionsStale`（并按新素材帧数过滤）。

## 4. 性能

先加**分阶段计时**（`segment_export._report_timings()`），再按数据优化。

| 配置（同一段 900 帧、同一份计划） | 总耗时 | 相对基线 |
| --- | --- | --- |
| 基线：原代码 + 中间帧 png + 2 worker | **277 s** | — |
| 批量读（`faces_at` 去掉每帧 `job.json` 与逐脸查询） | 265 s | −4.3% |
| + 中间帧 jpg（产品默认） | 256 s | −7.6% |
| **+ 整段只开两次库**（`populate_database` 复用连接） | **217 s** | **−21.7%** |
| + worker 2→4（产品默认本就是 4） | ≈200 s | −28%（其中一半不属于代码优化） |

阶段分解（2 worker / 265 s 那次）：

| 阶段 | 秒 | 占比 |
| --- | --- | --- |
| 合并（warp + 调色 + 融合） | 83.1 | 31% |
| 换脸推理（DFM） | 79.9 | 30% |
| 读计划建库 | 35.0 | 13% |
| 遮罩推理（XSeg） | 26.7 | 10% |
| 编码 / 切帧 | 29.5 | 11% |

**TensorRT 的结论：现在不建议装。** 实测 XSegLite 在 CUDA 下 **6.95 ms/次（144 fps）**，
而遮罩阶段 26.7 s 里只有约 9 s 是推理，其余是裁剪/缩放/掩膜后处理；这台机器还**没有 TRT 运行时**
（ORT 报缺库，回退 CPU 58.6 ms）。即使装上，收益约 5–10%，代价是 engine 绑 GPU+驱动版本、
每个 DFM 首次编译数分钟、以及又一层 DLL 依赖。

## 5. 真实验收

### 5.1 样片

源素材是 AV1 / 1920×1080 / 29.97 / 13367 帧 / 446 s（CFR），AV1 不能直接进 MergeStudio，
全部样片先转 H.264 CFR。抽帧实测：

| 样片 | 实测 | 用例 |
| --- | --- | --- |
| `mixed-00-30` | 900 帧 / 720p / 30fps；抽 30 帧：27 帧 1 张脸、2 帧 2–3 张脸 | 单人多镜头；帧 90/120 是误检 |
| `双人片段-00-20` | 600 帧；抽 20 帧**全部** ≥2 张脸（最多 4） | 同框：只换目标 |
| `身份G-00-20` | 600 帧；14 帧 1 张脸、6 帧 2 张脸 | A/B 交替里的 B 素材 |

### 5.2 单人素材实跑（900 帧，DFM = 身份D）

- 分析 **76.1 s**（CPU），恢复 9 处 / 17 张脸，产出 **32 处事件**；
- 单帧预览（0 / 450 / 899）三帧都判到 `person-A`；
- 真实导出 **217 s**（2 worker）/ **≈200 s**（4 worker），输出 900 帧 720p；
- 导出登记了自己的诊断任务 → A7 接线生效（改之前该字段是空的）。

### 5.3 六项指标（900 帧全比对，门禁通过）

| 指标 | 值 |
| --- | --- |
| 误换 B | 0（本段无 B，不适用） |
| 换掉非目标人物 | **0** |
| 同一块区域被合成两次 | **0** |
| 多处合成（信息项） | 4（片头拼贴，同一人多格） |
| A 闪断 / 未检出 | 212 / 28 |
| 保留原画比例 | 0% |
| **预览/导出逐帧决定差异** | **0 帧** |

门禁脚本 `tools/identity_truth_eval.py` 的失败条件：`swapped_non_target`、`duplicate_swaps`、
缺导出证据、真值覆盖不全，任一 >0 即退出码 1。

### 5.4 交互验收（Playwright + Edge，隔离实例 18131）

| 步骤 | 结果 |
| --- | --- |
| 事件 / 候选框 / 人物归属 | 32 / 26 / 8 |
| 人物卡 | "还有 8 处需要检查" |
| 图上候选框 | 2 个，点选后选中 1 个 |
| 忽略选中的框 | `identityIgnored: 1`，其余事件不受影响 |
| 撤销 | 归零 |
| 确认选中框的人物 | `identityConfirms: 1`（带 personId + 模型） |
| 这段保留原画 / 批量 | 1 段 / 14 段 |
| 页面 JS 错误 | 0 |

## 6. 两个"看着像 bug 其实不是"

**① 同帧多处合成 = 分屏/画中画构图。** 第 64 帧：左格 `[-8,119,120,248]`、中间格 `[480,129,723,360]`，
IoU = 0.00，两框相距很远，且两张都判成 person-A。判据统计：IoU≥0.5 的 0 帧、部分重叠 0 帧、
两处不同位置 63 帧。所以真 bug 的判据改成"同一块区域被合成两次"，"一帧合成几处"降级为信息项。

**② 导出"含脸帧"比计划少 118 帧 = 统计口径。** 计划侧会保留"对齐失败"的检测（提醒这里有脸但用不了），
导出侧只看能进 `face_data` 的脸。两边对"这一帧不换"的判断一致。指标工具因此改为：
**有没有脸看计划侧，换没换看导出侧**（修正后闪断 212 / 未检出 28，此前误报成 94 / 146）。

## 7. 证据图

### 7.1 分屏：同一画面两格各一张脸（第 64 帧）

![第 64 帧两格各一张脸](merge-real-2026-10-28/evidence/diag-frame64-source.png)

### 7.2 片头拼贴：同一位演员出现在三格（第 103 帧）

![第 103 帧三格同一人](merge-real-2026-10-28/evidence/diag-frame103-source.png)

### 7.3 导出后的同一帧（换脸结果）

![第 64 帧导出结果](merge-real-2026-10-28/evidence/diag-frame64-export.png)

### 7.4 异常面板：三动作 + 图上候选框

![异常面板](merge-real-2026-10-28/evidence/ui-panel.png)

## 8. 改动文件索引

**新增**

| 文件 | 作用 |
| --- | --- |
| `MergeStudio/core/identity_signatures.py` | 三层签名 + `stale_layers()` |
| `MergeStudio/core/identity_decisions.py` | 人工决定 normalize/apply/匹配 |
| `MergeStudio/tests/test_identity_signatures.py` | 10 项：三层互不串 |
| `MergeStudio/tests/test_identity_decisions.py` | 14 项：忽略只碰选中框、歧义不套用 |
| `MergeStudio/tests/real/*` | 样片清单、抽帧探测器、分析/导出运行器、双合成诊断、真值 |
| `tools/identity_truth_eval.py` | 六项指标 + 门禁 + 真值模板 |
| `docs/MERGESTUDIO-DECISIONS-2026-10-28.md` | 设计与实测记录 |
| `docs/merge-real-2026-10-28/*` | 浏览器验收脚本、结果、截图、证据图 |

**修改**

| 文件 | 改了什么 |
| --- | --- |
| `core/identity_plan.py` | 签名分层、`policy_for`、`validate` 只认分析层、`faces_at` 支持 current policy / decisions / 共享连接、`populate_database` 整段复用连接、`events()` 带 personIds/candidates/actions、`_job_meta` |
| `core/project_document.py` | 任务单携带 `identity_decisions` / `identity_policy`；新增 `_review_row()` 校验 |
| `core/sequence_preview.py` | 预览按当前策略与人工决定消费 |
| `core/export_pipeline.py` / `sequence_export.py` / `segment_export.py` | 透传 decisions/policy/diagnostic_job_id；新增阶段计时 |
| `api/routes_export.py` | 导出把自己的诊断 ID 传给 pipeline |
| `core/merge_diagnostics.py` | 标签补 `manual_ignored` |
| `ui/js/auto-identity.js` | 三动作 + 批量 + 候选框 overlay + 人物问题数 |
| `ui/js/cut-editor.js` | 新增 `ignoreIdentityBoxes` / `confirmIdentityBoxes` 命令 |
| `ui/js/app.js` | 人物卡显示剩余问题数 |
| `ui/js/workspace-project.js` | 重链接保留人工决定并标 stale |
| `ui/index.html` / `ui/css/people.css` | 面板按钮与候选框样式 |
| `tests/test_identity_plan.py` | 契约更新 + 3 条新用例（参考变更即重算、同策略重算稳定、人工决定不改计划） |

## 9. 验证命令

```powershell
Set-Location F:\DFL-PyTorch
.\python\python.exe -m unittest MergeStudio.tests.test_identity_signatures MergeStudio.tests.test_identity_decisions `
    MergeStudio.tests.test_identity_plan MergeStudio.tests.test_sequence_project MergeStudio.tests.test_sequence_processing `
    MergeStudio.tests.test_original_segments MergeStudio.tests.test_stage2_identity MergeStudio.tests.test_analysis_api
node --test MergeStudio/tests/test_sequence_model.cjs MergeStudio/tests/test_workspace_sequence.cjs `
    MergeStudio/tests/test_cut_sequence.cjs MergeStudio/tests/test_timeline_navigation.cjs
.\python\python.exe tools\ui_lint.py

# 真实样片：分析 → 导出 → 指标
.\python\python.exe MergeStudio\tests\real\run_analysis.py --clip MergeStudio\tests\real\clips\mixed-00-30.mp4 --model 身份D `
    --save-document MergeStudio\tests\real\project-A.json
.\python\python.exe -m MergeStudio --isolated --port 18131 --no-browser --state-dir MergeStudio\tests\real\isolated-state
.\python\python.exe MergeStudio\tests\real\run_isolated_export.py --state-dir MergeStudio\tests\real\isolated-state `
    --document MergeStudio\tests\real\project-A.json --out MergeStudio\tests\real\out\mixed-00-30-swap.mp4 --workers 4 --image-format jpg
.\python\python.exe tools\identity_truth_eval.py --plan <计划job> --export <导出job> `
    --diagnostics MergeStudio\tests\real\isolated-state\diagnostics `
    --truth MergeStudio\tests\real\truth\mixed-00-30.json --document MergeStudio\tests\real\project-A.json

# 交互验收
node docs\merge-real-2026-10-28\ui-check.cjs
```

本轮实测：后端 **78 项通过**、前端 **43 项通过**、`ui_lint` PASS（31 文件）。
`test_edit_segments` / `test_export_api` / `test_identity_diagnostics` / `test_export_preflight`
因便携 Python 无 pytest 未跑（既有情况，非本轮回退）。

## 10. 已知不足与下一步

1. **缩略图太小**（约 95px）：框能点但看不清细节 → 加"点开放大"；
2. **项目级分析队列**没做：现在仍是逐素材手动触发，失败的素材需要单独重试；
3. **L2 短断恢复重算**没做：换参考/阈值时 `start()` 会重跑一次分析（正确但不最省）；
4. **边分析边预览**、**增量重算矩阵**未开始；
5. **正式 8002 未发布**：本轮只动隔离实例，8002 全程未重启。

建议顺序：放大预览 → 项目级队列 → 发布 8002（`merge.localhost:8080` 实机验收）。
