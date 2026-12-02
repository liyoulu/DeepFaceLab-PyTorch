/* 大群组窗口化渲染的几何：padTop + 已渲染行 + padBottom 必须恒等于 totalH，
   否则滚动条会随渲染变化而跳动（这正是「滚到底部加载新图就瞬移」的成因）。 */
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'../../tools/faceid_browser.py'),'utf8');
const start=source.indexOf('/*__FACE_WINDOW__*/'),end=source.indexOf('/*__FACE_WINDOW_END__*/');
assert(start>=0&&end>start,'faceWindow fences missing');
const context=vm.createContext({});
vm.runInContext(source.slice(start,end),context);
const win=context.faceWindow;

// 0 张：不炸，全零（对象来自 vm，先过一遍 JSON 再比）
assert.deepEqual(JSON.parse(JSON.stringify(win({scrollTop:0,clientH:800,cols:8,rowH:124,total:0,bufferRows:6}))),
  {rows:0,totalH:0,firstRow:0,lastRow:0,firstIndex:0,lastIndex:0,padTop:0,padBottom:0,topIndex:0});

// 4.8 万张、8 列、行高 124：首屏 / 中段 / 末屏
const o={cols:8,rowH:124,total:48660,bufferRows:6,clientH:800};
const top=win(Object.assign({scrollTop:0},o));
assert.equal(top.rows,6083);
assert.equal(top.totalH,6083*124);
assert.equal(top.firstRow,0);
assert.equal(top.lastRow,13,'首屏 = 可见 7 行 + 上下 6 行缓冲');
assert.equal(top.padBottom,(6083-13)*124);

const mid=win(Object.assign({scrollTop:100000},o));
assert.equal(mid.firstRow,800,'第 806 行可见，往前带 6 行缓冲');

const bottom=win(Object.assign({scrollTop:top.totalH-800},o));
assert.equal(bottom.lastRow,6083);
assert.equal(bottom.lastIndex,48660,'末屏不能越界到 48664');
assert.equal(bottom.padBottom,0);

// 不变式：任意滚动位置都撑满同一个总高，且索引区间合法
for(const scrollTop of [0,1,123,124,125,99999,500000,top.totalH-801,top.totalH-1,top.totalH,top.totalH+5000]){
  const box=win(Object.assign({scrollTop},o));
  assert.equal(box.padTop+box.padBottom+(box.lastRow-box.firstRow)*o.rowH,box.totalH,
    `totalH must not depend on scrollTop (${scrollTop})`);
  assert(box.firstIndex>=0&&box.firstIndex<=box.lastIndex&&box.lastIndex<=48660,'index range');
  assert(box.lastRow>box.firstRow,'window must contain at least one row');
  assert.equal(box.topIndex%8,0,'topIndex aligns to the first column');
}

// 单列（窗口很窄）、不足一屏、只有一张
const one=win({scrollTop:0,clientH:800,cols:1,rowH:100,total:5,bufferRows:6});
assert.equal(one.rows,5);
assert.equal(one.lastIndex,5);
assert.equal(one.padBottom,0);

const fits=win({scrollTop:0,clientH:800,cols:4,rowH:200,total:5,bufferRows:6});
assert.equal(fits.lastRow,2,'一张不满两行也按两行算');
assert.equal(fits.lastIndex,5);

assert.equal(win({scrollTop:0,clientH:0,cols:4,rowH:100,total:40,bufferRows:0}).lastRow,1,
  'clientH 为 0 时至少渲染一行');

// 滚过头：topRow 夹到末行，不出现负 padBottom
const over=win({scrollTop:1e9,clientH:800,cols:8,rowH:124,total:48660,bufferRows:6});
assert(over.padBottom>=0&&over.padTop<=over.totalH);

// 删除后复位：按「第一张可见的图 + 行内偏移」算 scrollTop，而不是沿用旧像素。
// 不变式：复位后这张图在屏幕上的位置必须还是原来的偏移（-offset，即顶边比视口顶高 offset）。
const rowTop = (index, cols, rowH) => Math.floor(index / cols) * rowH;
const screenOffset = (index, scrollTop, cols, rowH) => rowTop(index, cols, rowH) - scrollTop;

const t0 = context.anchorScrollTop(6448, 8, 124, 40);
assert.equal(t0, 806 * 124 + 40, '行首 + 行内偏移');
assert.equal(screenOffset(6448, t0, 8, 124), -40, '锚点图的屏幕位置不变');
// 删掉它前面的 3 张 → 新下标 6445（同一张图），重新锚定后屏幕位置仍然不变
const t1 = context.anchorScrollTop(6445, 8, 124, 40);
assert.equal(screenOffset(6445, t1, 8, 124), -40, '前面删了几张都不许动');
assert.equal(context.anchorScrollTop(6448, 8, 124, 0), 806 * 124, '偏移为 0 就是行首');
assert.equal(context.anchorScrollTop(0, 8, 124, 0), 0, '顶部');
assert.equal(context.anchorScrollTop(-5, 8, 124, -9), 0, '负下标/负偏移夹到 0');
assert.equal(context.anchorScrollTop(10, 0, 0, 0), 10, 'cols/rowH 退化成 1 也不炸');

console.log('Face window: constant total height, bounded rows, index range and edge cases passed');
console.log('Anchor after delete: row-aligned, offset preserved, degenerate inputs clamped');
