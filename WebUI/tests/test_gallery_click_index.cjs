/* 点击选中异常：点 A 却选中了 A 右边那张。

   成因：格子的事件在创建时就捕获了下标 `i`（`(e) => faceClick(e, i)`）。
   删除图片现在是「就地更新」（`animateDeleteGap` 只重排 `data-idx`、不重建元素），
   捕获的 `i` 就变成了旧值 —— 于是点第 N 格，程序按旧下标去点亮第 N+删掉数量 格，
   表现就是「被点的位置本身不选中，右边一段距离的格子被选中」。

   这里把 `bindFaceEvents` 从 faceid_browser.py 里切出来，用假元素跑真实逻辑：
   改完 `data-idx` 之后点击，必须按新值回调。 */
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

const calls = [];
const context = {
  faceClick: (event, idx) => calls.push({ kind: 'click', idx: idx }),
  openLightbox: (img, url) => calls.push({ kind: 'dblclick', url: url }),
  showCtxMenu: (event, group, face) => calls.push({ kind: 'contextmenu', group: group, face: face }),
  // 右键现在会先"选中这一格"再弹菜单（和左键单击同一套选框）
  ensureContextSelection: (el) => calls.push({ kind: 'context-select', idx: Number(el.dataset.idx) }),
  encodeURIComponent: encodeURIComponent,
};
vm.createContext(context);
vm.runInContext(slice('function bindFaceEvents(', 'function faceClick('), context);

function makeEl(index) {
  const handlers = {};
  return {
    dataset: { idx: String(index) },
    addEventListener: (name, fn) => { handlers[name] = fn; },
    querySelector: () => ({ tag: 'img' }),
    click: () => handlers.click({ currentTarget: null }),
    dblclick: () => handlers.dblclick(),
    contextmenu: () => handlers.contextmenu({}),
  };
}

// 1) 正常情况下按自己的下标回调
const el = makeEl(7);
el.dataset.name = 'a.jpg';
  context.bindFaceEvents(el, 'faceid_group_000');
calls.length = 0;
el.click();
assert.deepEqual(calls, [{ kind: 'click', idx: 7 }]);

// 2) 关键场景：删除后就地重排了 data-idx（7 → 6），点击必须按新值
el.dataset.idx = '6';
calls.length = 0;
el.click();
assert.deepEqual(calls, [{ kind: 'click', idx: 6 }],
  '重排后要按 data-idx 回调，否则会选中右边那张');

// 3) 连删几张（下标连跳）也一样
el.dataset.idx = '3';
calls.length = 0;
el.click();
assert.deepEqual(calls, [{ kind: 'click', idx: 3 }]);

// 4) 双击/右键仍带着组名与文件名（这两个不依赖下标）
calls.length = 0;
el.dblclick();
el.contextmenu();
assert.equal(calls[0].kind, 'dblclick');
assert(calls[0].url.startsWith('/api/face/faceid_group_000/'), calls[0].url);
assert.deepEqual(calls[1], { kind: 'context-select', idx: 3 }, '右键先选上这一格');
assert.deepEqual(calls[2], { kind: 'contextmenu', group: 'faceid_group_000', face: 'a.jpg' });

// 5) 源码层面：makeFaceEl 不许再捕获 i
  assert(source.includes('bindFaceEvents(el, name);'), 'makeFaceEl 绑定一次（两参数）');
  assert(source.includes('el.dataset.name = f;'), '复用格子要更新 dataset.name');
  assert(source.includes('win.updateFaceEl('), '窗口化滚动走 updateFaceEl 复用节点');
assert(!/faceClick\(e,\s*i\)/.test(source), '不许再写 faceClick(e, i)（捕获创建时的下标）');

console.log('Gallery click index: uses live data-idx, survives delete reindex, dblclick/contextmenu intact');
