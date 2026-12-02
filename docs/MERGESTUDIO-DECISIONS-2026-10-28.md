# 人工复核决定层与三层签名（2026-10-28）

状态：**只有地基代码，未执行验证**。本机 `pwsh` 通道当前不可用
（`prepare-workspace.ps1` 报 `[System.IO.Directory]::SetAccessControl` 不存在），
`H:` 盘在文件工具里也不可见。所以下文区分两件事：**已写进仓库的代码** 与 **仍需跑一遍才能确认的结论**。

## 1. 修的是什么问题

旧实现里，"人做的决定"和"机器算出来的结论"混在一处，结果是三种劳动被静默作废：

| 现象 | 根因 |
| --- | --- |
| 换一个 DFM，整片身份结论作废、要求重新分析 | DFM 文件版本被算进身份签名（`identity_plan.model_versions`） |
| 在面板上确认一处人物，立刻要求重新分析 | 手工修复的版本号也被算进身份签名（`settings_for` 里的 `repairs`） |
| 换素材后"保留原画"的决定无声消失 | 重新链接时 `identityOriginalRanges` 被清空，而参考只是标失效 |

## 2. 三层签名（新增 `MergeStudio/core/identity_signatures.py`）

一份决定只因为它真正依赖的东西变了才过期：

| 层 | 收什么 | 变了要做什么 | 成本 |
| --- | --- | --- | --- |
| `analysis` | 源文件路径/大小/mtime、检测器与标记器实现和权重、ArcFace、`face_margin/face_type/detect_mode`、检测角度、DFL aligned 目录 | 重跑逐帧检测与特征 | L3，分钟级 |
| `policy` | 人物参考与特征、人物绑定的模型、全局与局部阈值、忽略框、人工确认 | 用已存特征重算判定 | L1，纯 numpy，秒级 |
| `composition` | DFM 文件版本、其余合成参数 | 只重做合成 | 秒级（合成本身另算） |

`stale_layers(token, document, asset)` 用来回答"现在到底哪几层过期了"，供界面提示与预览使用。

**未做的部分**：`identity_plan.settings_for` / `validate` 仍按旧口径（单一 `identity_signature`、全量严格比对）。
把 `validate` 改成只认 `analysis`，并接上 L1/L2 重放，是下一步（需要能跑测试才能做，
否则容易把"改参考"变成"静默用旧结论"这种更坏的 bug）。

## 3. 人工决定层（新增 `MergeStudio/core/identity_decisions.py`）

规矩一条：**分析结果只读，人的决定盖在上面**。

- 记录写进项目文档（`asset.identityIgnored` / `asset.identityConfirms`），逐帧存 `{frame, rect}`；
- `normalize(asset)` 把记录压成按帧索引的结构，`compile_plan` 把它塞进每一行任务单；
- `faces_at()` / `populate_database()` 在**消费期**叠加，预览（`sequence_preview`）与导出（`export_pipeline`）走的是同一个 `apply()`；
- 匹配用 IoU + 歧义保护：两个候选分不清就不套用，并记进 `unresolved`；
- 忽略只作用于选中的框，**不会把整帧判成没有人脸**（另一张脸原样保留）；
- 确认人物带模型；该人物没有模型时退化为 `original_person`（认出是谁，但不换）。

因为决定不在分析结果里，重新分析不会抹掉它；因为决定在 policy 层，改它不需要重跑分析。

## 4. 导出可审计（本次唯一触到主链路的改动）

原来序列导出创建了自己的诊断任务（`routes_export` 里 `diag.create_job(..., kind='export')`），
但**逐帧证据从没写进去**——`run_sequence_export` 没把 `diagnostic_job_id` 传下去。
于是"导出实际做了什么决定"无从核对。

现在 `routes_export → run_sequence_export → run_segment_export → run_export_pipeline`
一路把 `diagnostic_job_id` 传到底，导出会把自己的逐帧决定落到 `workspace/merge_diagnostics/<id>/`，
可以用 `analysis_job_id` 找到，和预览的计划逐帧比对。

## 5. 真实视频样片

用户提供的样片（单人 + 双人、多机位混合）：

```
C:\Users\<用户名>\Desktop\4k688.com@SNOS-359-00.00.00.000-00.07.25.982.mp4
（68,088,599 字节 ≈ 65 MB，7:25）
```

**当前状态：文件可见，尚未导入 MergeStudio，真值未标注。** 登记在
`MergeStudio/tests/real/fixtures.json`。规格（分辨率/帧率/帧数）不写死，导入时由
`probe_asset` 读取；四种用例（单人多机位、A/B 交替、同框、遮挡/模糊）先在这段素材里找对应区间，
找不到再补素材。验收指标用 `tools/identity_truth_eval.py`，发布门槛见该脚本的 `gate()`。

**实测规格（ffprobe）**：AV1 / 1920×1080 / 29.97 fps / 13367 帧 / 446.0 s，CFR（avg = r_frame_rate）。

**必须先转码**：AV1 在 OpenCV 解码和逐帧导出上都没有保证，所以样片先转 H.264 再进 MergeStudio。
已生成第一段可用的验收样片：

```
MergeStudio/tests/real/clips/mixed-00-30.mp4   1280×720 / 30 fps CFR / 900 帧 / 30 s / 无音轨
.\ffmpeg\ffmpeg.exe -y -v error -i <源> -t 30 -vf "fps=30,scale=1280:-2" \
    -c:v libx264 -preset veryfast -crf 18 -pix_fmt yuv420p -an <输出>
```

全景规（1080p、446 s）不适合做验收：分析按素材全长、且走 CPU，13367 帧会跑很久；
后续用例都从这段源切 20–40 秒转码样片，逐段标真值。

**样片矩阵（已切片、已抽帧实测，见 [fixtures.json](MergeStudio/tests/real/fixtures.json)）**

| 样片 | 实测 | 负责的用例 |
| --- | --- | --- |
| `mixed-00-30.mp4`（源 0–30 s） | 900 帧 / 720p / 30fps，抽 30 帧：27 帧 1 张脸、2 帧 2–3 张脸 | 单人多镜头（换镜头后仍是同一人）；帧 90/120 是**误检**，正好验证"忽略误检" |
| `双人片段-00-20.mp4`（seq2_身份D 第 1300–1900 帧） | 600 帧，抽 20 帧**全部** ≥2 张脸（最多 4） | 同框：只换目标、非目标保留原画、每帧只允许一处合成 |
| `身份G-00-20.mp4`（seq2_身份G 第 12400–13000 帧） | 600 帧，抽 20 帧：14 帧 1 张脸、6 帧 2 张脸 | A/B 交替里的 B 素材（人物绑定为空 = 保留原画） |

**验收口径的修正**：`mixed` 里只有一个人，所以"误换 B"在这段上不适用（真值里 B 留空）。
真正的"不能换错人"由 `双人片段`（同框非目标）和 `身份G`（B 素材）负责。为此指标工具加了
两条**逐脸不变量**，比"这一段是谁"更可靠：换掉的每一张脸都必须是目标人物（`swapped_non_target`），
且一帧里不允许出现两处合成（`multi_swapped`），两者都必须为 0。

## 6. 已验证到什么程度（2026-10-28，本机实跑）

| 检查 | 结果 |
| --- | --- |
| `test_identity_signatures` + `test_identity_decisions`（新增） | 24 项通过 |
| `test_identity_plan`（含 3 条新增：参考变更即重算、同策略重算稳定、人工决定不改计划） | 20 项通过 |
| `test_sequence_project` / `test_sequence_processing` / `test_original_segments` / `test_stage2_identity` / `test_analysis_api` / `test_cut_segments` | 合计 80 项通过（`test_edit_segments`、`test_identity_diagnostics`、`test_export_api`、`test_export_preflight` 因便携 Python 无 pytest 未跑，为既有情况） |
| 前端 `node --test`（4 套） | 43 项通过 |
| `tools/ui_lint.py` | PASS（31 文件） |

本轮修掉的实现缺口（都是跑起来才发现的）：局部几何覆盖的守卫在 `validate` 改口径后丢失 → 抽成
`geometry_override_error()` 由 `settings_for` 与 `validate` 共用；手工决定在重链接时仍被清空 → 保留
并标 `identityDecisionsStale`（同时按新素材帧数过滤，避免超出素材导致项目打不开）。

### 6.1 真实样片实跑（`mixed-00-30.mp4`，单人，900 帧，DFM = 身份D）

`MergeStudio/tests/real/run_analysis.py` 在进程内跑完"检测 → 特征 → 判定 → 短断恢复 → 单帧预览"，
不开浏览器、不碰 8002：

- 分析 **76.1 s / 900 帧**（CPU，`force_cpu`），恢复 9 处 / 17 张脸，产出 **32 处事件**；
- 单帧预览（第 0 / 450 / 899 帧）三帧都判到 `person-A`、`assignment_source=reference`，预览与计划同源；
- `tools/identity_truth_eval.py` 指标（仅计划侧）：误换 B 0（本段无 B）、换掉非目标 0、
  **同帧多处合成 63 帧**、**A 闪断 212 帧**、A 未检出 28 帧、保留原画 0%、人工动作 0。
- **真实导出也跑通了**（隔离实例 18131，900 帧 / 277 s / 720p / 2 worker / libx264，输出 4.1 MB）。
  导出登记了自己的诊断任务 `705c2f34…`，说明 A7 的接线生效——此前这个字段是空的。
  完整六项指标：误换 B **0**、换掉非目标 **0**、**同帧多处合成 63**、A 闪断 94、
  A 未检出 146、保留原画 0%，**预览/导出的逐帧决定差异 = 0 帧**（900 帧全比对）。
  门禁判定：**未通过**，唯一原因是同帧多处合成 63 帧。

### 6.2 两个"看起来像 bug"的现象，查清后都不是 bug

**① 同帧多处合成 = 分屏构图，不是同一块区域换两次。**
逐帧看第 64 帧：左格 face0 `[-8,119,120,248]`、中间格 face1 `[480,129,723,360]`，两框 IoU = 0.00，
相距很远，且**两张都被判成 person-A**（导出侧两张都是 `composited`）。源画面本身是多格/画中画构图，
所以 63 帧的"两处合成"= 两格各换一次，性质上不是重复框命中同一张脸。判据：IoU≥0.5 的 0 帧、
部分重叠 0 帧、两处不同位置 63 帧。
→ 结论取决于产品口径：分屏让不让两格都换。为此指标工具新增 `max_swaps_per_frame`（默认 1），
真值文件里声明即可，不再需要改代码。

**② 导出"含脸帧"比计划少 118 帧 = 统计口径，不是丢记录。**
第 245 帧对照：计划记录 `status=alignment_failed` 且保留 1 张脸（提醒"这里有脸但用不了"）；
导出库 `face_data` 0 行、记录里 0 张脸——因为计划侧的对齐失败检测**从来没有写进 face_data**，
导出只能看到能用的脸。两边对"这一帧不换"的判断一致，全片 900 帧的逐帧决定差异仍是 0。
→ 指标工具已改：**"有没有脸"看计划侧记录，"换没换"看导出侧记录**。修正后闪断 212 / 未检出 28
（此前误报成 94 / 146）。

**③ 分屏允许两处合成后（`max_swaps_per_frame: 2`），只剩 4 帧超标。**
63 帧里 59 帧正好两处（用户确认都属于同一人，合规），**4 帧出现 3 处及以上**——那多出来的第三张
才是真误检。这 4 帧就是"忽略误检"的第一个真实靶子，不再当成检测层 bug 去重（去重会误伤分屏构图）。

两条读数直接指向接下来要做的交互：

1. **212 帧闪断集中在 `alignment_failed` 事件簇**（101–126、244–253 等）——丢脸的主因是
   **对齐不可靠**，不是身份分数；所以"确认人物"只能在关键点可靠时用，其余应走"保留原画/重标五官"。
2. **63 帧出现两处合成**——单人素材上说明检测重复/误检被当成两帧脸去换。这正是"忽略误检"
   要解决的场景，也是面板必须按"框"而不是按"帧"操作的理由。

`MergeStudio/tests/real/run_export.py`（脚本内直接跑导出）当前被环境挡住：脚本进程里 ORT 的 CUDA
会话缺 `cudnn_graph64_9.dll`，手工补 `onnxruntime/capi` 又和 torch 自带的 cuDNN 冲突（WinError 127）。
正式入口在服务启动时完成这步，所以**真实导出要走隔离实例**（C 批次），不在脚本里硬拼。

### 6.3 性能实测：优化前后对比（同一段 900 帧、同一份计划、同一台机器）

先加了**分阶段计时**（`segment_export._report_timings()`），否则优化只能靠猜。三次导出：

| 配置 | 总耗时 | 相对基线 |
| --- | --- | --- |
| 基线：原代码 + 中间帧 png | **277 s** | — |
| 优化后：`faces_at` 批量读 + png | **265 s** | −12 s（−4.3%） |
| 优化后 + 中间帧 jpg（产品默认） | **256 s** | **−21 s（−7.6%）** |

三次的逐帧决定完全一致（预览/导出差异 0 帧、闪断 212、未检出 28、换掉非目标 0），
说明这批优化**没有改变行为**，只是变快。

阶段分解（png 那次，265 s）：

| 阶段 | 秒 | 占比 |
| --- | --- | --- |
| 合并（warp + 调色 + 融合 + 写帧） | 83.1 | 31% |
| 换脸推理（DFM） | 79.9 | 30% |
| 读计划建库（`populate_database`） | 35.0 | 13% |
| 遮罩推理（XSeg） | 26.7 | 10% |
| 编码 | 17.3 | 7% |
| 切帧 | 12.2 | 5% |
| 身份匹配 | 0.4 | 0% |

**本轮做的两处优化**

1. `faces_at` 每帧不再读一次 `job.json`（加 `_job_meta` 缓存），也不再按脸逐条查
   `identity_vectors`（改为整帧一次取）。收益 12 s（−4.3%）——比预期小，因为真正的大头不在这里。
2. 中间帧默认走 jpg（产品默认本来就是 jpg，我前两次测的是 png）。再省 9 s。

**第四轮（本轮的真正收益）：整段只开两次库** → 217 s（相对 277 s 基线 **−60 s，−21.7%**），
`Stage4 done in 165.8s`（优化前 189.5 s）。改动很小：`populate_database` 复用"计划库读 / 导出库写"
两个连接，不再每帧 open/close（此前 900 帧 = 上千次开库）。三次复测的逐帧决定完全一致（差异 0 帧）。

**结论：编译该给"两个推理"，不是给"整条链路"**

- DFM 80 s + XSeg 27 s = **107 s / 265 s（40%）**，都是固定输入 256 的 ONNX → 这两处上 TensorRT 才是真的收益来源；
- 合并 83 s 是 numpy 的 warp/调色/融合，属于纯计算，**编译（ONNX→TRT）帮不上**；
  而且它**本来就是多进程**（`_stage4_swap_faces_mp` 的 `managed_pool`，见 `export_pipeline.py:1085`），
  那 83 s 是 **2 个 worker** 的成绩。所以这一项的空间是"提高 worker 数"，不是"改成并行"。
- 建库 35 s 是逐帧 SQLite 连接开销（每帧两次 open），属于代码问题，**缓存连接即可**，不需要编译；
- 编码 + 切帧 29 s 已经是 FFmpeg 原生，没有优化空间。

### 6.4 批次 B：异常面板三动作（真实浏览器验收通过）

后端 `identity_plan.events()` 现在每个事件都带 `personIds`（人物卡统计用）、`candidates`
（可直接点选的候选框）、`actions`。面板按**框**操作，不按整帧——单人画面里同一帧可能真有一张脸
外加一个误检框，按帧处理会连带杀掉真的那张。

验收脚本 `docs/merge-real-2026-10-28/ui-check.cjs`（Playwright + Edge，隔离实例 18131，真实素材）：

| 步骤 | 结果 |
| --- | --- |
| 事件 → 面板 | 32 处事件 / 26 处带候选框 / 8 处带人物归属，面板可见 |
| 人物卡 | 显示"还有 8 处需要检查"（按事件人物归属聚合，不是参考张数） |
| 点选 1 个候选框 | `aria-pressed=true`，只选中 1 个 |
| 忽略选中的框 | `identityIgnored` +1，**其他 32 处事件不变**（没被整帧吞掉） |
| 撤销 | `identityIgnored` 归零 |
| 确认选中框的人物 | `identityConfirms` +1，带 personId 与模型 |
| 这段保留原画 | `identityOriginalRanges` +1 |
| 同类事件全部保留原画 | 合并成 14 段区间 |
| 页面 JS 错误 | 0 |

截图 `docs/merge-real-2026-10-28/ui-panel.png`。第一版验收时**截图暴露了两个排版问题**
（候选框标签互相压住、人物卡计数看不见），已修：`.auto-review-actions` 加换行、候选框标签
只留帧号（状态进 title）、人物卡计数改为独立一行。这条记下来是因为：DOM 断言全绿≠界面可用。

**已知不足（下一步）**：候选框只给帧号，多张脸的帧里看不出选中的是哪一张——需要在预览图上
把候选框画出来（overlay），点图选框。

### 6.5 候选框 overlay（已补上）

`#auto-review-images` 里的每张预览图现在按 `asset.width/height` 用百分比叠了绝对定位的
`.auto-review-box`：点图上的框就选中它（`aria-pressed`），确认人物/忽略误检都只作用于选中的框。
盒子用 `--caution` 描边、选中转 `--accent`，不新增颜色字面量（`ui_lint` 仍 PASS）。

真实浏览器复测（`ui-check.cjs`）：`overlayBoxes: 2` → 点框 `selected: 1` → 忽略 `identityIgnored: 1`
→ 撤销归零 → 确认 `identityConfirms: 1` → 保留原画 1 → 批量 14 → 页面错误 0。
截图里能看到 105/107/109 三帧上各自的红框。

**仍可改进**：侧栏三列缩略图只有 ~95px，框能点但看不清细节；下一步给缩略图加"点开放大"
（大图里点框），或把复核区做成可展开的更大画布。

## 7. 还没做的（按依赖顺序）

1. **L2 短断恢复重算**：现在参考/阈值变了，`start()` 会重跑一次分析（正确但不是最省）；
   `validate` 只认分析层、消费期用当前策略重算（L1）已经完成并有用例。
2. 事件接口：`personIds` / `candidates` / `actions`；
3. 异常面板三动作 + 多选批量；人物卡问题数；拆分同框检查；
4. 样片四类用例 + Playwright 端到端 + 指标跑通（样片已就位，真值待标）；
5. 发布到 8002 并做 `merge.localhost:8080` 实机验收。
