# 深变三端界面设计记录（DESIGN.md）

> 2026-10-19 实现进展与当前生效规则见 [UI 交付记录](UI-IMPLEMENTATION-2026-10-19.md)。本文其余内容保留设计/审阅历史；控制中心的限制以交付记录为准。

> 法源：**design thesis LLM.md v1.2（2026-08-26，tszaks/design-thesis）**。
> 本文只记录本产品的落地决策与**明确列出的例外**；一切规则以 thesis 为准，例外必须引用条款。

## 1. 唯一设计文件

`assets/ui-kit.css` —— token + 通用基元（`.chrome` `.btn` `.seg` `.switch` `.field` `.menu` `.toast`
`.row` `.kicker` `.chip` `.progress` `.skeleton` `.empty`）。

- 三端共用：MergeStudio（`MergeStudio/ui/`，8002）、DFL Monitor（`WebUI/page_*.py`，6789）、
  faceid_browser（`tools/faceid_browser.py`，8104）。
- MergeStudio 通过 `GET /ui-kit.css` 引入（`MergeStudio/api/server.py`，静态 catch‑all 之前的显式路由）；
  三个 Python 内嵌页面用 `<style>` 里的 `/*__UI_KIT__*/` 占位符，在模块加载时由 `_inject_ui_kit()`
  塞入；文件缺失直接 `RuntimeError`，不允许静默降级。
- **视图样式表里不得出现颜色字面量、裸字号、裸圆角、`!important`、装饰渐变、表情/字符图标。**
  由 `python tools/ui_lint.py` 强制（退出码 0 才算过）。

## 2. 产品决策

| # | 决策 | 说明 |
|---|---|---|
| 1 | **强调色 = 苹果蓝**（2026-10-18 修订） | `--accent: #0A84FF`（systemBlue dark）。**只用于「当前状态／可操作」**：选中态、开关开启、主按钮、进度条、滑块基底、焦点环。静态分隔线、卡片、次级文字一律保持中性灰，避免满屏发蓝。`--act` 保留为墨白，只给「文字反白」这类中性用途。caution `#FF9F0A` / error `#FF3B30` 仍只承载语义状态。**修订理由**：纯黑白灰在长时间使用下视觉易疲劳（用户实测反馈），且 HIG 本身以系统蓝为默认强调色。原决策「No blue, ever」是 thesis 1.1 针对**旧版一屏四种蓝**的收敛要求，不是永久禁令；现已收敛为**唯一一种蓝**，符合「一个产品一个强调色」的本意。青色（blue-teal 混合）仍永久禁止。 |
| 2 | **玻璃预算 = 1 条 sticky bar** | 只有 `.chrome` 一条顶部工具栏用 `backdrop-filter`。菜单/弹窗/toast 全部实心 `--card` + 阴影（thesis 1.4）。原 faceid 的毛玻璃右键菜单按此收敛为实心。 |
| 3 | **密度完全合规** | 正文 13px 地板（图表轴/时间轴刻度用 `--fs-dense` 12px 并标 `/*dense*/`），可点控件 36px 起，交互行 44px（thesis 1.5 / 1.6）。参数靠检查器页签收纳，不靠缩字号。 |

**已知副作用**：Qt 桌面壳 `ui/theme_minimal_dark.py` 本轮不动，仍是青灰 `#6F8F90`，
因此「网页三端（中性黑白）」与「桌面壳（青灰）」暂时不同源。这是本轮明确接受的状态，
下次改桌面壳时把 token 值对齐即可。

## 3. 三端一致的部分

顶部 chrome（56px、唯一玻璃、左身份块 + 右动作组、主操作永远最右）· 色板 · 字阶
（13/15/20/24 + 12px dense）· 控件（按钮 36px 胶囊、分段、开关 34×20、数值框、
下拉）· 浮层材料与层级顺序（content → chrome → menu → sheet → alert → toast）·
图标（Lucide 风格内联 SVG、stroke 1.5、`currentColor`、零表情）· 交互
（pointer‑down `scale(.97)` 100ms、hover 150ms、浮层 200ms、sheet 300ms、expo‑out
`cubic-bezier(.16,1,.3,1)`、reduced‑motion 生效）· 文案（陈述事实或命名动作、无破折号、
同一事实只说一次）。

## 4. 本轮落地进度

**MergeStudio（重点，已完成）**
- 顶部 chrome 重做：身份块 / 工作区路径 / 视图分段（双栏·三栏、左右·上下）/ 状态事实文本。
- 左栏改源列表：kicker 分区 + 44px 行 + 选中用 `--act-soft` 底与 2px 墨色左标记（不靠色相单打）。
- 中栏：16px 栅格、面板无边框只靠 `--card` 抬升、标签与信息改胶囊、HUD 实心按钮、小地图去青色。
- 右栏改 **检查器三页签**（合成 / 检测 / 人脸），页签只切可见性不销毁 DOM，底部钉住导出动作。
- 参数区重排：`合成方式 / 分割与遮罩 / 色彩 / 画质` 四组；色彩迁移 9 个按钮改下拉；
  **新增锐化接线**（`sharpen_mode` 0/1/2 + `blursharpen_amount`，此前是死控件）；
  **修复非双极滑块缺 `data-min/data-max`**（`image_denoise_power` 拖不过 100）。
- **新增数值框上下拖动调参**：2px 一档、`Shift` ×10、`Alt` ×0.1、`Esc` 回滚、松手才重绘、
  方向键微调（120ms 去抖提交）。
- 时间轴：刻度 7px → 12px(dense)、轨道 52px、标签 76px、切分段用 caution 平涂（不再斜纹+红）、
  人脸密度改单色阶梯（并修正原先「无人脸最深/多人脸近乎隐形」的语义颠倒）、右键菜单走 `.menu`。
- 导出流程：4 层改 `.float` 卡片 + 实心按钮，进度条平涂，底栏改「取消 / 具名提交动词」。

**DFL Monitor（已完成 token/排版层）**
- 接入设计基座；正文 13px 地板；卡片拍平为「hairline 分区 + kicker」，不再是卡片网格（thesis 1.3）。
- 去 `text-transform`、去渐变与光晕、去 `!important`、去 emoji/字符图标（含 `&#9707;` 这类 HTML 实体）。
- 图表：7 色相改**单色不透明度阶梯**（thesis 1.1 数据可视化条款）；画布取色改为读计算值（`CSSV()`）。
- 仍待补：header 的按钮分组、`.prev-tab` 换真分段控件、`toggleLossLine()` 补实现、
  toast/`addLog` 去重、标记路径客户端归一化。**这些是下一步的结构改动，非样式问题。**

**faceid_browser（已完成 token 化）**
- 接入设计基座；4 种蓝收敛为中性 `--act`；9/10px 抬到 13px；圆角收敛到刻度；去 `!important`；
  `keep` 徽标、loss 徽标改中性/语义色；毛玻璃菜单改实心 `.menu`。
- 保留：4px 马赛克栅格、`--fs` 密度变量与兜底、squircle、hover preview、FLIP 灯箱、
  `data-tip` tooltip、自适应对比徽标、键盘快捷键、单实例接管、渐进渲染。
- 仍待补：选择环与状态边框解耦（`.selected` 改 outline，让「选中 + 标红」能同时看见）、
  `.ctx-item.active` 补当前项指示、删除确认改「act now + Undo」语法。

**次要页面**（`WebUI/page_settings.py`、`WebUI/page_flit_game.py`、`samplelib/page_sample_viz.py`）
- 已完成 token/字号/圆角/去渐变/去图标字符；布局未动。

## 5. 例外与偏离（每条都引用条款）

1. **图表系列色**：`page_trainer.py` 的 `COLORS` 用字面量 `rgba(255,255,255,a)` 阶梯并标 `/*lint-allow*/`。
   理由：canvas `ctx.fillStyle` 不接受 `var()`；阶梯本身严格遵守 thesis 1.1「多序列只用强调色透明度或灰阶」。
2. **压图文字 scrim**：faceid 的两处 `linear-gradient(transparent, rgba(0,0,0,.8))` 保留并标 `/*scrim*/`。
   thesis 1.3/1.5 允许其为可读性服务，不是装饰。
3. **Qt 桌面壳未同源**（见 §2 副作用）。
4. **light 模式**：本轮只交付 obsidian 暗色；token 已按语义分层，加 `[data-theme="light"]` 即可扩展。
5. **人物片段分类色（2026-10-22，2026-10-23 修订）**：用户要求单人蓝、多人灰紫、待确认灰，作为 thesis 1.1 及 §2 决策 1 的局部数据分类例外。颜色统一放在 `assets/ui-kit.css` 的 `--segment-single/multi/unknown`（含 `*-soft` 的整卡底色），不扩散到通用控件。多人另加双线底边、待确认加虚线；提供图例、悬停说明与无障碍名称，片段内部不放模式文字。人物块直角、无间隙，相邻切点画细虚线；真实删除区间留空。
   - **圆角**：主视频轨不再在轨道外缘裁圆角（用户 2026-10-23：「主轴圆角还没去掉」），三条轨道的块都是直角。
   - **选中框**：只统一「2px 内框 + 直角 + 贴块内」这套语言，不套同一个框。主轴用强调色内框 + `--accent-fill`；人脸轴的底色承载分类信息，因此框用墨白并叠加 `brightness(1.22)`，分类色不被改写；选中块抬高一层，避免相邻块盖住框。
   - **侧栏片段卡**：整卡上色（单人/多人/待确认各自的 `*-soft`），`data-mode=original` 时整卡换原画绿并覆盖人物色（互斥）；不再用左边缘 3px 色条。

## 6. 验收

```powershell
python tools/ui_lint.py     # 退出码 0
python -m MergeStudio       # 8002
# DFL Monitor：训练中访问 http://127.0.0.1:6789/?auth=xxx（不要点「保存 / 退出」）
python tools/faceid_browser.py   # 8104，单实例接管会杀掉旧实例
```

看图不看代码：1440×900 与 1920×1080 各截一次，检查无 <13px 正文、控件 ≥36px、无溢出裁切、
强调色唯一、菜单不透明、五状态齐全。

## 7. 检查器与菜单（2026-10-18 追加）

### 7.1 弱层级化：照参考图的通道差复刻

用像素采样量了参考图（Apple 的 Composition 面板），它每一层只抬一点点：

| 层 | 参考图取值 | 相对卡片底的通道差 |
|---|---|---|
| 面板底 | `#41414e` | — |
| 卡片底 | `#474754` | **+6** |
| 容器 / 输入框 | `#524d5c` | **+12** |
| symbol 灰 | `#676775` | +32（中灰，不是正文次级色） |

保持我们自己的底色不变，按同样的通道差落在 `#1f1f23` 上：

- 面板 `--panel #1f1f23`（侧栏与检查器**同色**）
- 分组卡片 `--group` 白 4%（≈ `#252529`，+6）
- 数值框 白 7%（≈ `#2d2d31`，+12）
- symbol `rgba(255,255,255,.45)`
- 行内左右内边距 10px、图标与文字间距 6px

### 7.2 浮层材料：统一到 faceid 右键菜单

`.menu` 只有一份材料和度量，三端共用（MergeStudio 的下拉与时间轴菜单、Monitor 的右键菜单、
faceid 的右键菜单）：

```
background: var(--popover)      /* rgba(38,40,46,.88) */
backdrop-filter: blur(20px) saturate(1.4)
border: 1px solid var(--hairline-strong)
border-radius: var(--r-2)   padding: 5px   box-shadow: 0 8px 30px var(--shadow-toast)
.menu__item: padding 6px 10px, radius 6px, hover var(--hairline-strong)
```

**例外记录**：thesis 1.4 规定网页端只允许一条 sticky bar 有毛玻璃。用户明确要求把下拉菜单统一到
faceid 右键菜单的材料（即保留 vibrancy），故浮层（`.menu`）成为第二条允许毛玻璃的层。
理由：弹出层是 Apple 的 popover 语义，材料与内容分离；正文与卡片仍全部实心。

### 7.3 自绘下拉（`MergeStudio/ui/js/selectmenu.js`）

原生 `<select>` 的弹出列表无法做圆角，因此原生控件只保留**值与 change 语义**（视觉隐藏），
触发按钮与弹出菜单自绘：按钮沿用 `.select--quiet`（透明 + 圆形箭头底座，hover 才出圆角矩形），
菜单就是 `.menu`。程序化赋值后需调 `SelectMenu.syncAll()` 同步显示。

### 7.4 侧栏开关图标的挂载位置

侧栏（显示/隐藏）那个图标按钮：

- 侧栏展开时挂在**侧栏头部右上角**（`.sidebar__head`，`margin-left:auto`）
- 侧栏收起时回到工具栏最左侧原位（`#title-bar` 的第一个子元素）

由 `app.js` 的 `MSSidebar.apply()` 在切换时搬动 DOM。

**注意**：预览栏数 / 排布方向那四个图标按钮**留在工具栏右侧不动**（第一版误把这几颗搬进侧栏，
已回退）。

### 7.5 对齐的实测基线（1440×900）

```
card R=1424.0      kicker 下拉 .sm R=1424.0     → 0.0
行内下拉 / 数值框 R=1414.0                      → −10.0（行右内边距）
数值 input R=1393.0（有单位与无单位完全相同）   → 0.0
```

## 8. 全局收敛：让侧栏以外说同一种语言（2026-10-19）

### 8.1 尺寸分档（同级内绝不再出现第二种尺寸）

| token | 值 | 用在哪 |
|---|---|---|
| `--hit-panel` | 24px | 检查器里的数值框 / 下拉 |
| `--hit-bar` | 28px | 工具条与时间轴的图标按钮、播放键、HUD |
| `--hit-seg` | 32px | 分段控件（工具栏两个 + 检查器顶部 + 页签） |
| `--hit` | 36px | 通用按钮基线（弹窗表单） |
| `--hit-lg` | 44px | 弹窗主操作 |

原先 `.seg--compact`（28×24 / 15px 图标）与 `.seg--icons`（36×28 / 18px 图标）是同一个控件
的两种尺寸，已合并为一档：**`.seg--icons` 32px 高 / 34px 按钮 / 18px 图标**，`.seg--compact` 删除。

### 8.2 各区域的具体修正

- **播放键**：`.transport > svg` 的样式在 style.css 重写时丢失，导致裸 SVG 撑满 36px 且无 hover。
  已补回 28px 热区 + hover 反馈，与相邻图标按钮完全一致。
- **预览 HUD**：去掉「聚焦」那颗纯白实心胶囊（曾是全屏最亮元素）。激活态改为
  `--hover-strong` 底 + 1px `--hairline-strong` 描边，与其他胶囊选中态同语义。
- **时间轴**：`#frame-jumper__input` 与 `#res-select` 统一 28px；轨道标签由居中改左对齐
  （`--sp-3` 缩进），与检查器行标签共用阅读轴。
- **图例**：`切分段` 从纯 `--caution` 实心改为 `--caution-soft` 底 + 1.5px `--caution` 描边，
  与轨道里的 `.cut-segment` **严格同源**（原先图例是纯橙、轨道是淡橙，两者不一致）。
- **预览面板标签**：`检测 / 合成` 去掉胶囊底，降为纯文字 `--ink-2`，与检查器行标签同款。
- **状态文字**：`#status-indicator` 改为 22px 的 chip 底，与检查器 `.chip` 同款。
- **SVG 不收缩**：`.btn svg { flex: 0 0 auto }` —— 按钮是 flex 容器，SVG 默认会被主轴压成 2px。

### 8.3 批量导出与缓存帧格式

- 批量导出按钮改为**导出图标按钮**（34×28，`--hit-bar` 档），不再是文字主按钮。
- 参数区的「导出格式」改名 **「缓存帧格式」**：后端 `image_format` 只决定缓存帧的 jpg/png，
  最终输出固定 `_result.mp4`，旧名字会骗人。
- 它是 `image_format` 的**唯一来源**：`export-flow.js` 的 `_cacheFormat()` 读 `#export-format`，
  导出弹窗里重复的「缓存格式」下拉已删除（thesis 2.7 同一事实只说一次）。

### 8.4 对齐实测基线（1440×900）

```
kicker 文字左缘 = 1131.0      行图标左缘 = 1131.0     → 0.0（标题与 symbol 左对齐）
行内标签左缘     = 1157.0                            → +26（图标 20 + 间距 6，二级缩进）
工具栏胶囊 74×32   检查器胶囊 110×32   单按钮 34×28   → 同一档
播放键 28×28       缩小按钮 28×28                    → 同尺寸
复位按钮 color = rgb(142,142,147) == 单位 color      → 同色
```


### 8.5 人物与模型卡片（2026-10-23）

人物参考的模型选择和归属编辑放在右侧人脸页；使用紧凑横排直角卡片，缩略图、人物信息与模型菜单同排。当前帧显示实际身份结果，参考归属菜单嵌入信息区；来源帧号用悬停提示。移除按模型纵向分组的二级弹窗，导出摘要展示人物→模型，编辑入口定位侧栏并可返回导出设置。所有颜色、字号、间距沿用共享 token。

当前帧候选与已保存参考分别显示标题，数量统一称“张参考”，不暗示新增人物。仅左侧勾选框添加/移除参考，点击卡片本身不改变参考；控件点击区 36px，方框 22px，选中时强调色实心配对勾，并支持键盘与可访问选中状态。
