const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {test} = require('node:test');
const source = fs.readFileSync(path.join(__dirname, '../../MergeStudio/ui/js/analysis-ui.js'), 'utf8');

function setup() {
  const nodes = new Map(), requests = [];
  const get = id => {
    if (!nodes.has(id)) nodes.set(id, {textContent: '', options: [], replaceChildren() {}, add(option) {this.options.push(option);}});
    return nodes.get(id);
  };
  const buttons = ['analyze', 'continuity', 'redetect', 'assign', 'apply', 'adjust', 'close', 'cancel', 'undo']
    .map(action => ({dataset: {action}, disabled: false}));
  const app = {state: {videoPath: 'test.mp4', totalFrames: 300, fps: 30, config: {}, detector: 'scrfd', landmarker: '2d106'}, setStatus() {}};
  const identity = {prepare: async () => ({face_db: {}, face_model_map: {}}), personReferences: () => ({}), settings: () => ({scope: 'all', threshold: .6})};
  const context = vm.createContext({
    window: {CutEditor: {selectedRange: () => ({start: 0, end: 299})}}, App: app, MergeIdentity: identity,
    document: {getElementById: get, addEventListener() {}, querySelector: () => null},
    Option: function(label, value) {return {label, value};}, setTimeout: fn => fn(),
    fetch: async (url, options) => {
      requests.push({url, body: options.body && JSON.parse(options.body)});
      let data = {};
      if (url.includes('/analysis/jobs')) data = url.endsWith('/intervals') ? {intervals: []} : {id: 'job-1', status: 'complete', summary: {matched: 2}};
      return {ok: true, json: async () => data};
    }
  });
  vm.runInContext(source, context);
  const ui = context.window.MergeAnalysis;
  ui.dialog = {open: false, showModal() {this.open = true;}, close() {this.open = false;}, querySelectorAll: selector => selector === '[data-action]' ? buttons : []};
  ui.create = () => {};
  return {ui, app, identity, get, requests, buttons, context};
}

test('right-click diagnosis sends the selected inclusive range, rather than the default whole video', async () => {
  const {ui, requests, get} = setup();
  await ui.diagnoseRange({start: 60, end: 119});
  const request = requests.find(r => r.url === '/api/analysis/jobs').body;
  assert.equal(request.start, 60);
  assert.equal(request.end, 119);
  assert.equal(request.video_path, 'test.mp4');
  assert.equal(get('analysis-range-time').textContent, '00:00:02.000 — 00:00:04.000');
  assert.match(get('analysis-range-frames').textContent, /2.00 秒 · 60 帧/);
  assert.equal(ui.job.status, 'complete');
  assert.equal(ui.busy, false);
});

test('whole-video selection and a single frame keep their exact boundaries', async () => {
  const {ui, requests, get} = setup();
  await ui.open();
  assert.equal(ui.range().end, 299);
  await ui.diagnoseRange({start: 299, end: 299});
  const request = requests.find(r => r.url === '/api/analysis/jobs').body;
  assert.equal(request.start, 299);
  assert.equal(request.end, 299);
  assert.match(get('analysis-range-frames').textContent, /1 帧/);
  assert.equal(get('analysis-range-time').textContent, '00:00:09.967 — 00:00:10.000');
});

test('changing to another segment discards its predecessor job and repair plan', async () => {
  const {ui, buttons} = setup();
  await ui.diagnoseRange({start: 10, end: 19});
  ui.plan = {status: 'complete', affected_frames: 5};
  await ui.open(null, {start: 40, end: 49});
  assert.equal(ui.job, null);
  assert.equal(ui.plan, null);
  assert.equal(buttons.find(b => b.dataset.action === 'apply').disabled, true);
  assert.equal(buttons.find(b => b.dataset.action === 'redetect').disabled, true);
});

test('choosing a diagnosed subrange keeps the diagnosis but invalidates the previous repair plan', async () => {
  const {ui} = setup();
  await ui.diagnoseRange({start: 10, end: 99});
  const job = ui.job;
  ui.plan = {status: 'complete', affected_frames: 5};
  ui.setRange({start: 20, end: 29});
  assert.equal(ui.job, job);
  assert.equal(ui.plan, null);
});

test('unfinished, missing and out-of-bounds selections cannot submit a diagnosis', async () => {
  const {ui, requests} = setup();
  for (const range of [null, {start: 2, end: null}, {start: 2, end: 300}, {start: 10, end: 9}]) await ui.diagnoseRange(range);
  assert.equal(requests.filter(r => r.url === '/api/analysis/jobs').length, 0);
});

test('a running diagnosis keeps its range when a different segment is requested', async () => {
  const {ui, requests} = setup();
  await ui.open(null, {start: 10, end: 19});
  ui.busy = true;
  await ui.diagnoseRange({start: 40, end: 49});
  assert.equal(ui.range().start, 10);
  assert.equal(ui.range().end, 19);
  assert.equal(requests.filter(r => r.url === '/api/analysis/jobs').length, 0);
});

test('switching videos during model preparation cannot start a stale diagnosis or unlock a newer task', async () => {
  const {ui, app, identity, requests} = setup();
  let release;
  identity.prepare = () => new Promise(resolve => {release = resolve;});
  const pending = ui.diagnoseRange({start: 10, end: 19});
  while (!release) await Promise.resolve();
  app.state.videoPath = 'new.mp4';
  await ui.open(null, {start: 50, end: 59});
  ui.busy = true;
  release({});
  await pending;
  assert.equal(requests.filter(r => r.url === '/api/analysis/jobs').length, 0);
  assert.equal(ui.busy, true);
  assert.equal(ui.range().start, 50);
});

test('adjust returns to the timeline without submitting or repairing anything', async () => {
  const {ui, context, requests} = setup();
  let enabled = false;
  context.window.CutEditor.setEnabled = value => {enabled = value;};
  await ui.open(null, {start: 20, end: 29});
  await ui.action('adjust');
  assert.equal(enabled, true);
  assert.equal(ui.dialog.open, false);
  assert.equal(requests.filter(r => r.body).length, 0);
});
