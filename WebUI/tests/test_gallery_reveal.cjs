const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../../tools/faceid_browser.py'), 'utf8');
const start = source.indexOf('async function revealContextFace()');
const end = source.indexOf('// 把当前这张图丢给遮罩编辑器', start);
let result = {ok: true}, failure, calls = [], messages = [];
const ctx = vm.createContext({window: {_ctx: {group: 'album', face: '图片 01.jpg'}},
  api: async (url, options) => {
    calls.push({url, body: JSON.parse(options.body)});
    if (failure) throw Error(failure);
    return result;
  }, flashStatus: message => messages.push(message)});
vm.runInContext(source.slice(start, end), ctx);
(async () => {
  await ctx.revealContextFace();
  assert.deepEqual(calls[0], {url: '/api/reveal', body: {group: 'album', face: '图片 01.jpg'}});
  assert.equal(messages.length, 0);
  result = {ok: false, error: '文件不存在'};
  await ctx.revealContextFace();
  assert.match(messages.at(-1), /文件不存在/);
  failure = 'network error';
  await ctx.revealContextFace();
  assert.match(messages.at(-1), /network error/);
  console.log('Gallery reveal: clicked file identity and visible backend/network errors passed');
})().catch(error => {console.error(error); process.exitCode = 1;});
