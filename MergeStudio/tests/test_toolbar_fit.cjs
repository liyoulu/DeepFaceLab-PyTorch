const test = require('node:test'), assert = require('node:assert/strict');
const Fit = require('../ui/js/toolbar-fit.js');

function el(id, extra = {}) {
  const handlers = {};
  return Object.assign({
    id, dataset: {}, style: {}, classList: { add() {}, remove() {} },
    title: '', attrs: {},
    setAttribute(name, value) { this.attrs[name] = String(value); },
    getAttribute(name) { return this.attrs[name] ?? null; },
    addEventListener(name, fn) { (handlers[name] ||= []).push(fn); },
    fire(name, event = {}) { (handlers[name] || []).forEach(fn => fn(event)); },
    getBoundingClientRect() { return { left: 10, bottom: 40, right: 40 }; },
    focus() {}, select() {}, click() {},
  }, extra);
}

test('the toolbar gives up low-value controls first, then the frame field, then fit', () => {
  const wide = Fit.plan(1200), mid = Fit.plan(900), narrow = Fit.plan(760), tiny = Fit.plan(620);
  assert.equal(wide.tier, 'wide');
  assert.deepEqual([...wide.hidden], []);
  assert.equal(mid.tier, 'mid');
  assert.deepEqual([...mid.hidden], ['cut-redo']);
  assert.equal(narrow.tier, 'narrow');
  assert.deepEqual([...narrow.hidden], ['cut-redo', 'frame-jump-input']);
  assert.equal(tiny.tier, 'tiny');
  assert.deepEqual([...tiny.hidden], ['cut-redo', 'frame-jump-input']);
});

test('play, seek and repair are never put away', () => {
  const never = ['cut-split', 'cut-undo', 'cut-repair', 'transport-controls', 'timecode', 'zoom-in', 'zoom-out', 'toolbar-more'];
  for (const width of [400, 700, 880, 2000]) {
    const hidden = Fit.plan(width).hidden;
    for (const id of never) assert.equal(hidden.includes(id), false, id + ' 在 ' + width + 'px 下被收起了');
  }
});

test('the menu names the controls it took away', () => {
  assert.deepEqual([...Fit.labels(Fit.plan(900).hidden)], ['重做剪辑']);
  assert.deepEqual([...Fit.labels(Fit.plan(620).hidden)].at(-1), '跳转到帧');
});

test('attaching marks the row and opens a menu with the collapsed controls', () => {
  const row = el('frame-jumper', { clientWidth: 900 });
  const more = el('toolbar-more');
  const input = el('frame-input');
  const timecode = el('timecode');
  const nodes = {
    'frame-jumper': row, 'toolbar-more': more, 'frame-input': input, 'timecode': timecode,
    'cut-redo': el('cut-redo', { title: '重做剪辑' }),
  };
  const doc = { getElementById: id => nodes[id] || null };
  let menu = null;
  global.window = { Timeline: { _showContextMenu: (x, y, items) => { menu = items; } }, addEventListener() {} };
  global.ResizeObserver = class { observe() {} };
  global.requestAnimationFrame = fn => fn();
  const api = Fit.attach(doc);
  assert.equal(row.dataset.w, 'mid');
  assert.equal(more.hidden, false, '有收纳出来的动作时「更多」才出现');
  assert.match(more.title, /重做剪辑/);
  more.fire('click', { stopPropagation() {} });
  assert.deepEqual([...menu].map(item => item.label), ['重做剪辑']);
  assert.ok(api);
});
