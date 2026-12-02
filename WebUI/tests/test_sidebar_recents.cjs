/* 侧边栏「最近用过的目录」：把 recents 渲染成相册的子项。

   校验点：
   - 有 href 直接用；没有就用 galleryBase + ?root=<urlencoded path>；
   - 标题用 label（src/dst 三元组时是「模型名 · dst」），title 挂完整路径；
   - 空列表不产出任何节点（不占位、不出现空的「最近」小标题）。 */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../../assets/app-shell.js'), 'utf8');
function slice(startMarker, endMarker) {
  const start = source.indexOf(startMarker);
  const end = source.indexOf(endMarker, start);
  assert(start >= 0 && end > start, `fences missing: ${startMarker}`);
  return source.slice(start, end);
}

const context = { encodeURIComponent: encodeURIComponent, ICON: { faceset: '<g/>' }, svg: (inner) => inner };
vm.createContext(context);
vm.runInContext(slice('  function recentsHtml(', '  var serviceNames'), context);
// 源码里那段自带缩进，取到函数体即可
const recentsHtml = vm.runInContext('recentsHtml', context);

// 1) 空列表 → 空串
assert.equal(recentsHtml([], 'http://127.0.0.1:8104'), '');
assert.equal(recentsHtml(null, 'http://127.0.0.1:8104'), '');

// 2) 给 href 的照用；label 当标题、path 进 title
const html = recentsHtml([
  { label: '身份B_SAEHD · dst', path: '<素材模型库>\\模型\\工作区\\Shenbian\\data_dst\\aligned',
    href: 'http://127.0.0.1:8104/?root=D%3A%5Cx' },
  { label: '身份C_video · 分组', path: 'C:\\SRC\\身份C_video' },
], 'http://127.0.0.1:8104');
assert(html.startsWith('<div class="as-caption" data-key="recent-head">最近</div>'), '要有「最近」小标题');
assert(html.includes('>身份B_SAEHD · dst<'), '模型名要显示出来');
assert(html.includes('href="http://127.0.0.1:8104/?root=D%3A%5Cx"'), '显式 href 直接用');
assert(html.includes('title="C:\\SRC\\身份C_video"'.replace(/\\\\/g, '\\\\')), 'title 挂完整路径');
assert(html.includes('href="http://127.0.0.1:8104/?root=C%3A%5CSRC%5C身份C_video"'), '没 href 时按 path 拼 ?root=');

// 3) 末尾斜杠的 galleryBase 不要拼出 //
assert(recentsHtml([{ label: 'a', path: 'C:/x' }], 'http://127.0.0.1:8104/')
  .includes('href="http://127.0.0.1:8104/?root=C%3A%2Fx"'));

// 4) 每项都是 .as-child + data-service=gallery（点它就是切相册根目录）
assert.equal((html.match(/class="as-child"/g) || []).length, 2);
assert.equal((html.match(/data-service="gallery"/g) || []).length, 2);

// 5) 源码层面：AppShell 暴露 setRecents，并且和 setRoots 一样重绘子项
assert(source.includes('setRecents: function (list)'), 'AppShell 要暴露 setRecents');
assert(source.includes('data-key="recent"'), '子项要有 data-key="recent" 便于刷新时清理');

// 单行约束：子项标签必须能省略号截断，计数不许被压缩（否则长模型名会把 48482 挤出侧栏）
assert(source.includes(".as-label{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}"),
  '标签要单行 + 省略号');
assert(source.includes('.as-cnt{margin-left:auto;flex:0 0 auto;'), '计数不参与压缩');
assert(source.includes("r.caption && r.caption !== lastCaption"), '模型名做小标题，只在变化时插一条');

console.log('Sidebar recents: label/href/title, encoded ?root=, empty list is a no-op');
