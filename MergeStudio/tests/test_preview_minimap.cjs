const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const app = fs.readFileSync(path.join(__dirname, '../ui/js/app.js'), 'utf8');
const start = app.indexOf('// ── Synchronized Preview Zoom/Pan');
const end = app.indexOf('// ── Timeline track collapse toggle', start);
assert.ok(start !== -1 && end > start);
const previewZoom = app.slice(start, end);

function element(properties = {}) {
  const listeners = new Map();
  const attributes = new Map();
  return {
    style: {},
    classList: { add() {}, toggle() {} },
    setAttribute: (name, value) => attributes.set(name, value),
    removeAttribute: name => attributes.delete(name),
    getAttribute: name => attributes.get(name),
    addEventListener(type, listener) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(listener);
    },
    fire(type, event = {}) {
      return Promise.all((listeners.get(type) || []).map(listener =>
        listener({ button: 0, preventDefault() {}, stopPropagation() {}, ...event })));
    },
    ...properties
  };
}

function fixture(fit, preview, { pixelRatio = 1, img, originalFit } = {}) {
  const canvas = element({ width: 300, height: 200, offsetLeft: 0, offsetTop: 0, _fit: fit, _lastImg: img });
  const panel = element({
    id: 'preview-swapped', clientWidth: 300, clientHeight: 200,
    querySelector: () => canvas,
    getBoundingClientRect: () => ({ left: 0, top: 0 })
  });
  const original = originalFit && element({ width: 300, height: 200, offsetLeft: 0, offsetTop: 0, _fit: originalFit });
  const panels = original ? [
    element({ id: 'preview-original', clientWidth: 300, clientHeight: 200, querySelector: () => original }),
    panel
  ] : [panel];
  const minimap = element({
    clientLeft: 1, clientTop: 1,
    getBoundingClientRect: () => ({ left: 10, top: 20 })
  });
  const box = element();
  const fitButton = element();
  const focusButton = element();
  const nodes = {
    'preview-area': element({ querySelectorAll: () => panels }),
    'pz-minimap': minimap,
    'pz-mini-box': box,
    'pz-mini-thumb': element({ getContext: () => ({ clearRect() {}, drawImage() {} }) }),
    'pz-fit': fitButton,
    'pz-face': focusButton
  };
  const document = element({ getElementById: id => nodes[id] });
  const app = { state: { videoPath: 'source.mp4' }, _frameGen: 0, setStatus() {} };
  const window = { App: app, devicePixelRatio: pixelRatio, WorkspaceProject: { active: () => true, preview } };
  vm.runInNewContext(previewZoom, { document, window });
  fitButton.fire('click');
  return {
    zoom() { panel.fire('wheel', { clientX: 75, clientY: 50, deltaY: -Math.log(2) * 1000 }); },
    commit(frame, faces, size = [2400, 1600]) {
      window.MSFaceFocus.setFrame({
        path: app.state.videoPath, generation: ++app._frameGen,
        sequenceFrame: frame, size, faces
      });
    },
    focus: () => focusButton.fire('click'),
    fit: () => fitButton.fire('click'),
    fitPressed: () => fitButton.getAttribute('aria-pressed'),
    focusPressed: () => focusButton.getAttribute('aria-pressed'),
    box: () => ['left', 'top', 'width', 'height'].map(key => parseFloat(box.style[key])),
    transform: (view = canvas) => view.style.transform.match(/-?[\d.]+/g).map(Number),
    original,
    down(x, y) { minimap.fire('mousedown', { clientX: x + 11, clientY: y + 21 }); },
    move(x, y) { document.fire('mousemove', { clientX: x + 11, clientY: y + 21 }); },
    up() { document.fire('mouseup'); }
  };
}

test('the viewport follows the minimap drag on a letterboxed axis at fit zoom', () => {
  const ui = fixture({ x: 50, y: 0, w: 200, h: 200 });
  const [left, top, width, height] = ui.box();
  ui.down(left + width / 2, top + height / 2);
  ui.move(left + width / 2 + 9, top + height / 2);
  assert.equal(ui.box()[0], left + 9);
  assert.deepEqual(ui.transform(), [1, -30, 0]);
});

test('the rectangle tracks both viewport axes when zoomed in', () => {
  const ui = fixture({ x: 0, y: 0, w: 300, h: 200 });
  ui.zoom();
  const [left, top, width, height] = ui.box();
  assert.deepEqual([width, height], [60, 40]);
  ui.down(left + width / 2, top + height / 2);
  ui.move(left + width / 2 + 8, top + height / 2 + 4);
  assert.deepEqual(ui.box(), [left + 8, top + 4, width, height]);
  assert.deepEqual(ui.transform(), [2, -95, -60]);
});

test('clicking outside the rectangle centers on the map point within pan limits', () => {
  const ui = fixture({ x: 0, y: 0, w: 300, h: 200 });
  ui.zoom();
  ui.down(100, 36);
  assert.deepEqual(ui.transform(), [2, -150, -40]);
  assert.deepEqual(ui.box(), [60, 16, 60, 40]);
});

const fullFit = { x: 0, y: 0, w: 300, h: 200 };
const faces = [{ rect: [800, 480, 1120, 800] }];

test('focus inspects just the current source preview when it has no face coordinates', async () => {
  const calls = [];
  const ui = fixture(fullFit, async (...args) => {
    calls.push(args);
    return { faces };
  });
  ui.commit(12, null);
  assert.deepEqual(calls, []);
  await ui.focus();
  assert.deepEqual(calls, [[12, true]]);
  assert.equal(ui.focusPressed(), 'true');
  assert.deepEqual(ui.transform(), [4, -82.5, -55]);
  await ui.focus();
  assert.deepEqual(ui.transform(), [1, 0, 0]);
});

test('focus recenters after a minimap drag using the existing face coordinates', async () => {
  const ui = fixture(fullFit);
  ui.commit(12, faces);
  await ui.focus();
  const focused = ui.transform();
  const [left, top, width, height] = ui.box();
  ui.down(left + width / 2, top + height / 2);
  ui.move(left + width / 2 + 8, top + height / 2);
  ui.up();
  assert.ok(ui.transform()[1] < focused[1]);
  assert.equal(ui.focusPressed(), 'false');
  await ui.focus();
  assert.deepEqual(ui.transform(), focused);
  assert.equal(ui.focusPressed(), 'true');
});

test('a late inspection result cannot zoom the next preview frame', async () => {
  let finish;
  const ui = fixture(fullFit, () => new Promise(resolve => { finish = resolve; }));
  ui.commit(12, null);
  const pending = ui.focus();
  ui.commit(13, null);
  finish({ faces });
  await pending;
  assert.deepEqual(ui.transform(), [1, 0, 0]);
  assert.equal(ui.focusPressed(), 'false');
});

test('face focus limits small faces to the available source pixels and keeps them centered', async () => {
  const ui = fixture(fullFit);
  ui.commit(12, [{ rect: [180, 190, 220, 210] }], [600, 400]);
  await ui.focus();
  assert.deepEqual(ui.transform(), [2, -25, -50]);
});

test('face focus recenters without extra zoom if the fitted image is already upscaled', async () => {
  const ui = fixture(fullFit);
  ui.commit(12, [{ rect: [40, 40, 60, 60] }], [150, 100]);
  await ui.focus();
  assert.deepEqual(ui.transform(), [1, 50, 0]);
});

test('face focus uses the decoded preview resolution against CSS display pixels', async () => {
  const ui = fixture(fullFit, undefined, {
    pixelRatio: 2, img: { naturalWidth: 900, naturalHeight: 600 }
  });
  ui.commit(12, faces);
  await ui.focus();
  assert.equal(ui.transform()[0], 3);
});

test('original and lower-resolution result zoom together and account for encoded letterboxing', async () => {
  const ui = fixture({ x: 50, y: 0, w: 200, h: 200 }, undefined, {
    pixelRatio: 2,
    img: { naturalWidth: 400, naturalHeight: 400 },
    originalFit: { x: 0, y: 25, w: 300, h: 150 }
  });
  ui.commit(12, [{ rect: [800, 240, 1120, 480] }], [2400, 1200]);
  await ui.focus();
  assert.deepEqual(ui.transform(), [2, -55, -30]);
  assert.deepEqual(ui.transform(ui.original), [2, -45, -20]);
});


test('fit and face focus highlight only the current preview mode', async () => {
  const ui = fixture({ x: 0, y: 0, w: 300, h: 200 });
  assert.deepEqual([ui.fitPressed(), ui.focusPressed()], ['true', 'false']);
  ui.commit(0, [{rect: [800, 500, 1200, 900]}]);
  await ui.focus();
  assert.deepEqual([ui.fitPressed(), ui.focusPressed()], ['false', 'true']);
  await ui.fit();
  assert.deepEqual([ui.fitPressed(), ui.focusPressed()], ['true', 'false']);
  ui.zoom();
  assert.deepEqual([ui.fitPressed(), ui.focusPressed()], ['false', 'false']);
});
