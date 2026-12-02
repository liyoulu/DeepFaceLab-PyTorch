const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync('MergeStudio/ui/js/media-controls.js','utf8');
function fixture(){
  const pending=[],statuses=[],host={children:[],setAttribute(name,value){this[name]=value;},replaceChildren(){this.children=[];},appendChild(node){this.children.push(node);}};
  const app={state:{models:[],loadedModel:'',modelKey:''},renderFaceSection(){},setStatus:(...args)=>statuses.push(args)};
  const context=vm.createContext({App:app,window:{addEventListener(){}},setInterval(){},document:{addEventListener(){},getElementById:id=>id==='model-list'?host:null,createElement:tag=>({tag,options:[],setAttribute(){},appendChild(node){this.options.push(node);}})},SelectMenu:{enhance(){}},fetch:()=>new Promise((resolve,reject)=>pending.push({resolve,reject}))});
  vm.runInContext(source,context);
  return {app,host,pending,statuses,select:()=>host.children[0],labels:()=>host.children[0].options.map(n=>n.textContent)};
}
const models=[{id:'a',name:'A',format:'dfm'},{id:'b',name:'B',format:'dfm'}];
test('pending catalogue is loading, never a confirmed empty DFM library',async()=>{
  const f=fixture();f.app.renderModelList([]);assert.equal(f.labels()[0],'正在读取 DFM…');
  const request=f.app.refreshModelLibrary();assert.equal(f.host['aria-busy'],'true');assert.equal(f.app.refreshModelLibrary(),request);assert.equal(f.pending.length,1);
  f.app.renderModelList([]);assert.equal(f.labels()[0],'正在读取 DFM…');f.pending.shift().resolve({ok:true,json:async()=>({models})});await request;
  assert.equal(f.host['aria-busy'],'false');assert.deepEqual(f.labels(),['选择模型','A','B','重新扫描模型…']);
  f.app.renderModelList([]);assert.ok(f.labels().includes('B'),'later project-status rendering must retain the catalogue');
});
test('failed requests expose retry and retry recovers without a page reload',async()=>{
  const f=fixture(),first=f.app.refreshModelLibrary();f.pending.shift().reject(Error('connection lost'));await first;
  assert.equal(f.labels()[0],'DFM 列表读取失败');assert.ok(!f.labels().includes('未找到 DFM'));
  f.select().value='__refresh_models__';f.select().onchange();const retry=f.app.refreshModelLibrary();
  assert.equal(f.labels()[0],'正在读取 DFM…');f.pending.shift().resolve({ok:true,json:async()=>({models})});await retry;
  assert.ok(f.labels().includes('A'));
});
test('only a successful empty catalogue reports no DFM; malformed responses report failure',async()=>{
  const f=fixture(),request=f.app.refreshModelLibrary();f.pending.shift().resolve({ok:true,json:async()=>({models:[]})});await request;assert.equal(f.labels()[0],'未找到 DFM');
  const second=f.app.refreshModelLibrary();f.pending.shift().resolve({ok:true,json:async()=>({detail:'not a catalogue'})});await second;assert.equal(f.labels()[0],'DFM 列表读取失败');
});
test('refresh failure retains existing choices and resolves an obsolete saved id by the loaded model name',async()=>{
  const f=fixture();f.app.state.modelKey='obsolete-id';f.app.state.loadedModel='B.dfm';
  const first=f.app.refreshModelLibrary();f.pending.shift().resolve({ok:true,json:async()=>({models})});await first;assert.equal(f.select().value,'b');
  const second=f.app.refreshModelLibrary();f.pending.shift().resolve({ok:false,status:503});await second;assert.equal(f.select().value,'b');assert.ok(f.labels().includes('B'));assert.ok(f.labels().includes('重新读取模型列表…'));
});
