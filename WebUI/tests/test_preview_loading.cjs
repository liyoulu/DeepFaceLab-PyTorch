/* Exercise the actual page lifecycle with a deterministic clock, without a trainer. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const html = fs.readFileSync(path.join(__dirname, '../trainer.html'), 'utf8');
function section(start, end) {
  const begin = html.indexOf(start), finish = html.indexOf(end, begin);
  assert(begin >= 0 && finish > begin, 'page lifecycle markers must exist');
  return html.slice(begin, finish);
}
const lifecycle = section('var _bootPreviewDone =', 'function handleData(')
  + section('function requestPreview()', '// 密码保护已关闭')
  + section('function connect()', 'initMonitorRuntime().finally');
function fixture(mode = 'proxy', fetchImpl) {
  const timers = new Map(), requests = [], phases = [], streams = [];
  let nextId = 0;
  const button = { busy: false, classList: { add() {}, remove() {} } };
  const context = vm.createContext({
    monitorRuntime: { mode, capabilities: { preview: mode !== 'offline' } },
    trainingState: 'running', trainingEvents: null, trainingRetryTimer:null, trainingStreamConnected:false, refreshTrainingStatus: async()=>{},
    _batchGroups: [], _previewPending: false, _previewLabels: null,
    PREVIEW_BATCHES: 4, MAX_BATCHES: 4,
    document: { getElementById: () => button },
    setBusy: (target, busy) => { target.busy = busy; },
    setPreviewLoading: (loading, message) => phases.push({ loading, message }),
    _renderPreviewTabs() {}, switchView() {}, addLog() {}, setConnectionStatus() {},
    previewImageReady: () => false,
    EventSource: class {
      constructor() { streams.push(this); }
      close() { this.closed = true; }
    },
    fetch: (...args) => { requests.push(args); return fetchImpl ? fetchImpl(...args) : Promise.resolve({ ok: true }); },
    setTimeout: (callback, delay) => { const id = ++nextId; timers.set(id, { callback, delay }); return id; },
    clearTimeout: id => timers.delete(id),
  });
  vm.runInContext(lifecycle, context);
  return { context, requests, phases, button, timers, streams,
    run(delay) {
      for (const [id, timer] of [...timers]) if (timer.delay === delay) {
        timers.delete(id); timer.callback();
      }
    },
  };
}
const preview = { type: 'preview', previews: [{ name: 'test', data: 'fixture' }] };
async function flush() { for (let i = 0; i < 8; i++) await Promise.resolve(); }
async function main() {
  const opened = fixture();
  opened.context.connect(); opened.streams[0].onopen(); opened.streams[0].onopen();
  assert.equal(opened.timers.size, 1);
  opened.run(600); opened.context.queueInitialPreview(); opened.context.requestPreview();
  await flush();
  assert.equal(opened.requests.length, 1, 'opening, data, and reconnect must not duplicate requests');
  assert.equal(opened.context._previewPending, true);
  assert.equal(opened.phases[0].loading, true);
  opened.streams[0].onerror(); opened.run(3000); await flush(); opened.streams[1].onopen(); opened.run(600);
  assert.equal(opened.requests.length, 1, 'actual SSE reconnect must not generate another preview');

  const cached = fixture();
  cached.context.connect(); cached.streams[0].onopen();
  cached.streams[0].onmessage({ data: JSON.stringify(preview) }); cached.run(600);
  assert.equal(cached.requests.length, 0, 'SSE preview received before startup timer needs no regeneration');

  const manual = fixture();
  manual.context.queueInitialPreview(); manual.context.requestPreview(); manual.run(600);
  assert.equal(manual.requests.length, 1, 'manual refresh must cancel queued startup refresh');

  const offline = fixture('offline');
  offline.context.queueInitialPreview(); offline.run(600);
  assert.equal(offline.requests.length, 0);

  const failed = fixture('proxy', () => Promise.reject(new Error('unavailable')));
  failed.context.requestPreview(); await flush();
  assert.equal(failed.context._previewPending, false);
  assert.equal(failed.button.busy, false);
  assert.equal(failed.phases.at(-1).loading, false);
  assert.equal(failed.timers.size, 0);

  const stalled = fixture('proxy', () => new Promise(() => {}));
  stalled.context.requestPreview(); stalled.run(90000);
  assert.equal(stalled.context._previewPending, false, 'HTTP stall must also end loading');
  assert.equal(stalled.phases.at(-1).loading, false);
  stalled.context.requestPreview();
  assert.equal(stalled.requests.length, 2, 'timeout allows explicit retry');

  const demo = fixture('demo', () => Promise.resolve({ ok: true, json: async () => preview }));
  demo.context.queueInitialPreview(); demo.run(600); await flush();
  assert.equal(demo.context._previewPending, false);
  assert.equal(demo.context._batchGroups.length, 1);
  assert.equal(demo.timers.size, 0);
  const batches=fixture();
  batches.context._batchGroups=[Object.assign([{name:'old',data:'old'}],{batchId:'old'})];
  batches.context.requestPreview();
  assert.equal(batches.context._batchGroups.length,1,'refresh must retain the previous cache while waiting');
  const id=batches.context._activePreviewRequest;
  const makeBatch=index=>({...preview,request_id:id,batch_id:id+':'+index,labels:{src_fnames:['src'+index],dst_fnames:['dst'+index]}});
  batches.context.onPreviewEvent(makeBatch(0));
  batches.context.onPreviewEvent(makeBatch(0));
  batches.context.onPreviewEvent({...makeBatch(1),request_id:'stale'});
  for(let i=1;i<4;i++)batches.context.onPreviewEvent(makeBatch(i));
  assert.equal(batches.context._batchGroups.length,4);
  assert.equal(batches.context._batchGroups[0].labels.src_fnames[0],'src0');
  assert.equal(batches.context._batchGroups[3].labels.dst_fnames[0],'dst3');
  assert.equal(batches.context._previewBatchGot,4,'duplicates and stale events must not count');
  assert.equal(batches.context._previewPending,false);
  console.log('Preview loading: 8 lifecycle and batch isolation scenarios passed');
}
main().catch(error => { console.error(error); process.exitCode = 1; });
