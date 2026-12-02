const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../../tools/faceid_browser.py'), 'utf8');
const section = (from, to) => source.slice(source.indexOf(from), source.indexOf(to, source.indexOf(from)));
let requests = [], confirms = [], reloads = 0, confirmed = true, html;
const ctx = vm.createContext({
  window: {}, groupSel: new Set(['main', 'a', 'b']), groupCards: [],
  allGroups: [{name: 'main', count: 10}, {name: 'a', count: 2}, {name: 'b', count: 3}],
  mainClusterName: () => 'main', curatedFolders: () => [], escapeCtxText: String,
  updateGroupSelUI() {}, openCtxMenu(x, y, text) {html = text;},
  showConfirm: async message => {confirms.push(message); return confirmed;},
  api: async (url, opts) => {requests.push({url, ...JSON.parse(opts.body)}); return {moved: 5};},
  invalidateCaches() {}, loadGroups() {reloads++;}, flashStatus() {},
});
vm.runInContext(section('function contextGroupSources(target)', 'function openCtxMenu(')
  + section('async function mergeGroupTo(target)', 'let stTimer = null;'), ctx);
const event = {clientX: 0, clientY: 0, preventDefault() {}, stopPropagation() {}};
(async () => {
  ctx.showGroupCtx(event, 'main');
  assert.match(html, /data-act="merge-main"/, 'right-clicking selected target still offers merging the other groups');
  ctx.groupSel.clear(); // Menu operations use the captured selection, even if live selection changes.
  await ctx.mergeGroupTo('main');
  assert.deepEqual(requests[0], {url: '/api/merge', groups: ['a', 'b'], target: 'main'});
  assert.match(confirms[0], /2 个组.*共 5 张/);
  assert.equal(reloads, 1);

  ctx.groupSel.add('a'); ctx.groupSel.add('b');
  ctx.showGroupCtx(event, 'c');
  assert.deepEqual([...ctx.groupSel], ['c'], 'right-clicking outside the selection targets that group only');
  confirmed = false;
  await ctx.mergeGroupTo('main');
  assert.equal(requests.length, 1, 'cancelling does not move files');
  console.log('Gallery group merge: multi-selection, selected target, outside click and cancellation passed');
})().catch(error => {console.error(error); process.exitCode = 1;});
