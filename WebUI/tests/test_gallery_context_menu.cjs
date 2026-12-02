const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../../tools/faceid_browser.py'), 'utf8');
const start = source.indexOf('function escapeCtxText(value) {');
const end = source.indexOf('function invalidateCaches(groups) {', start);
assert(start >= 0 && end > start, 'context menu code exists');

const menu = {innerHTML: '', offsetWidth: 280, offsetHeight: 550, style: {display: 'none'}};
const ctx = vm.createContext({
  window: {},
  groupSel: new Set(), groupCards: [], updateGroupSelUI() {},
  document: {getElementById: () => menu},
  innerWidth: 800, innerHeight: 600,
  curatedFolders: () => [{name: 'A&B'}, {name: '目标<二>'}],
  mainClusterName: () => 'main',
});
vm.runInContext(source.slice(start, end), ctx);
const event = {clientX: 790, clientY: 580, preventDefault() {}, stopPropagation() {}};

ctx.showCtxMenu(event, 'source', 'one.jpg');
assert.match(menu.innerHTML, /ctx-section-title[^>]*>.*移动到文件夹/s);
assert.match(menu.innerHTML, /class="ctx-item ctx-child" data-target="A&amp;B"/);
assert.match(menu.innerHTML, /data-target="目标&lt;二&gt;"/);
assert.doesNotMatch(menu.innerHTML, /ctx-has-sub|ctx-sub|chev/);
assert.equal(menu.style.left, '514px');
assert.equal(menu.style.top, '44px');

ctx.showGroupCtx(event, 'A&B');
assert.match(menu.innerHTML, /ctx-section-title[^>]*>.*合并到文件夹/s);
assert.match(menu.innerHTML, /class="ctx-item ctx-child" data-gtarget="目标&lt;二&gt;"/);
assert.doesNotMatch(menu.innerHTML, /data-gtarget="A&amp;B"/);
assert.match(source, /#ctxmenu\s*\{[^}]*max-height:calc\(100vh - 12px\);[^}]*overflow-y:auto/s);
assert.match(source, /\.ctx-child\s*\{[^}]*font-size:var\(--fs-dense\)/s);
console.log('Gallery context menu renders inline folder choices and stays in the viewport');
