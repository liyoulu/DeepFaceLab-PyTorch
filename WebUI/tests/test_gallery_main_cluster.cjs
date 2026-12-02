const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../../tools/faceid_browser.py'), 'utf8');
const code = source.slice(source.indexOf('const AUTO_DIR_NAMES ='), source.indexOf('async function mergeGroups()'));
const ctx = vm.createContext({allGroups: []});
vm.runInContext(code, ctx);
function expect(groups, target) {
  ctx.allGroups = groups.map(([name, count]) => ({name, count}));
  const order = ctx.allGroups.map(g => g.name);
  assert.equal(ctx.mainClusterName(), target);
  assert.deepEqual(ctx.allGroups.map(g => g.name), order, 'identification must not reorder the albums');
}
expect([['faceid_noise', 900], ['faceid_group_001', 300], ['faceid_group_000', 10]], 'faceid_group_000');
expect([['noise', 900], ['000', 10], ['another', 300]], '000');
expect([['group_000', 10], ['another', 300]], 'group_000');
expect([['faceid_group_004', 3], ['faceid_group_009', 30], ['faceid_group_006', 20],
  ['faceid_noise', 900], ['filtered_by_res', 800]], 'faceid_group_009');
expect([['.', 1000], ['trash:old', 900], ['merged', 800], ['custom', 40], ['small', 2]], 'custom');
expect([['noise', 9], ['faceid_noise', 8], ['filtered_by_res', 7]], null);
expect([], null);
console.log('Main cluster: explicit 000, largest eligible album, unsorted input and special-directory exclusions passed');
