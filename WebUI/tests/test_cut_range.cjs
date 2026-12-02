/* cutRange：把 [start,end] 从片段表里切出来并打补丁（框选右键菜单的基础）。
 *
 * 为什么需要它：现有模型只有"片段级"操作（add/split/remove/setMode），
 * 没有"对任意帧区间操作"。框选给的是 {start,end}，所以要有这个纯函数。
 *
 * 跑法：node WebUI/tests/test_cut_range.cjs
 */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const { cutRange } = require(path.join(__dirname, '../../MergeStudio/ui/js/cut-segments.js'));

const rows = () => ([
  { id: 1, start: 0, end: 99, mode: 'swap' },
  { id: 2, start: 100, end: 199, mode: 'swap' },
]);

const shape = (list) => list.map((r) => [r.start, r.end, r.mode || 'swap']);
const eq = (a, b, msg) => assert.equal(JSON.stringify(a), JSON.stringify(b), msg);

// 区间落在单个片段中间 → 切成三段，中间那段打补丁
const mid = cutRange(rows(), 40, 59, { mode: 'original' }, 200);
eq(shape(mid), [[0, 39, 'swap'], [40, 59, 'original'], [60, 99, 'swap'], [100, 199, 'swap']],
  '中间区间要切出独立片段');

// 跨片段
const across = cutRange(rows(), 80, 120, { mode: 'original' }, 200);
eq(shape(across), [[0, 79, 'swap'], [80, 120, 'original'], [121, 199, 'swap']],
  '跨片段也要合成一段');

// 与片段边界对齐时不产生碎片
const aligned = cutRange(rows(), 100, 199, { mode: 'original' }, 200);
eq(shape(aligned), [[0, 99, 'swap'], [100, 199, 'original']], '正好对齐旧边界');

// 越界夹紧
const clamped = cutRange(rows(), -20, 9999, { mode: 'original' }, 200);
eq(shape(clamped), [[0, 199, 'original']], '越界要夹到 [0,total-1]');

// 反向区间（拖框从右往左）也要正确
const reversed = cutRange(rows(), 59, 40, { mode: 'original' }, 200);
eq(shape(reversed), [[0, 39, 'swap'], [40, 59, 'original'], [60, 99, 'swap'], [100, 199, 'swap']],
  '反向拖框=同一区间');

// 开放式片段（end=null）切完，尾巴仍是开放式的
const open = cutRange([{ id: 1, start: 0, end: null, mode: 'swap' }], 10, 19, { mode: 'original' }, 100);
eq(open.map((r) => [r.start, r.end, r.mode]), [[0, 9, 'swap'], [10, 19, 'original'], [20, null, 'swap']],
  '开放式片段要保住 open 尾巴');

// 不修改原数组
const source = rows();
cutRange(source, 40, 59, { mode: 'original' }, 200);
eq(shape(source), [[0, 99, 'swap'], [100, 199, 'swap']], '纯函数不能改入参');

// 非法区间原样返回
const same = rows();
// 单帧也算合法区间（框选只拖了一格）
eq(shape(cutRange(same, 50, 50, { mode: 'original' }, 200)),
  [[0, 49, 'swap'], [50, 50, 'original'], [51, 99, 'swap'], [100, 199, 'swap']], '单帧区间');
assert.equal(cutRange(same, NaN, 10, {}, 200), same, 'NaN 直接返回原引用');

// 补丁只覆盖给定字段
const patched = cutRange(rows(), 10, 19, { person_mode: 'unknown' }, 200);
assert.equal(patched[1].mode, 'swap', '没给的字段保持原值');
assert.equal(patched[1].person_mode, 'unknown');

// 认人结果入轨：逐帧状态 -> 短段
const { rowsFromIdentity } = require(path.join(__dirname, '../../MergeStudio/ui/js/cut-segments.js'));
eq(rowsFromIdentity([
  { frame: 10, status: 'matched' },
  { frame: 11, status: 'unmatched' },
  { frame: 12, status: 'unmatched' },
  { frame: 13, status: 'ambiguous' },
  { frame: 14, status: 'unmatched' },
], 20), [{ start: 11, end: 12, status: 'unmatched' }, { start: 13, end: 13, status: 'ambiguous' },
        { start: 14, end: 14, status: 'unmatched' }], '连续同状态合成一段，matched 不入轨');
eq(rowsFromIdentity([{ frame: 5, status: 'unmatched' }, { frame: 9, status: 'unmatched' }], 20),
  [{ start: 5, end: 5, status: 'unmatched' }, { start: 9, end: 9, status: 'unmatched' }],
  '中间隔着正常帧就不能合并');
eq(rowsFromIdentity([{ frame: 30, status: 'unmatched' }, { frame: -1, status: 'unmatched' }], 20), [],
  '越界帧丢弃');
eq(rowsFromIdentity(null, 20), [], '没数据返回空数组');

// 区间 -> 逐帧分数（弹窗推荐的输入）
const { identityScores } = require(path.join(__dirname, '../../MergeStudio/ui/js/cut-segments.js'));
eq(identityScores([
  { start: 10, end: 12, status: 'identity_unmatched', score: 0.41 },
  { start: 13, end: 13, status: 'matched', score: 0.7 },
  { start: 20, end: 21, status: 'identity_ambiguous', score: 0.47 },
]).map(r => [r.frame, r.score]), [[10, 0.41], [11, 0.41], [12, 0.41], [20, 0.47], [21, 0.47]],
  '只展开坏段，段内用最低分');
eq(identityScores([{ start: 1, end: 5, status: 'identity_unmatched' }]), [], '没分数就不参与推荐');
eq(identityScores([{ start: 1, end: 2, status: 'identity_unmatched', score: 0.4 }], 1).length, 1, '上限生效');
eq(identityScores(null), [], '空输入安全');
const uiSource = fs.readFileSync(path.join(__dirname, '../../MergeStudio/ui/js/analysis-ui.js'), 'utf8');
assert(/window\.MergeIdentityFixScores=rows\.length\?rows:null/.test(uiSource), '诊断完要发布给弹窗');
assert(/window\.MergeIdentityFixScores=null/.test(uiSource), '重置时要清掉旧分数');

console.log('cutRange: split, span, clamp, reverse, open-ended, purity and patch passed');
