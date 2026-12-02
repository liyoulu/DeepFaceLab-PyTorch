# MergeStudio 界面改造 · 落地与验收（2026-11-25）

依据《MergeStudio 界面改造实施方案》，四个改动面已落到真实前端。本文只记「改了什么、在哪、怎么验」；
设计法源仍是 `assets/ui-kit.css` + `docs/DESIGN.md`，新控件一律用 token，没有新增颜色字面量。

## 交互原型

这些页面用于查阅各阶段的设计与交互。

- [四项界面改造演示](MERGESTUDIO-UI-REWORK-DEMO-2026-11-25.html)
- [人物分析卡片](MERGESTUDIO-人物分析卡片.html)
- [多人物处理原型](MERGESTUDIO-多人物处理原型.html)

## 怎么跑

```bash
node --test MergeStudio/tests/*.cjs                      # 146 项
./python/python.exe -m pytest MergeStudio/tests/test_plan_preview.py \
    MergeStudio/tests/test_analysis_api.py -q
python3 tools/ui_lint.py                                 # 基线 6 处历史问题，不应增加
```

## ① 主角确认与导出预检

- 换模型：合成窗立刻 loading，一直盖到新模型首帧；旧请求晚回不清新状态（token）；失败在原地给原因 +「重试」。
  `ui/js/preview-feedback.js`、`ui/js/media-controls.js:90`、`ui/js/app.js:1138`
- 确认主角：预览下沿一条提示；一张脸一键、多张脸在原片上点；写进项目人物数据，`Ctrl+Z` 可撤销。
  规则在 `ui/js/confirm-primary.js`，DOM 在 `ui/js/app.js:689`（`updateConfirmPrimary` / `confirmPrimary`）
- 导出预检：设置页先列阻塞项（主角未确认 / 无脸扫描未完 / 待审 N 项），每条带入口；全清才可开始。
  清单在 `ui/js/export-flow.js:125`；「开始导出」复用同一份清单，gate 读取失败按阻塞处理。
- 验证：`node --test MergeStudio/tests/test_single_video_flow.cjs`（切模型 3 条 + 请求体 1 条）、
  `tests/test_export_blockers.cjs`（4 条）、`tests/test_confirm_primary.cjs`（6 条）

## ② 主轨标记 · 审阅 · 返回原位

- 标记贴主轨上沿 7px（不另占轨道、不在剪辑层里）：`ui/js/cut-editor.js:221`；样式 `.issue-tick`（`css/style.css`）
- 点标记 = `reviewPage.select()`：选片段实例 + 跳问题帧 + 定位预览；悬停只报成片时间与类型。
- 修复入口记录/恢复：`ui/js/repair-return.js`（纯判定）+ `ui/js/analysis-ui.js`（`captureReturn` / `restoreReturn`）。
  项目/素材换了不恢复；剪辑没了不恢复；修剪后按源帧顺移，剪掉则夹到同剪辑最近有效帧。
- 验证：`tests/test_workspace_sequence.cjs`（30 条，含标记契约）、`tests/test_repair_return.cjs`（6 条）

## ③ 修复预案 · 同帧对比

- 服务端：`preview_state()` 把预案压成「只含当前帧」的内存态（`core/analysis_jobs.py:704`）；
  `render_frame(..., repair=(job, plan))` 走正常合成路径、不落盘，缓存键含预案 id（`core/sequence_preview.py:175`）；
  路由 `POST /api/sequence/preview` 接受 `repairJob` / `repairPlan`，只给一个直接 400。
- 前端：预案就绪后出现「修复前 / 修复后」+ 逐帧步进；切「修复后」时面板让到屏幕底部，预览布局不变
  （`ui/js/analysis-ui.js:91` 起）。后台没重启时不认这两个参数 → 「修复后」禁用并说明。
- 能力位：`/api/export/features` 的 `repair_preview`。
- 验证：`tests/test_plan_preview.py`（5 条：只带当前帧 / 越界 / 版本漂移 / 换源 / 路由契约）

## ④ 单行工具栏

- 剪辑动作并入 `#frame-jumper` 左侧（含扳手），播放居中，帧号/时间码/缩放在右；
  按宽度四档收纳（1200 全放 → 900 收角度段/重做/附加轨道 → 760 再收帧号 → 620 收「显示全片」）。
  `ui/js/toolbar-fit.js`、`index.html` 的 `#frame-jumper` 段、`css/style.css` 的 `[data-fit]` 规则。
- 「更多」用现成的 `Timeline._showContextMenu`，菜单项就是被收起的原按钮；点时间码可临时叫出帧号输入；
  扳手在没有选中片段时禁用。
- 验证：`tests/test_toolbar_fit.cjs`（4 条）+ 四档宽度渲染核对

## 已知事项

- **8002 需要重启一次**（`python -m MergeStudio --no-browser`）：④ 之外的服务端改动（③）要重启才生效；
  未重启时前端已把「修复后」禁用并写明原因，不会静默显示成修复前。
- `tests/test_export_api.py::test_pipeline_failure_cleans_resources_before_idle` 属工作区既有失败，
  与本轮改动无关（已 A/B 验证）。
- 修复后预览依赖项目模式（导入视频后自动开启）；非项目视频只有「修复前」。
