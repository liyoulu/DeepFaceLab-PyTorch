# BIGSHIFT 脱敏与裁剪说明

本项目（BIGSHIFT，基于 DeepFaceLab-PyTorch）由作者从私人工作副本导出。
导出流程见 `tools/publish_public.py`。

## 移除的内容
- 真人素材实测帧与成片（`docs/merge-machine-*`、`docs/merge-real-*`、`docs/merge-acceptance-*`）
- 本机评测产物与界面截图（`docs/merge-stage*`、`docs/ui-*`、`docs/merge-timeline-audit-*`）
- 本机评测工具与报告（`marker_probe/`）
- 运行期数据（`workspace/`、`MergeStudio/workspace/`、`logs/`、`MergeStudio/tests/real/`）
- 个人笔记、设计草稿、临时脚本
- 含真人换脸效果的产品截图（README 保留界面类截图）

## 泛化的内容
- 私有身份模型名 → 身份A ~ 身份G（保留数量与用法，不含真人名）
- 母丹池真人名 → 底丹甲 / 专丹甲~丙
- 本机盘路径（素材库、模型库、老工作流、用户名）→ `<素材库>` / `<模型库>` 等占位符
- 成人素材类目名 → 「遮挡密集素材」

## 保留的内容
- `F:\DFL-PyTorch` 安装根路径（公开仓库标准安装位置）
- 训练方法论、参数决策、踩坑记录（已去身份化）
- 界面截图（`assets/screenshots/`，仅界面本身）

> 占位符仅表示「此路径在本机另有其值」，不影响理解与复现流程。
