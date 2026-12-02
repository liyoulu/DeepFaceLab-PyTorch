# Web UI 图标统一清单

2026-10-20；下方 SF 表保留作历史语义对照。用户已确认改用 Lucide，三端业务界面已完成替换并在真实页面验收。

## 当前进度：better-icons 与 Lucide

已从用户指定的 better-auth/better-icons 仓库安装技能到 C:/Users/<用户名>/.codex/skills/better-icons，并从 npm 官方源安装 CLI 包 1.0.4（仓库 package.json 为 1.0.5，尚未发布到 npm；CLI 的 --version 内部仍输出 1.0.0，以 npm list 为准）。技能在下轮自动载入，本轮已经读入并通过 CLI 使用。

skillhub search 因 GBK 输出编码失败，clawhub search 未返回候选，最终用 skill-installer 直接安装指定 GitHub 仓库。未配置 MCP、未改训练 Python 或业务运行依赖。

实际检索使用 better-icons search chart/layout/images/glasses/arrow/grid/grip/theater/refresh/palette/power --prefix lucide --json；sharpen、blur 查询没有结果。26 个 get --json 均成功，保留 API 原始返回，并从 Lucide 官方仓库取得相应 SVG 与许可证。trash-2 为别名，其当前上游文件名为 trash.svg。Iconify 导出对 chart-spline 的 path 添加 fill=currentColor，和上游原始线条不同，因此对照页采用上游 SVG，不手绘路径。

[打开离线候选对照页](ui-icons-lucide-2026-10/index.html) · [资源与来源清单](ui-icons-lucide-2026-10/manifest.json)

实际采用：看板 layout-dashboard，相册 images，换脸 users-round（双人图形），遮罩 glasses，类型 arrow-up-down，批次 arrow-left-right，刷新 refresh-cw，色彩迁移 palette，人脸缩放 zoom-in。图表候选包括 chart-line、chart-spline、chart-area、chart-scatter、chart-column，本轮未用于业务控件。锐化／羽化／侵蚀在 Lucide 中没有直接对应图形，分别借用 diamond／circle-dashed／shrink 的语义；降噪使用 activity（信号波形）而不是 list-filter，避免把“筛选”误读成降噪。

## 已应用的图标映射

业务代码只引用本地 `assets/icons/lucide/*.svg`，运行时不依赖 CDN 或图标字体。所有图形统一 `viewBox="0 0 24 24"`、2px 线条、`currentColor`、`aria-hidden="true"`，并保留原按钮的宽高、ID、class、事件与 ARIA。

| 页面 | 控件 | Lucide |
|---|---|---|
| 共用侧栏 | 看板／相册／换脸／遮罩 | layout-dashboard／images／users-round／glasses |
| 共用侧栏 | 脸集／展开收起／设置 | folder／panel-left／sliders-horizontal |
| 看板 | 启动／保存／强制中止／保存退出 | play（实心）／save／square（实心）／power |
| 看板 | 预览类型／预览批次 | arrow-up-down／arrow-left-right |
| 看板 | 删除／删除并刷新／撤销 | trash-2／trash-2+refresh-cw 组合／undo-2 |
| 看板 | 标记点／自动刷新／刷新 | grip（实心点）／clock／refresh-cw |
| 相册 | 返回／网格／缩放 | chevron-left／grid-3x3／minus、plus |
| 相册 | 标记点／新建文件夹／合并主簇 | grip（实心点）／folder-plus／merge |
| 相册 | 排序／查重／移动到文件夹 | arrow-up-down／copy、folder-input／folder-input |
| 相册 | 参照检测／移动标记结果 | user-search／user-round-pen |
| 相册 | 在文件夹中显示／重命名／删除 | folder-open／pencil／trash-2 |
| 变脸 | 模型／视频 | layers／film |
| 变脸 | 三栏／上下两栏／批量导出 | columns-3／rows-2／upload |
| 变脸 | 全分辨率下载／缩放／时间轴缩放／收起轨道 | download／plus、minus／zoom-out、zoom-in／chevron-down |
| 变脸 | 合成／检测／人脸库／Segments 页签 | layers／scan-face／users-round／scissors |
| 变脸 | 合成方式／调试视图／XSeg | layers／eye／glasses |
| 变脸 | 检测模式 | git-branch（模式分叉） |
| 变脸 | 检测分辨率 | scan（工具栏按钮，右侧显示 1:1／1/2…） |
| 变脸 | 脸型 | ui:face-outline（无五官轮廓，唯一非 Lucide 图形） |
| 变脸 | 侵蚀／羽化 | shrink／circle-dashed |
| 变脸 | 色彩迁移／人脸缩放／超分 | palette／zoom-in／sparkles |
| 变脸 | 锐化／动态模糊／降噪／双三次降质／缓存帧格式 | diamond／gauge／activity／image-down／image |
| 变脸 | 播放／暂停／逐帧／跳转 | play、pause／step-back、step-forward／skip-back、skip-forward（全部空心） |
| 变脸 | 人脸勾选 | circle-dot（实心芯）／circle |
| 三端 | 菜单勾选／参数复位／下拉箭头 | check（CSS mask）／rotate-ccw（CSS mask）／chevrons-up-down（CSS 背景） |

删除并刷新是一个复合图形：缩小后的垃圾桶加刷新角标；角标底色使用 `var(--inset)`，与工具栏背景一致，不引入新的颜色字面量。

强制中止没有采用 Lucide 的 `square-stop`：它的内外两层都是描边，18px 下看起来像两个空心正方形，和原有的“外框＋实心芯”语义不符。改为 Lucide `square` 的单一实心圆角方块（`stop.fill` 的常见形态），只保留一个形状。

## 审计结论：实心／描边与 CSS 残留

以替换前的 SVG 为基线逐项比对后，最终保留 5 处实心状态：看板启动、三端标记点、人脸勾选。Lucide 只提供描边版，这些状态图形按原语义补回填充；人脸勾选用外环加 r=5 实心芯，因为 Lucide `circle-dot` 的 r=1 内圈在 16px 下几乎看不见。变脸播放／暂停与后退／前进 30 帧一度也补了实心，但按用户复核意见统一改回空心，与其余工具图标保持一致。

另外补掉了 4 类根本没进 SVG 替换的图形：普通下拉箭头、静默下拉的圆形底座箭头、参数复位箭头，以及菜单勾选／模型列表选中／导出阶段完成标记里的 `✓` 字符。它们现在统一使用 `chevron-down`、`rotate-ccw`、`check` 的 Lucide 路径；勾选图形集中在 `--icon-check`，菜单与行内状态共用。`tools/ui_lint.py` 已禁止 `✓` 字符图标，并新增图标清单检查：未标记的 SVG、缺失的 Lucide 资源、CSS 内嵌的非 Lucide 路径都会让 lint 失败。

仍属语义借用、需要人工判断的图形：锐化 `diamond`、羽化 `circle-dashed`、侵蚀 `shrink`、降噪 `activity`、双三次降质 `image-down`、批量导出 `upload`。它们不是实心／描边退化，但 Lucide 没有一一对应的名称；若要严格对应，需要再选型。

脸型在复核后改为 `ui:face-outline`：`user-round` 仍是带肩线的人形，`scan-face` 又强调五官，都不符合“脸型轮廓”。Lucide 没有无五官的脸型图形，因此在 `assets/icons/ui/face-outline.svg` 增加一个 24×24、2px、纯轮廓的椭圆脸型，作为全站唯一非 Lucide 图形；同步脚本用 `ui:` 前缀嵌入，lint 同时校验 `lucide/` 与 `ui/` 资源。

本轮修复的可视对照见 [audit-2026-10-20.html](ui-icons-lucide-2026-10/audit-2026-10-20.html)：左边替换前、右边现在，按钮内为实际尺寸，下方为放大图，并列出 CSS 残留与待确认的语义借用。

## 资源与实现边界

[SF-Symbols-JSON](https://github.com/qzrzz/SF-Symbols-JSON) 提供名称与私有区字符映射，不提供 SVG 或字体。Windows 浏览器无法仅凭 JSON 渲染这些图形。此路径已由用户改为先检索 Lucide SVG。统一 Regular 单色、currentColor，普通可用工具为强调蓝，hover 白色，禁用灰色无 hover 反馈，危险操作保留红色。符号替换保留按钮、事件、ARIA、动态 SVG ID 与选中状态，不替换整颗控件。

## 优先页面和候选名称

| 区域／用途 | 候选 SF Symbols 名称／方向 |
|---|---|
| 共用侧栏：看板 | rectangle.split.2x2 |
| 共用侧栏：相册 | photo.on.rectangle |
| 共用侧栏：换脸 | theatermasks.fill，保留用户选择 |
| 共用侧栏：遮罩 | eyeglasses，保留用户选择 |
| 共用侧栏：展开／收起 | sidebar.left |
| 共用侧栏：脸集 | folder |
| 看板：启动 | play.fill |
| 看板：保存 | square.and.arrow.down，替代软盘隐喻 |
| 看板：强制中止 | stop.circle |
| 看板：保存并退出 | power |
| 预览：类型／批次 | arrow.up.arrow.down／arrow.left.arrow.right |
| 预览：删除／撤销 | trash／arrow.uturn.backward |
| 预览：刷新／自动刷新 | arrow.clockwise／clock.arrow.circlepath |
| 预览与相册：标记点 | circle.grid.3x3，保留点网格语义 |
| 相册：返回／网格 | chevron.left／square.grid.2x2 |
| 相册：缩放 | minus／plus |
| 相册：新建文件夹 | folder.badge.plus |
| 相册：排序 | arrow.up.arrow.down |
| 相册：重复检查 | square.on.square |
| 相册：参照检查 | person.crop.rectangle.badge.magnifyingglass |
| 换脸：模型／视频 | cube／film |
| 换脸：导出 | square.and.arrow.up |
| 换脸：并排三栏／上下两栏 | rectangle.split.3x1／rectangle.split.1x2 |
| 换脸：人脸缩放／色彩迁移 | magnifyingglass／paintpalette |
| 换脸：超分 | sparkles |
| 换脸：锐化 | triangle.lefthalf.filled 候选，仍需视觉确认 |
| 换脸：侵蚀／羽化 | arrow.down.right.and.arrow.up.left／circle.dotted 候选 |
| 换脸：合成方式／XSeg | square.3.layers.3d／eyeglasses 候选 |
| 换脸：帧缓存格式 | photo，替代当前下载符号 |
| 时间轴：播放／暂停 | play.fill／pause.fill |
| 时间轴：逐帧前后 | backward.end／forward.end |
| 时间轴：切分／添加／删除 | scissors／plus／trash |
| 时间轴：撤销／重做 | arrow.uturn.backward／arrow.uturn.forward |

以上名称须在实际交付的符号版本中校验；字符表不等于可用的图形资产。

## 需要设计判断的项目

- 删除并刷新：一个单独符号很难完整表达两个动作，建议 trash 加小型刷新徽标，保留完整 tooltip。
- 动态模糊：需要体现运动拖影，不能用普通风或普通虚线圆冒充准确语义；待原版资源中比较拖影候选。
- 降噪与双三次降质：属于图像算法，SF Symbols 未必有直接对应名称，需要统一纹理／像素隐喻并保留文字。

## 代码入口

- 共用侧栏：assets/app-shell.js；生成副本在 WebUI/trainer.html 和 MergeStudio/ui/app-shell.js。
- 看板：WebUI/trainer.html、assets/monitor.css、assets/monitor-ui.js。
- 相册：tools/faceid_browser.py 的 HTML 模板、动态工具图形及状态切换。
- 换脸：MergeStudio/ui/index.html、js/params.js、js/app.js、js/timeline.js、js/cut-editor.js。

替换时需同时覆盖动态播放／暂停、相册复制／移动状态图形；仅替换初始 HTML 会在交互后恢复旧符号。MaskProcessor 的标注工具另需逐项核对功能语义，不通过共用侧栏推断其内部图形已经审完。
