const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../../tools/faceid_browser.py'), 'utf8');
const code = source.slice(source.indexOf('function faceClick('), source.indexOf('function updateSelUI()'));
let rows = [], updates = 0;
const state = {selected:new Set(),lastClickIdx:-1,selectMode:false,
  physKeys:{shift:false,ctrl:false,meta:false},
  document:{querySelectorAll:()=>rows},updateSelUI:()=>updates++};
vm.createContext(state);
vm.runInContext(code,state);
function windowAt(start) {
  rows = Array.from({length:8},(_,i)=>({dataset:{idx:String(start+i)},on:false,
    classList:{toggle(name,on){rows[i].on=on;}}}));
}
function click(i) {state.faceClick({stopPropagation(){},currentTarget:rows.find(r=>Number(r.dataset.idx)===i)},i);}
function expect(indices) {
  assert.deepEqual([...state.selected].sort((a,b)=>a-b),indices);
  for(const row of rows) assert.equal(row.on,state.selected.has(Number(row.dataset.idx)));
}
windowAt(48000);
click(48003);expect([48003]);
click(48003);expect([]);
state.physKeys.ctrl=true;click(48001);click(48005);expect([48001,48005]);
state.physKeys.ctrl=false;state.physKeys.shift=true;click(48007);expect([48001,48005,48006,48007]);
state.physKeys.shift=false;state.selectMode=true;click(48001);expect([48005,48006,48007]);
// A new rendered window must use global indices and clear the previous selection on single click.
windowAt(300);state.selectMode=false;click(302);expect([302]);
windowAt(0);click(2);expect([2]);
assert.equal(updates,8);

// 删除组、撤销或返回目录都会重新调用 loadGroups；选择模式应保持用户显式设置的状态。
const loadCode = source.slice(source.indexOf('async function loadGroups()'), source.indexOf('let hpHideTimer = null'));
const button = {classList:{contains(name){return name === 'active';}}};
const nodes = { 'btn-selectmode':button };
const modeState = {albumTransition:null,galleryNavigation:0,stopGridWindow(){},
  currentGroup:'faceid_group_000',selected:new Set([1]),groupSel:new Set(),
  lastGroup:null,lastGroupIdx:0,selectMode:true,allGroups:[],groupCards:[],
  document:{getElementById(id){return nodes[id] || (nodes[id] = {style:{},textContent:'',className:'',innerHTML:''});}},
  api:async()=>({groups:[]}),updateSelUI(){}};
vm.createContext(modeState);
vm.runInContext(loadCode,modeState);
(async()=>{
  await modeState.loadGroups();
  assert.equal(modeState.selectMode,true,'reloading the directory must keep Select mode');
  assert.equal(button.classList.contains('active'),true,'Select button must stay active');
  console.log('Gallery selection: indices, multi-select and mode persistence across directory reload passed');
})().catch(err=>{console.error(err);process.exitCode=1;});

// 在图片上按下也应能拖框；短距离移动仍保留原来的单击。
const marqueeCode = source.slice(source.indexOf('let marqueeState = null;'),
  source.indexOf('function faceClick('));
const handlers = {}, scrollHandlers = {}, boxes = [];
const items = Array.from({length:3}, (_,i) => {
  const item = {dataset:{idx:String(i)},on:false,
    getBoundingClientRect(){return {left:i*100,right:(i+1)*100,top:0,bottom:100};}};
  item.classList = {toggle(name,on){if(name === 'selected') item.on = on;}};
  return item;
});
const grid = {querySelectorAll(selector){return selector === '.face-item' ? items : [];}};
const scroll = {addEventListener(type,fn){scrollHandlers[type]=fn;}};
const marqueeDocument = {
  readyState:'complete',body:{appendChild(box){boxes.push(box);}},
  getElementById(id){return {grid,scrollarea:scroll,lightbox:{style:{display:'none'}}}[id];},
  querySelectorAll(selector){return selector === '.face-item' ? items : [];},
  createElement(){return {style:{},remove(){}};},
  addEventListener(type,fn){handlers[type]=fn;}
};
let marqueeUpdates = 0;
const marquee = {document:marqueeDocument,currentGroup:'faces',selected:new Set(),
  lastClickIdx:-1,updateSelUI(){marqueeUpdates++;},setTimeout(){}};
vm.createContext(marquee);
vm.runInContext(marqueeCode,marquee);
const target = {closest(selector){return selector === '.face-item' ? items[0] : null;}};
function down(x){scrollHandlers.pointerdown({button:0,pointerType:'mouse',pointerId:1,
  clientX:x,clientY:10,target});}
function move(x){handlers.pointermove({pointerId:1,clientX:x,clientY:10,preventDefault(){}});}
function up(){handlers.pointerup({pointerId:1});}
function marqueeClick(){let stopped=false;handlers.click({preventDefault(){},stopImmediatePropagation(){stopped=true;}});return stopped;}
down(10);move(13);up();
assert.equal(marqueeClick(),false,'小幅移动后单击不得被吞掉');
assert.deepEqual([...marquee.selected],[]);
down(10);move(150);
assert.deepEqual(items.map(x=>x.on),[true,true,false],'拖动时直接预览松手后的蓝色选中态');
up();
assert.equal(marqueeClick(),true,'拖框后的合成 click 必须被吞掉');
assert.deepEqual([...marquee.selected].sort(),[0,1]);
assert.deepEqual(items.map(x=>x.on),[true,true,false],'松手后保持同一蓝色选中态');
assert.equal(marqueeUpdates,1);
down(10);move(150);
assert.deepEqual(items.map(x=>x.on),[false,false,false],'拖动时已选图片应预览取消选中');
handlers.pointercancel({pointerId:1});
assert.deepEqual(items.map(x=>x.on),[true,true,false],'取消拖动应恢复原选中态');
down(10);move(150);up();marqueeClick();
assert.deepEqual([...marquee.selected],[],'再次框到已选图片应反选');
