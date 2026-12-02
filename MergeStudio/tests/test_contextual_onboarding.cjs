const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const source=fs.readFileSync('MergeStudio/ui/js/onboarding.js','utf8');
function fixture(reduced=false){
  const nodes=new Map(),store=new Map(),events={},metrics={cleanups:0,animations:0,uploads:0,exports:0};let people=[];
  class Element{
    constructor(id=''){this.id=id;this.isConnected=true;this.hidden=false;this.style={};this.dataset={};this.attributes={};this.classList={add(){},contains:()=>false};}
    set innerHTML(html){for(const [,id] of html.matchAll(/id="([^"]+)"/g))nodes.set(id,new Element(id));}
    setAttribute(k,v){this.attributes[k]=v;}getAttribute(k){return this.attributes[k]||null;}removeAttribute(k){delete this.attributes[k];}
    getBoundingClientRect(){return {x:200,y:100,left:200,top:100,right:240,bottom:140,width:40,height:40};}
    closest(s){if(s.includes('[hidden]'))return this.hidden?this:null;return null;}
    matches(s){return s===':popover-open'?!!this.open:s==='[data-pane]'?this.id==='people-tab':false;}
    showPopover(){this.open=true;}hidePopover(){this.open=false;}click(){this.onclick?.();}focus(){}close(){this.open=false;}
    contains(node){return node===this;}addEventListener(){}
  }
  const node=id=>{if(!nodes.has(id))nodes.set(id,new Element(id));return nodes.get(id);};
  for(const id of ['reference-manage','auto-chip','empty-import-more','empty-import-video','detect-current-frame','person-box','btn-export','btn-start-export','guide-restart','global-settings-dialog','app-shell','app-shell-btn','app'])node(id);
  for(const id of ['auto-chip','detect-current-frame','person-box','reference-manage'])node(id).hidden=true;
  node('empty-import-video').onclick=()=>metrics.uploads++;
  node('empty-import-more').onclick=()=>{context.Timeline._ctxMenu=node('import-menu');node('import-menu').dataset.guide='video-import';};
  node('btn-export').onclick=()=>metrics.exports++;
  const selectors={'.person-card__refs':'reference-manage','#preview-person-boxes .preview-person-box':'person-box'};
  const context={console,App:{state:{videoPath:null,config:{}},setStatus(){},showInspector(){node('insp-face').hidden=false;},stopPlayback(){},setPlaybackMode(){},async loadFrame(){context.App.guide.previewCommitted();}},MergeIdentity:{people:()=>people},Timeline:{},AutoIdentity:{busy:false,blocking:()=>false},ExportFlow:{state:{currentStep:0}},
    document:{getElementById:id=>nodes.get(id)||null,createElement:()=>new Element(),querySelectorAll:()=>[],querySelector:s=>s==='dialog[open]'?null:s.includes('__binding_needed__')?null:selectors[s]?node(selectors[s]):null,body:{appendChild:e=>nodes.set(e.id,e)},addEventListener:(k,f)=>events[k]=f},
    localStorage:{getItem:k=>store.get(k)||null,setItem:(k,v)=>store.set(k,v)},getComputedStyle:()=>({visibility:'visible'}),matchMedia:()=>({matches:reduced}),requestAnimationFrame:f=>{queueMicrotask(f);return 1;},Set};
  context.window=context;vm.createContext(context);vm.runInContext(source,context);
  const runtime={offset:()=>{},flip:()=>{},shift:()=>{},arrow:()=>{},hide:()=>{},spring(){},animate:()=>{metrics.animations++;return {stop(){}};},
    computePosition:async()=>({x:100,y:100,placement:'right',middlewareData:{arrow:{x:0,y:8},hide:{referenceHidden:false}}}),autoUpdate:(target,host,update)=>{update();return ()=>metrics.cleanups++;}};
  return {context,node,metrics,store,guide:context.App.guide,runtime,setPeople:value=>people=value,async init(){await context.App.guide.init(runtime);await Promise.resolve();}};
}
test('one opening-method tip acknowledges learning without initiating any operation',async()=>{
  const f=fixture();await f.init();assert.equal(f.guide._target,f.node('empty-import-more'));
  assert.match(f.node('guide-detail').textContent,/单击按钮导入/);assert.match(f.node('guide-detail').textContent,/上传/);
  assert.deepEqual(['guide-skip','guide-next','guide-stop'].filter(id=>f.context.document.getElementById(id)),['guide-skip']);
  f.node('guide-skip').click();assert.equal(f.guide.seen.import,true);assert.equal(f.guide._target,null);assert.equal(f.guide.active,true);
  assert.equal(f.metrics.uploads,0);assert.equal(f.metrics.exports,0);
  f.guide.refresh();assert.equal(f.guide.current,null,'the same lesson must not reappear');
});
test('missing people module cannot produce an empty initial tip',async()=>{
  const f=fixture();delete f.context.MergeIdentity;await f.init();
  assert.equal(f.guide.current,'import');assert.equal(f.node('guide-title').textContent,'从剪切板导入视频');
  assert.equal(f.node('new-user-guide').hidden,false);
});
test('the next tip after import appears when a person can be assigned',async()=>{
  const f=fixture();await f.init();Object.assign(f.context.App.state,{videoPath:'synthetic.mp4',totalFrames:300});f.guide.refresh();
  assert.equal(f.guide.current,null);assert.equal(f.guide.seen.import,true);
  f.context.WorkspaceProject={active:()=>true};f.context.CutEditor={document:()=>({candidateModelIds:['M']})};
  f.guide.refresh();assert.equal(f.guide.current,null);
  f.node('person-box').hidden=false;f.guide.refresh();assert.equal(f.guide._target,f.node('person-box'));
  f.context.App._playInterval=true;f.guide.refresh();assert.equal(f.guide.current,null);
  f.context.App._playInterval=null;
  f.setPeople([{id:'A',model:'M'}]);f.node('reference-manage').hidden=false;f.guide.refresh();
  assert.equal(f.guide.seen.person,true);assert.equal(f.guide._target,f.node('reference-manage'));
  await f.guide.act();assert.equal(f.guide.current,null);
  f.node('auto-chip').hidden=false;f.guide.refresh();assert.equal(f.guide.current,'analysis');assert.equal(f.guide._target,f.node('auto-chip'));
  await f.guide.act();assert.equal(f.guide.current,null);
  f.context.IdentityReview={opened:true,frameReady:true};f.guide.refresh();assert.equal(f.guide.current,null);assert.equal(f.guide._target,null);
  await f.guide.act();assert.equal(f.guide.current,null);assert.equal(f.metrics.exports,0);assert.equal(f.metrics.uploads,0);
});
test('tip cleanup removes its target association and reduced-motion suppresses spring',async()=>{
  const f=fixture(true);await f.init();assert.equal(f.metrics.animations,0);assert.equal(f.node('empty-import-more').getAttribute('data-guide-target'),'true');
  f.guide.stop();assert.equal(f.node('empty-import-more').getAttribute('data-guide-target'),null);assert.equal(f.node('empty-import-more').getAttribute('aria-describedby'),null);
  assert.equal(f.node('new-user-guide').hidden,true);assert.ok(f.metrics.cleanups>0);assert.equal([...f.store.values()][0],'dismissed');
});
test('export settings get their own tip and it closes when export starts',async()=>{
  const f=fixture();await f.init();f.context.App.state.videoPath='synthetic.mp4';
  f.context.ExportFlow.state.currentStep=2;f.guide.refresh();assert.equal(f.guide._target,f.node('btn-start-export'));
  f.context.ExportFlow.state.currentStep=3;f.guide.refresh();assert.equal(f.node('new-user-guide').hidden,true);assert.equal(f.guide.seen.export,true);assert.equal(f.metrics.exports,0);
  f.context.ExportFlow.state.currentStep=2;f.guide.refresh();assert.equal(f.node('new-user-guide').hidden,true);
});
test('import dropdown offers upload and browsing without duplicating the primary clipboard action',()=>{
  const events={},items=[],button={getBoundingClientRect:()=>({left:0,bottom:20}),addEventListener:(k,f)=>events[k]=f};
  const context={document:{getElementById:id=>id==='empty-import-more'?button:null},Timeline:{_showContextMenu:(x,y,choices)=>items.push(...choices)},App:{guide:{schedule(){}}}};context.window=context;
  vm.runInNewContext(fs.readFileSync('MergeStudio/ui/js/toolbar.js','utf8'),context);events.click({stopPropagation(){}});
  assert.deepEqual(items.map(i=>i.label),['上传视频','浏览目录']);
});
