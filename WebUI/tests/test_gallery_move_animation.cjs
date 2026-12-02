const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../../tools/faceid_browser.py'), 'utf8');
const start = source.indexOf('async function doMoveFaces(target) {');
const end = source.indexOf('async function deleteGroupAction() {', start);
assert(start >= 0 && end > start, 'right-click move and shared completion handler exist');
const code = source.slice(start, end);

async function check(moved, expected) {
  const calls = [];
  const selected = new Set([1, 2]);
  let scrollTop = 540;
  const context = vm.createContext({
    window: {_ctx: {group: 'src', face: 'a.jpg'}},
    currentGroup: 'src',
    allFaces: ['a.jpg', 'b.jpg', 'c.jpg', 'd.jpg'],
    selected,
    api: async (url, request) => {
      assert.equal(url, '/api/move-faces');
      assert.deepEqual(JSON.parse(request.body), {group: 'src', faces: ['b.jpg', 'c.jpg'], target: 'dst'});
      return {moved};
    },
    animateDeleteGap: names => {calls.push(['animate', ...names]); assert.equal(scrollTop, 540); return true;},
    invalidateCaches: names => calls.push(['invalidate', ...names]),
    refreshGroupsSilently: () => calls.push(['refresh-groups']),
    openGroup: name => {calls.push(['reload', name]); scrollTop = 0;},
    flashStatus: message => calls.push(['status', message]),
  });
  vm.runInContext(code, context);
  await context.doMoveFaces('dst');
  assert.deepEqual(calls, expected);
  if (moved === 2) assert.equal(scrollTop, 540, 'full move keeps the scroll position through the gap animation');
  if (moved === 0) assert.equal(selected.size, 2, 'failed move preserves selection');
}

(async () => {
  await check(2, [['invalidate', 'src', 'dst'], ['refresh-groups'], ['animate', 'b.jpg', 'c.jpg']]);
  await check(1, [['invalidate', 'src', 'dst'], ['refresh-groups'], ['reload', 'src']]);
  await check(0, [['status', '移动失败: 没有图片被移动']]);
  assert.match(source, /async function moveFacesToMain\(\)[\s\S]*?finishFaceMove\(c\.group, target, names, r\);/);
  console.log('Gallery move: right-click destination/main paths reuse gap animation and preserve scroll');
})().catch(error => {console.error(error); process.exitCode = 1;});
