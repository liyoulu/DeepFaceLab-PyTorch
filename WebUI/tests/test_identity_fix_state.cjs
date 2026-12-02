/*

跑法：node WebUI/tests/test_identity_fix_state.cjs
*/
const assert = require('node:assert/strict');
const eq = (actual, expected, msg) => assert.equal(JSON.stringify(actual), JSON.stringify(expected), msg);
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../../MergeStudio/ui/js/identity-fix.js'), 'utf8');

// 造一个最小 DOM 环境：模块加载时 init() 会因为找不到元素直接返回
const context = {
  window: {},
  document: {
    readyState: 'complete',
    getElementById: () => null,
    addEventListener() {},
    querySelector: () => null,
    createElement: () => ({ dataset: {}, style: {}, classList: { add() {}, remove() {} } }),
  },
  console,
};
context.window = context;
vm.createContext(context);
vm.runInContext(source, context);
const fix = context.MergeIdentityFix;
assert(fix, '模块要挂到 window.MergeIdentityFix');

const scores = (pairs) => pairs.map(([frame, score]) => ({ frame, score }));

// ── 推荐算法（与 Python 端同一语义） ─────────────────────────────────────
eq(fix.breaksAt(scores([[1, 0.62], [2, 0.41], [3, 0.5]]), 0.5), [2],
  '严格小于才算断裂');
eq(fix.breaksAt(scores([[1, 0.5]]), 0.5), [], '等值不算断裂');
eq(fix.rangesFromFrames([1204, 1205, 1206, 3200, 3202]),
  [{ start: 1204, end: 1206 }, { start: 3200, end: 3200 }, { start: 3202, end: 3202 }],
  'gap=1 时相差 2 帧要分段');
eq(fix.rangesFromFrames([3200, 3202], 2), [{ start: 3200, end: 3202 }],
  'gap=2 时合并');

const result = fix.recommend(scores([[10, 0.55], [11, 0.41], [12, 0.45]]), 0.5);
assert.equal(result.status, 'ok');
assert.equal(result.recommended, 0.4, '分数 0.41 需要阈值 <= 0.41，按 0.02 步长是 0.40');
eq(result.before, [11, 12]);
eq(result.ranges, [{ start: 11, end: 12 }]);
eq(result.after, []);

assert.equal(fix.recommend(scores([[1, 0.9]]), 0.5).status, 'no-breaks');
assert.equal(fix.recommend([], 0.5).status, 'no-breaks', '空输入不算错误');
assert.equal(fix.recommend(scores([[1, 0.02]]), 0.5).status, 'unfixable',
  '降到底也救不回来时要如实说');

// ── 五种状态 ─────────────────────────────────────────────────────────────
const noData = fix.describeState({ settings: { threshold: 0.5 }, scores: null });
assert.equal(noData.kind, 'no-data');
eq(noData.actions, ['diagnose'], '没数据要引导去诊断');

const busy = fix.describeState({ busy: true, settings: { threshold: 0.5 } });
assert.equal(busy.kind, 'busy');
eq(busy.actions, ['cancel'], '进行中必须能取消，不能堵住界面');

const failed = fix.describeState({ error: '连接中断', settings: { threshold: 0.5 } });
assert.equal(failed.kind, 'error');
eq(failed.actions, ['retry']);

const clean = fix.describeState({ settings: { threshold: 0.4 }, scores: scores([[1, 0.9]]) });
assert.equal(clean.kind, 'no-breaks');
eq(clean.actions, [], '没断裂就不要给应用按钮');

const ok = fix.describeState({ settings: { threshold: 0.5 }, scores: scores([[11, 0.41], [12, 0.45]]) });
assert.equal(ok.kind, 'ok');
eq(ok.actions, ['apply']);
assert.match(ok.headline, /断裂 2 帧/);
assert.match(ok.detail, /推荐 0\.40/);
eq(ok.ranges, [{ start: 11, end: 12 }]);

// ── 三种范围入口里的"手输帧号" ───────────────────────────────────────────
eq(fix.parseRanges('1204-1206, 3200-3218'),
  [{ start: 1204, end: 1206 }, { start: 3200, end: 3218 }]);
eq(fix.parseRanges('3200~3190'), [{ start: 3190, end: 3200 }], '反向输入要纠正');
eq(fix.parseRanges('5'), [{ start: 5, end: 5 }], '单帧');
eq(fix.parseRanges('abc, ,'), [], '垃圾输入返回空，不抛错');

// ── 键盘契约（源码级）：焦点进弹窗 / Tab 循环 / Esc 归还焦点 ──────────────
assert(source.includes('aria-expanded'), '按钮要维护 aria-expanded');
assert(/function trapTab/.test(source) && /event\.key === 'Tab'/.test(source), 'Tab 要在弹窗内循环');
assert(/event\.key === 'Escape'/.test(source) && /close\(true\)/.test(source), "Esc 关闭并把焦点还给图标");
assert(/first\.focus\(\)/.test(source), '打开后焦点进第一个可操作项');

// 右键入口：片段菜单要能带着范围打开弹窗
assert(typeof fix.openForRange === 'function', '对外要有 openForRange');
const cutSource = fs.readFileSync(path.join(__dirname, '../../MergeStudio/ui/js/cut-editor.js'), 'utf8');
assert(cutSource.includes('openForRange'), '片段右键菜单要接到 openForRange');
assert(/修复闪脸/.test(cutSource), '菜单里要有「修复闪脸」这一项');
assert(/row\.start/.test(cutSource) && /row\.end/.test(cutSource), '带的是该片段的帧范围');

// 框选：像素 -> 帧区间
const rng = fix.rangeFromPixels;
assert(typeof rng === 'function', '要暴露 rangeFromPixels');
eq(rng(100, 300, 100, 1000, 101), { start: 0, end: 20 }, '起点 0 帧');
eq(rng(300, 100, 100, 1000, 101), { start: 0, end: 20 }, '反向拖也算');
eq(rng(1100, 1200, 100, 1000, 101), { start: 100, end: 100 }, '超出右边界夹住');
assert.equal(rng(0, 100, 0, 0, 100), null, '宽度为 0 时不给范围');
eq(rng(5, 5, 0, 100, 1), { start: 0, end: 0 }, '总帧数 1 的极端');
const cssSource = fs.readFileSync(path.join(__dirname, '../../MergeStudio/ui/css/style.css'), 'utf8');
assert(/\.tl-marquee/.test(cssSource), '框选样式要存在');
assert(/border-radius: 0 var\(--r-2\) var\(--r-2\) 0/.test(cssSource),
  '轮廓与片段同形：左方右圆');
assert(/startMarquee/.test(source) && /stopMarquee/.test(source), '框选要能开能关');
assert(/框选/.test(source) || /marquee/.test(source), '弹窗里要有框选入口');

// 应用：局部阈值要能存下来并被导出使用
assert(typeof context.MergeIdentityFixApply === 'function', '要有全局应用回调');
const applied = context.MergeIdentityFixApply([{ start: 1207, end: 1209 }], 0.42);
eq(applied, [{ start: 1207, end: 1209, threshold: 0.42 }], '应用后要记下区间+阈值');
eq(fix.ranges(), [{ start: 1207, end: 1209, threshold: 0.42 }], '对外可读');
eq(context.MergeIdentityFixApply([{ start: 9, end: 3 }], 0.4), [], '反向区间丢弃');
eq(context.MergeIdentityFixApply([{ start: 1, end: 2 }], 'x'), [], '阈值非法时不应用');
fix.clearRanges();
eq(fix.ranges(), [], '可以清空');
const flowSource = fs.readFileSync(path.join(__dirname, '../../MergeStudio/ui/js/export-flow.js'), 'utf8');
assert(flowSource.includes('identity_threshold_ranges'), '导出请求要带上局部区间');

console.log('Identity fix popover: states, recommendation, range parsing and keyboard contract passed');
