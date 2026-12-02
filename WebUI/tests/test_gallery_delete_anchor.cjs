/* 删除图片后的视口行为：必须始终"锚定第一张可见的图"，不许跳顶、也不许停留在旧像素。

   现象（2026-10-21）：删除某张图后，前面的图有时不动、有时整个画面突然瞬移。
   原因：`openGroup` 重新载入时不记锚点——大群组那边 `startGridWindow` 把 scrollTop 重置成 0（跳顶），
   小群组那边只是"像素没变、内容变短"（前面的图被顶掉）。两条路表现不同，所以"有时…有时…"。

   这里把 `gridAnchor` / `restoreGridAnchor` 从 faceid_browser.py 里切出来，用假 DOM 跑真实逻辑。 */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../../tools/faceid_browser.py'), 'utf8');

function slice(startMarker, endMarker) {
  const start = source.indexOf(startMarker);
  const end = source.indexOf(endMarker, start);
  assert(start >= 0 && end > start, `fences missing: ${startMarker}`);
  return source.slice(start, end);
}

const COLS = 8, ROWH = 124, VIEW_H = 800, TOTAL = 400;
const names = Array.from({ length: TOTAL }, (_, i) => `f${String(i).padStart(3, '0')}`);
const rowTop = (index) => Math.floor(index / COLS) * ROWH;

const state = {
  allFaces: names.slice(),
  gridWin: null,
  painted: 0,
  paintGridWindow: () => { state.painted++; },
  document: { getElementById: () => null, querySelector: () => null },
};
vm.createContext(state);
vm.runInContext(slice('function anchorScrollTop(', '/*__FACE_WINDOW_END__*/'), state);
vm.runInContext(slice('// ── 删除/移动后保持视口不跳', 'function stopGridWindow()'), state);

// ── 假 DOM：scrollarea + grid，格子按"全局下标 × 行高 − scrollTop"定位 ───────────
let items = [];
const scroll = {
  scrollTop: 0,
  clientHeight: VIEW_H,
  getBoundingClientRect: () => ({ top: 0, bottom: VIEW_H }),
};
function layout(windowStart = 0, windowCount = 40, withAnchorFace = true) {
  items = [];
  for (let i = windowStart; i < windowStart + windowCount && i < state.allFaces.length; i++) {
    if (!withAnchorFace && i === windowStart) continue;
    const top = rowTop(i) - scroll.scrollTop;
    items.push({ dataset: { idx: String(i) }, getBoundingClientRect: () => ({ top, bottom: top + ROWH }) });
  }
}
state.document.getElementById = (id) => (id === 'scrollarea' ? scroll : id === 'grid' ? grid : null);
// children 必须是活的：每次 layout() 都会换一批元素
const grid = { get children() { return items; }, querySelectorAll: () => items };
state.allFaces = names.slice();
layout(0, 40);

// ── 1) 采集锚点：第一张"没被滚出视口上方"的图 + 行内偏移 ─────────────────────
scroll.scrollTop = rowTop(40) + 30;                       // 第 40 张那一行，行内滚掉 30px
layout(40, 40);
const anchor = state.gridAnchor();
assert.equal(anchor.name, 'f040', '锚点 = 第一张可见的图');
assert.equal(anchor.index, 40);
assert.equal(anchor.offset, 30, '偏移 = 视口顶比这张图顶高多少');

// ── 2) 删掉锚点后面的 3 张：锚点下标不变 → scrollTop 也不变（前面的图一动不动）──
state.allFaces.splice(60, 3);
layout(40, 37);
state.gridWin = { cols: COLS, rowH: ROWH };
state.restoreGridAnchor(anchor);
assert.equal(scroll.scrollTop, rowTop(40) + 30, '删后面的图，视口不动');

// ── 3) 删掉锚点前面的 5 张：锚点换成 35 号，视口跟着上移 5 格但屏幕位置不变 ─────
state.allFaces = names.slice(5);
layout(35, 37);
scroll.scrollTop = rowTop(40) + 30;                       // 模拟"重载后被重置成旧像素"
state.restoreGridAnchor(anchor);
assert.equal(scroll.scrollTop, rowTop(35) + 30, '锚点图在屏幕上位置不变');
assert.equal(rowTop(35) - scroll.scrollTop, -30, '偏移量仍然是 -30');

// ── 4) 锚点自己被删：不许跳顶，落到同一个下标位（夹到末尾）───────────────────
state.allFaces = names.filter((n) => n !== 'f040');
layout(40, 37);
scroll.scrollTop = 0;                                     // startGridWindow 的跳顶
state.restoreGridAnchor(anchor);
assert.notEqual(scroll.scrollTop, 0, '锚点被删也不能回到顶部');
assert.equal(scroll.scrollTop, rowTop(40) + 30, '落到"原来那个位置上的下一张"');

// ── 5) 大群组清空到 0 张：不炸 ──────────────────────────────────────────────
state.allFaces = [];
scroll.scrollTop = 0;
state.restoreGridAnchor(anchor);
assert.equal(scroll.scrollTop, 0);

// ── 6) 非窗口化（小群组）分支：用元素实测位置反推 ────────────────────────────
state.allFaces = names.slice(0, 60);
state.gridWin = null;
scroll.scrollTop = rowTop(10) + 12;
layout(0, 60);
state.document.querySelector = (sel) => {
  const m = /data-idx="(\d+)"/.exec(sel);
  return m ? items.find((el) => el.dataset.idx === m[1]) || null : null;
};
state.restoreGridAnchor({ name: 'f010', index: 10, offset: 12 });
assert.equal(scroll.scrollTop, rowTop(10) + 12, '小群组按元素实测位置复位');

// 源码层面再钉一次：重新载入时确实会采集/恢复锚点
assert(source.includes("const anchor = (opts && 'anchor' in opts)"), 'openGroup 要接受/采集锚点');
assert(source.includes('if (anchor) restoreGridAnchor(anchor);'), 'openGroup 渲染后要复位');
assert(source.includes('const reloading = currentGroup === name;'), '只在同组重载时采集');

console.log('Gallery delete anchor: same image pinned, deletions above/below handled, no jump to top');
