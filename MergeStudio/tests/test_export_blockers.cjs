/* 导出设置页的阻塞清单：说清为什么不能开始，并给出能走到的入口。 */
const test = require('node:test'), assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');

class El {
  constructor(tag = 'div') { this.tagName = tag; this.children = []; this.hidden = false; this.className = ''; this.style = {}; this.textContent = ''; }
  append(...nodes) { this.children.push(...nodes); }
  appendChild(node) { this.children.push(node); }
  replaceChildren(...nodes) { this.children = nodes.slice(); }
  setAttribute() {}
}

function load(overrides) {
  const host = new El('div'), jumps = [];
  const context = {
    setTimeout, clearTimeout,
    document: { addEventListener() {}, createElement: tag => new El(tag), getElementById: id => id === 'export-blockers' ? host : null },
    CutEditor: {
      exportRanges: () => [{ mode: 'swap', start: 120 }],
      originalScanIncomplete: () => false,
      reviewPage: { gate: async () => ({ ok: true, blockers: [] }), undecided: () => [], open: async () => {} },
      ...overrides.CutEditor,
    },
    App: { state: { currentFrame: 0 }, setStatus() {} },
    WorkspaceProject: { hasUnconfirmedTrial: () => false, ...overrides.WorkspaceProject },
    API: {},
  };
  context.window = context;
  vm.runInContext(fs.readFileSync(require.resolve('../ui/js/export-flow.js'), 'utf8'), vm.createContext(context));
  const flow = context.ExportFlow;
  flow.state.currentStep = 2;
  flow._gotoPrimary = () => jumps.push('primary');
  flow._gotoReview = first => jumps.push(first ? 'review-first' : 'review');
  return { flow, host, jumps };
}

test('nothing blocks a healthy export', async () => {
  const { flow } = load({});
  assert.equal((await flow._collectBlockers()).length, 0);
});

test('an unconfirmed primary, a running scan and pending review each report once with an entry', async () => {
  const { flow, host, jumps } = load({
    WorkspaceProject: { hasUnconfirmedTrial: () => true },
    CutEditor: {
      originalScanIncomplete: () => { throw new Error('must use the current backend gate'); },
      reviewPage: { gate: async () => ({ ok: false, blockers: [
        { code: 'scan_running', message: '无脸扫描还没有完成' },
        { code: 'undecided', count: 1 }, { code: 'queued', count: 1 },
      ] }), open: async () => {} },
    },
  });
  const list = await flow._collectBlockers();
  assert.deepEqual([...list].map(row => row.key), ['target', 'scan', 'review']);
  assert.match(list[2].text, /2 项待处理/);
  await flow._renderBlockers();
  const rows = host.children;
  assert.equal(rows.length, 3);
  assert.equal(host.hidden, false);
  const buttons = rows.map(row => row.children[1]);
  assert.deepEqual(buttons.map(button => button.textContent), ['去预览确认', '去审阅页', '定位第一项']);
  for (const button of buttons) button.onclick();
  assert.deepEqual(jumps, ['primary', 'review', 'review-first'], '每一条都指向真正能处理它的地方');
});

test('a trial main character still needs confirmation even if its fallback is original', async () => {
  const { flow } = load({
    WorkspaceProject: { hasUnconfirmedTrial: () => true },
    CutEditor: { exportRanges: () => [{ mode: 'original' }] },
  });
  assert.deepEqual(Array.from(await flow._collectBlockers(), row => row.key), ['target']);
});

test('a missing scan gives one scan entry with no phantom review item', async () => {
  const { flow } = load({
    CutEditor: { reviewPage: { gate: async () => ({ ok: false, blockers: [
      { code: 'scan_absent', message: '还没有做无脸扫描' },
    ] }) } },
  });
  assert.deepEqual(Array.from(await flow._collectBlockers(), row => row.key), ['scan']);
});

test('an all-clear list says so instead of showing an empty box', async () => {
  const { flow, host } = load({});
  await flow._renderBlockers();
  assert.equal(host.children.length, 1);
  assert.match(host.children[0].className, /export-blocker--safe/);
  assert.match(host.children[0].children[0].textContent, /检查通过/);
});

test('a stale render cannot overwrite the newer one', async () => {
  let release;
  const gatePromise = new Promise(resolve => { release = resolve; });
  const { flow, host } = load({
    CutEditor: {
      exportRanges: () => [{ mode: 'swap' }],
      originalScanIncomplete: () => false,
      reviewPage: { gate: () => gatePromise, undecided: () => [], open: async () => {} },
    },
    WorkspaceProject: { hasUnconfirmedTrial: () => true },
  });
  const first = flow._renderBlockers();
  const second = flow._renderBlockers();
  release({ ok: true });
  await Promise.all([first, second]);
  assert.equal(host.children.length, 1, '只留最后一次渲染结果');
  assert.match(host.children[0].children[0].textContent, /还没确认替换主角/);
});
