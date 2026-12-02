/* 删除图片的动画：被删的那张原地淡出，后面的图滑上来补位。

   两段动画各自独立验证：
   - 渐隐：只为「被删且当前渲染着」的图创建浮层副本，并在动画结束后移除；
   - 补位：活下来的图各自拿到 `translate(旧位置 - 新位置)` → `none` 的 FLIP 动画；
   - 数据/滚动：allFaces 去掉被删项、data-idx 重排、视口仍钉在原来第一张可见的图；
   - 减少动态效果（prefers-reduced-motion）下两段都不做，但状态照样更新。 */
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

const COLS = 4, ROWH = 100, CELL = 110;
const scrollTopOf = (kit) => kit.context.document.getElementById('scrollarea').scrollTop;
const rowTop = (i) => Math.floor(i / COLS) * ROWH;
const cellLeft = (i) => (i % COLS) * CELL;

function build(names, scrollTop, opts = {}) {
  const animations = [];        // {kind:'ghost'|'flip', el, keyframes}
  const counters = { painted: 0 };
  const ghosts = [];
  const state = {
    allFaces: names.slice(),
    gridWin: opts.window || null,
    scrollTop,
    painted: 0,   // 兼容旧断言（真值在 counters 里）
    reduced: !!opts.reduced,
    updateSelUI: () => {},
    paintCalls: [],
  };
  const scroll = {
    clientHeight: 400,
    get scrollTop() { return state.scrollTop; },
    set scrollTop(v) { state.scrollTop = v; },
    getBoundingClientRect: () => ({ top: 0, bottom: 400 }),
  };

  function makeEl(index, name) {
    const el = {
      dataset: { idx: String(index) },
      title: name,
      _removed: false,
      // 位置永远按"当前 data-idx"算：重排后测试才能量到真正的新位置
      getBoundingClientRect() {
        const i = Number(el.dataset.idx);
        const top = rowTop(i) - state.scrollTop;
        return { top, left: cellLeft(i), width: CELL - 10, height: ROWH - 10, bottom: top + ROWH - 10 };
      },
      animate(keyframes) { animations.push({ kind: 'flip', el, keyframes }); return { finished: Promise.resolve() }; },
      remove() { el._removed = true; const i = items.indexOf(el); if (i >= 0) items.splice(i, 1); },
      cloneNode() {
        const ghost = {
          dataset: {},
          style: {},
          classList: { add() {} },
          removeAttribute() {},
          animate(keyframes) { animations.push({ kind: 'ghost', el: ghost, keyframes }); return { finished: Promise.resolve() }; },
          remove() { const i = ghosts.indexOf(ghost); if (i >= 0) ghosts.splice(i, 1); },
        };
        ghosts.push(ghost);
        return ghost;
      },
    };
    return el;
  }

  let items = [];
  const fill = () => {
    items = state.allFaces
      .slice(opts.windowStart || 0, (opts.windowStart || 0) + (opts.windowCount || state.allFaces.length))
      .map((name, k) => makeEl((opts.windowStart || 0) + k, name));
  };
  fill();

  const grid = {
    get children() { return items; },
    querySelectorAll: () => items.slice(),
    querySelector: (sel) => {
      const m = /data-idx="(\d+)"/.exec(sel);
      return m ? items.find((el) => el.dataset.idx === m[1]) || null : null;
    },
  };
  const layer = { id: 'delete-layer', children: [], appendChild(node) { this.children.push(node); } };
  const state2 = { ...state };
  let layerCreated = 0;

  const context = state2;
  context.document = {
    getElementById: (id) => (id === 'grid' ? grid : id === 'scrollarea' ? scroll : id === 'delete-layer' ? (layerCreated ? layer : null) : null),
    createElement: () => { layerCreated++; return layer; },
    body: { appendChild() {} },
  };
  context.window = { matchMedia: () => ({ matches: context.reduced }) };
  context.selected = new Set();
  context.gridAnchor = undefined;
  context.updateSelUI = () => {};

  vm.createContext(context);
  vm.runInContext(slice('function anchorScrollTop(', '/*__FACE_WINDOW_END__*/'), context);
  vm.runInContext(slice('// ── 删除/移动后保持视口不跳', 'function stopGridWindow()'), context);
  // 窗口化分支的重绘：把窗口内容按新的 allFaces 重建成"当前视口附近 8 张"
  context.paintGridWindow = (win, force) => {
    counters.painted++;
    context.paintCalls.push({ force: !!force, total: win.total, scrollTop: context.document.getElementById('scrollarea').scrollTop });
    opts.windowStart = Math.floor((context.document.getElementById('scrollarea').scrollTop || 0) / ROWH) * COLS;
    opts.windowCount = 8;
    fill();
  };
  return { context, scroll, grid, animations, ghosts, layer, counters, get items() { return items; }, state: context };
}

// ── 1) 非窗口化：删掉第 6 张（下标 5），后面的图滑上来 ──────────────────────
{
  const names = Array.from({ length: 12 }, (_, i) => `f${String(i).padStart(2, '0')}`);
  const kit = build(names, 110);                       // 第 1 行顶部 100 → 第一张可见 = f04，偏移 10
  const before = new Map(kit.items.map((el) => [el.title, el.getBoundingClientRect()]));
  const ok = kit.context.animateDeleteGap(['f05']);
  assert.equal(ok, true);

  // ① 渐隐：只有被删的那张有副本
  assert.equal(kit.ghosts.length, 1, '只为被删的图创建副本');
  const ghostAnim = kit.animations.filter((a) => a.kind === 'ghost');
  assert.equal(ghostAnim.length, 1);
  assert.equal(ghostAnim[0].keyframes[0].opacity, 1, '从可见开始');
  assert.equal(ghostAnim[0].keyframes[1].opacity, 0, '淡到透明');

  // ② 数据：少了那一张，序号重排
  assert.equal(kit.context.allFaces.length, 11);
  assert(!kit.context.allFaces.includes('f05'));
  assert.deepEqual(kit.items.map((el) => el.dataset.idx), ['0', '1', '2', '3', '4', '5', '6', '7', '8', '9', '10']);
  assert.equal(scrollTopOf(kit), 110, '锚点图 f04 没动 → 滚动位置不动');

  // ③ 补位：每个活下来的图都从旧位置滑到新位置
  const flips = kit.animations.filter((a) => a.kind === 'flip');
  if (!flips.length) console.log('DEBUG', JSON.stringify({anim: kit.animations.length, ghosts: kit.ghosts.length, faces: kit.context.allFaces.length, idx: kit.items.map(el => el.dataset.idx), titles: kit.items.map(el => el.title)}));
  const byName = new Map(flips.map((a) => [a.el.title, a]));
  assert(!byName.has('f05'), '被删的图不参与补位');
  assert.equal(byName.size, 6, '只有"被删那张后面"的 6 张需要动');
  // f06 旧下标 6 → 新下标 5：往左挪一格
  const f06 = before.get('f06');
  const f06new = { left: cellLeft(5), top: rowTop(5) - scrollTopOf(kit) };
  assert.equal(byName.get('f06').keyframes[0].transform,
    `translate(${f06.left - f06new.left}px,${f06.top - f06new.top}px)`);
  assert.equal(byName.get('f06').keyframes[0].transform, 'translate(110px,0px)', '同排左移一格');
  // f08 旧下标 8（第 2 行第 0 列）→ 新下标 7（第 1 行第 3 列）：斜着补上来
  assert.equal(byName.get('f08').keyframes[0].transform, 'translate(-330px,100px)');
  assert.equal(byName.get('f08').keyframes[1].transform, 'none', '动画终点是原位');
  // 锚点 f04 和它前面的 f00..f03 一动不动：连 animate 都不该被调用
  for (const still of ['f00', 'f01', 'f02', 'f03', 'f04']) {
    assert(!byName.has(still), '前面的图 ' + still + ' 不该有动画');
  }
}

// ── 2) 窗口化：滚到中段删掉视口里的一张，重绘后仍钉在原来那张 ──────────────
{
  const names = Array.from({ length: 200 }, (_, i) => `f${String(i).padStart(3, '0')}`);
  const win = { cols: COLS, rowH: ROWH, total: names.length, firstRow: -1, lastRow: -1 };
  const kit = build(names, rowTop(80) + 20, { window: win, windowStart: 80, windowCount: 8 });
  const anchor = kit.context.gridAnchor();
  assert.equal(anchor.name, 'f080');
  kit.context.animateDeleteGap([anchor.name]);         // 连锚点自己都删掉
  assert.equal(win.total, 199, '窗口的 total 要跟着变');
  assert.equal(kit.counters.painted, 1, '窗口化分支重绘一次');
  assert.notEqual(scrollTopOf(kit), 0, '不许跳回顶部');
  // 锚点被删 → 落到"原来那个下标上的下一张"（80），行首 + 原来的行内偏移
  assert.equal(scrollTopOf(kit), rowTop(80) + 20, '落到原来那个位置上的下一张');
}

// ── 3) 减少动态效果：状态照改，两段动画都不做 ──────────────────────────────
{
  const names = Array.from({ length: 8 }, (_, i) => `g${i}`);
  const kit = build(names, 0, { reduced: true });
  kit.context.animateDeleteGap(['g0']);
  assert.equal(kit.context.allFaces.length, 7);
  assert.equal(kit.ghosts.length, 0, 'reduced-motion 不做渐隐');
  assert.equal(kit.animations.length, 0, 'reduced-motion 不做补位');
}

// 源码层再钉一次：两条删除入口都走动画（不是整屏 openGroup）
assert(source.includes('animateDeleteGap(names);'), 'deleteSelected / ctxDelete 要调动画');
assert(source.includes('#delete-layer'), '浮层样式要在');
assert(source.includes('.delete-ghost'), '副本样式要在');

console.log('Gallery delete animation: ghost fade-out, FLIP refill, anchor kept, reduced-motion respected');
