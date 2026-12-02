/* Execute the real workspace controller with deterministic DOM/input and API boundaries. */
const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const S=require('../ui/js/sequence-model.js'),C=require('../ui/js/cut-sequence.js');
class Node{
  constructor(tag='div'){this.tagName=tag.toUpperCase();this.children=[];this.dataset={};this.style={setProperty(key,value){this[key]=value;}};this.attributes={};this.events={};this.hidden=false;this.scrollLeft=0;this.captures=new Set();this._classes=new Set();
    this.classList={contains:c=>this._classes.has(c),add:c=>this._classes.add(c),remove:c=>this._classes.delete(c),toggle:(c,on)=>{if(on===undefined)on=!this._classes.has(c);if(on)this._classes.add(c);else this._classes.delete(c);}};
  }
  set className(v){this._classes=new Set(v.split(/\s+/).filter(Boolean));}get className(){return [...this._classes].join(' ');}
  setAttribute(k,v){this.attributes[k]=v;}getAttribute(k){return this.attributes[k];}removeAttribute(k){delete this.attributes[k];}
  append(...nodes){for(const n of nodes){n.parent=this;n.parentElement=this;this.children.push(n);}}replaceChildren(...n){this.children=[];this.append(...n);}add(n){this.append(n);}
  remove(){if(this.parent)this.parent.children=this.parent.children.filter(n=>n!==this);}
  addEventListener(k,fn){(this.events[k]||=[]).push(fn);}removeEventListener(k,fn){this.events[k]=(this.events[k]||[]).filter(f=>f!==fn);}emit(k,event={}){for(const fn of [...(this.events[k]||[])])fn({type:k,currentTarget:this,...event});}
  setPointerCapture(id){this.captures.add(id);}hasPointerCapture(id){return this.captures.has(id);}releasePointerCapture(id){this.captures.delete(id);}
  focus(){}getBoundingClientRect(){return {left:0,right:1000,width:1000,top:0,bottom:80};}
  animate(frames,options){
    let resolve,reject;const animation={frames,options,cancelled:false,finished:new Promise((yes,no)=>{resolve=yes;reject=no;}),cancel(){this.cancelled=true;reject(Error('cancelled'));},finish(){resolve();}};
    (this.animations||=[]).push(animation);return animation;
  }
  querySelectorAll(selector){const all=this.children.flatMap(n=>[n,...n.querySelectorAll('*')]);if(selector==='*')return all;return all.filter(n=>selector.split(',').some(sel=>{const classes=[...sel.matchAll(/\.([\w-]+)/g)].map(m=>m[1]);if(classes.some(c=>!n.classList.contains(c)))return false;const attrs=[...sel.matchAll(/\[data-([\w-]+)="([^"]*)"\]/g)];return attrs.every(([,key,value])=>n.dataset[key.replace(/-([a-z])/g,(_,c)=>c.toUpperCase())]===value);}));}
  querySelector(s){return this.querySelectorAll(s)[0]||null;}
}
function setup(options={}){
  const nodes=new Map(),root=new Node(),store=new Map(options.storage||[]),timers=[],events={};
  const get=id=>{if(!nodes.has(id)){const n=new Node();n.id=id;nodes.set(id,n);root.append(n);}return nodes.get(id);};
  const addButton=get('cut-add');addButton.dataset.cutAction='add';
  const app={state:{fps:30,videoPath:'sample.mp4',currentFrame:0,totalFrames:300,zoom:1,cutSegments:[],config:{}},stopPlayback(){},updateTimecode(){},seekFrame(frame){this.state.currentFrame=frame;},loadFrame(){return Promise.resolve(true);},setStatus(text){this.message=text;}};
  const context={console,SequenceModel:S,CutSequence:C,CutSegments:require('../ui/js/cut-segments.js'),App:app,Timeline:{_pxPerFrame:2,_selectedAngleIdx:null,updateZoom(){},updatePlayhead(){}},Preview:{clearAll(){}},
    document:{getElementById:get,createElement:tag=>new Node(tag),querySelectorAll:s=>s==='[data-cut-action]'?[addButton]:root.querySelectorAll(s),querySelector(){return null;},addEventListener(k,fn){(events[k]||=[]).push(fn);},removeEventListener(k,fn){events[k]=(events[k]||[]).filter(f=>f!==fn);}},
    localStorage:{getItem:k=>store.get(k)||null,setItem:(k,v)=>store.set(k,v)},setTimeout:fn=>{timers.push(fn);return timers.length;},requestAnimationFrame:()=>1,cancelAnimationFrame(){},
    clearTimeout(){},matchMedia:()=>({matches:!!options.reducedMotion}),getComputedStyle:n=>({transform:'matrix(1,0,0,1,'+(n.returnOffset||0)+',0)'}),DOMMatrixReadOnly:class{constructor(value){this.m41=Number(value.slice(7,-1).split(',')[4]);}}};
  context.window=context;vm.createContext(context);
  if(options.identity){
    context.crypto=require('node:crypto');app.state.faceDatabase=options.legacy?.db||{};app.state.faceModelMap=options.legacy?.mapping||{};app.state.selectedModels=options.legacy?.models||{'model-A':true};app.state.modelKey='model-A';app.state.loadedModel='A';
    app.renderFaceSection=()=>{};app._saveState=()=>context.MergeIdentity.persist();app.remergeFrame=async()=>true;
    context.API={getExportFeatures:async()=>({people_policy:2,identity_plan:1}),computeEmbeddings:async({face_database})=>({embeddings:Object.fromEntries(Object.keys(face_database).map(k=>[k,k.endsWith('_0')?[1,0]:[0,1]]))}),loadModel:async()=>({status:'loaded',predictor_ready:true})};
    context.fetch=async()=>({ok:true,json:async()=>({asset:{totalFrames:300,fps:'30',width:96,height:64,fingerprint:'source'}})});
    vm.runInContext(fs.readFileSync('MergeStudio/ui/js/identity-ui.js','utf8'),context);context.MergeIdentity._models=[{id:'model-A',name:'A'}];context.MergeIdentity._modelsLoaded=true;
    if(options.automatic)vm.runInContext(fs.readFileSync('MergeStudio/ui/js/auto-identity.js','utf8'),context);
  }
  vm.runInContext(fs.readFileSync('MergeStudio/ui/js/cut-editor.js','utf8'),context);context.CutEditor.init();context.CutEditor.loadVideo('sample.mp4',300);
  return {context,app,get,store,timers,events,doc:()=>JSON.parse(store.get('ms-sequence-v3:sample.mp4')).document};
}
function press(f,key,extra={}){for(const fn of f.events.keydown||[])fn({key,target:{tagName:'DIV',closest(){return null;}},preventDefault(){},...extra});}

test('reference candidates use only the current original source frame',()=>{
  const source=fs.readFileSync('MergeStudio/ui/js/app.js','utf8').split("  document.addEventListener('DOMContentLoaded'")[0]+'})();';
  const context=vm.createContext({window:{},URLSearchParams});
  vm.runInContext(source,context);
  const app=context.window.App;
  const face={rect:[10,20,40,60],embedding:[1,0],thumb_url:'/composite-preview.jpg'};
  const row={referenceSource:'source.mp4',frameIdx:8,faceIdx:0,face};
  Object.assign(app.state,{videoPath:'source.mp4',currentFrame:8,faceDatabase:{saved:{}},currentFaces:[
    {...row,key:'source'},
    {...row,key:'composite',referenceSource:null},
    {...row,key:'previous',frameIdx:7},
    {...row,key:'other-video',referenceSource:'other.mp4'},
    {...row,key:'saved'},
  ]});
  app._currentFaceSource='source.mp4';
  const candidates=app._referenceCandidates();
  assert.deepEqual(Array.from(candidates,face=>face.key),['source']);
  const url=new URL(candidates[0].thumb_url,'http://localhost');
  assert.equal(url.pathname,'/api/sequence/face');
  assert.equal(url.searchParams.get('path'),'source.mp4');
  assert.equal(url.searchParams.get('frame'),'8');
  assert.equal(url.searchParams.get('rect'),'10,20,40,60');
});
test('candidate merge saves both references and can be undone',()=>{
  const f=setup({identity:true}), editor=f.context.CutEditor;
  const assetId=editor.currentAsset().id;
  const source={key:'candidate-a',frameIdx:10,faceIdx:0,rect:[1,1,10,10],embedding:[1,0]};
  const target={key:'candidate-b',frameIdx:20,faceIdx:0,rect:[1,1,10,10],embedding:[0,1]};
  assert.equal(editor.mergePersonCandidate(assetId,source,{id:'b',label:'B'},target),true);
  const person=editor.document().people[0];
  assert.equal(person.name,'B');
  assert.equal(person.model,'');
  assert.deepEqual(Array.from(person.references,r=>r.frame),[20,10]);
  press(f,'z',{ctrlKey:true});
  assert.equal(editor.document().people.length,0);
});
function pointer(node,x){node.onpointerdown({button:0,clientX:x,pointerId:1,currentTarget:node,preventDefault(){},stopPropagation(){}});}
function duplicateSelected(f){
  const timeline=f.context.Timeline;
  const selected=f.get('cut-overlay').querySelector('.cut-segment.is-selected');
  assert.ok(selected,'expected selected clip before opening its context menu');
  let actions;
  timeline._showContextMenu=(_x,_y,items)=>{actions=items;};
  selected.oncontextmenu({clientX:0,clientY:0,preventDefault(){},stopPropagation(){}});
  actions.find(item=>item.label==='重复片段').action();
}
function splitThree(f){f.app.state.currentFrame=100;press(f,'b');f.app.state.currentFrame=200;press(f,'b');}

test('thumbnail tiles grow with zoom and stay within the trimmed source',()=>{
  const f=setup(), editor=f.context.CutEditor, track=f.get('track-video');
  track.clientWidth=500;track.scrollLeft=0;
  const doc=f.doc();
  Object.assign(doc.clips[0],{sourceIn:30,sourceOut:230,durationFrames:200});
  editor.loadDocument(doc);
  const strip=()=>f.get('cut-overlay').querySelector('.cut-segment').dataset.strip;
  assert.match(strip(),/&start=30&end=230&samples=15&/);
  f.context.Timeline._pxPerFrame=12;
  editor.renderTrack();
  assert.match(strip(),/&samples=89&/);
  assert.match(strip(),/&offset=0&cells=8/);
  assert.doesNotMatch(strip(),/&offset=24&/);
  track.scrollLeft=650;
  editor.refreshStrips();
  assert.match(strip(),/&offset=24&cells=8/);
  assert.doesNotMatch(strip(),/&offset=0&/);
});

test('candidate models are saved and undoable without changing person bindings',()=>{
  const f=setup({identity:true}), editor=f.context.CutEditor;
  const doc=f.doc();
  doc.people=[{id:'A',name:'甲',model:'model-A',references:[{key:'0_0',embedding:[1,0]}]}];
  editor.loadDocument(doc);
  assert.equal(editor.addCandidateModels(['model-A','model-B','model-B']),true);
  assert.equal(editor.addCandidateModels(['model-B']),false);
  const saved=JSON.parse(f.store.get('ms-project-draft:'+doc.id)).document;
  assert.deepEqual(saved.candidateModelIds,['model-A','model-B']);
  assert.equal(saved.people[0].model,'model-A');
  press(f,'z',{ctrlKey:true});
  assert.equal(editor.document().candidateModelIds,undefined);
  assert.equal(editor.document().people[0].model,'model-A');
  editor.loadDocument(saved);
  assert.deepEqual(Array.from(editor.document().candidateModelIds),['model-A','model-B']);
});

test('model library filters saved assignments, sorts by use and edits the shortlist',()=>{
  const f=setup({identity:true}), editor=f.context.CutEditor;
  const doc=f.doc();
  doc.people=[{id:'A',name:'甲',model:'model-A',references:[{key:'0_0',embedding:[1,0]}]}];
  doc.candidateModelIds=['model-B'];
  editor.loadDocument(doc);
  Object.assign(f.app.state,{modelKey:'',loadedModel:null,selectedModels:{}});
  f.context.WorkspaceProject={active:()=>true};
  const models=['A','B','C'].map(name=>({id:'model-'+name,name,format:'dfm'}));
  f.get('model-list').contains=()=>false;
  f.get('model-query').value='';
  f.get('model-sort').value='recent';
  const scopes=['all','project','faces'].map(name=>{
    const button=f.get('scope-'+name);
    button.dataset.modelScope=name;
    return button;
  });
  const queryAll=f.context.document.querySelectorAll;
  f.context.document.querySelectorAll=selector=>selector==='[data-model-scope]'?scopes:queryAll(selector);
  f.app.recentModels=()=>['model-C'];
  const previewChanges=[];f.app.selectModel=id=>previewChanges.push(id);
  vm.runInContext(fs.readFileSync('MergeStudio/ui/js/candidate-models.js','utf8'),f.context);
  const rows=()=>f.get('model-list').children;
  const values=()=>rows().map(row=>row.dataset.modelId).filter(Boolean);
  scopes[1].onclick();
  f.context.CandidateModels.render([],'loading');
  assert.deepEqual(values(),['model-A','model-B']);
  f.context.CandidateModels.render(models,'ready');
  assert.deepEqual(values(),['model-A','model-B']);
  scopes[0].onclick();
  assert.deepEqual(values(),['model-C','model-A','model-B']);
  f.get('model-sort').value='name';
  f.get('model-sort').onchange();
  assert.deepEqual(values(),['model-A','model-B','model-C']);
  rows().find(row=>row.dataset.modelId==='model-C').onclick();
  f.get('model-shortlist').onclick();
  assert.deepEqual(Array.from(editor.document().candidateModelIds),['model-B','model-C']);
  scopes[1].onclick();
  rows().find(row=>row.dataset.modelId==='model-B').onclick();
  f.get('model-shortlist').onclick();
  assert.deepEqual(values(),['model-A','model-C']);
  assert.equal(editor.document().people[0].model,'model-A');
  assert.deepEqual(previewChanges,[]);
});

test('preview assignments preserve other people, undo, and reject a stale frame',()=>{
  const f=setup({identity:true}), editor=f.context.CutEditor;
  const location=editor.frameLocation(0);
  const face=(index,embedding)=>({key:'0_'+index,frameIdx:0,faceIdx:index,face:{rect:[index*20,0,index*20+16,16],embedding}});
  const a=face(0,[1,0]), b=face(1,[0,1]);
  assert.equal(editor.bindPreviewFace(location,a,'','model-A',''),true);
  assert.equal(editor.bindPreviewFace(location,b,'','model-B',''),true);
  const doc=()=>editor.identityDocument();
  const [first,second]=doc().people.map(p=>p.id);
  assert.notEqual(first,second);
  assert.equal(editor.bindPreviewFace(location,b,'','',second),true);
  assert.deepEqual(Array.from(doc().people,p=>p.model),['model-A','']);
  press(f,'z',{ctrlKey:true});
  assert.deepEqual(Array.from(doc().people,p=>p.model),['model-A','model-B']);
  f.app.state.currentFrame=1;
  assert.equal(editor.bindPreviewFace(location,a,'','model-B',first),false);
  assert.deepEqual(Array.from(doc().people,p=>p.model),['model-A','model-B']);
});

test('multiplayer visibility and aligned colour strips follow repeated clips',async()=>{
  const f=setup(), editor=f.context.CutEditor;
  const lane=f.get('track-faces').parentElement;
  const inner=new Node();inner.className='track-inner';f.get('track-faces').append(inner);
  editor.renderTrack();assert.equal(lane.hidden,true);
  const doc=f.doc();
  doc.people=[{id:'A',name:'甲',model:'model-A'},{id:'B',name:'乙',model:'model-B'}];
  doc.assets[0].identityPersonRanges={A:[{start:50,end:74}],B:[{start:60,end:79}]};
  doc.clips.push({...doc.clips[0],id:'repeat'});
  editor.loadDocument(doc);
  assert.equal(lane.hidden,false);
  assert.deepEqual(inner.children.map(n=>[n.title,n.style.left,n.style.width,n.style['--person-lane']]),[
    ['甲','100px','50px','0'],['甲','700px','50px','0'],
    ['乙','120px','40px','1'],['乙','720px','40px','1'],
  ]);
  assert.notEqual(inner.children[0].style['--person-hue'],inner.children[2].style['--person-hue']);
  editor.highlightPerson('A');
  assert.deepEqual(inner.children.map(n=>n.classList.contains('is-highlighted')),[true,true,false,false]);
  f.context.Timeline._pxPerFrame=1;editor.renderTrack();assert.equal(inner.children[1].style.left,'350px');
  assert.equal(inner.children[1].classList.contains('is-highlighted'),true);
  editor.highlightPerson();
  assert.equal(inner.querySelector('.is-highlighted'),null);
  const card=new Node();card.className='person-card';card.dataset.person='A';
  card.scrollIntoView=()=>{card.revealed=true;};f.get('insp-face').append(card);
  f.app.showInspector=pane=>{f.app.pane=pane;};
  await inner.children[1].onclick();
  assert.equal(f.app.state.currentFrame,350);
  assert.equal(f.app.pane,'insp-face');assert.equal(card.revealed,true);
  editor.updateDocument('保留乙的原画',d=>{d.people[1].model='';});
  assert.equal(lane.hidden,true);assert.equal(inner.children.length,0);
});

function issuePage(f, issues, open=()=>{}){
  const located=[];
  f.context.CutEditor.reviewPage={mode:'review',items:()=>issues,open,select:id=>located.push(id),activeId:null,verdict:()=>'漏换'};
  return located;
}
function issue(clip,id,start,end,state='pending'){
  return {id,kind:'identity',reason:'identity_unmatched',state,start,end,seconds:(end-start+1)/30,
          occurrences:[{clipId:clip.id,start,end}]};
}
test('待处理标记贴在主轨上沿，点一下只定位、不改剪辑',()=>{
  const f=setup(),clip=f.context.CutEditor.document().clips[0];
  const located=issuePage(f,[issue(clip,'issue',5,8)]);
  f.context.CutEditor.renderTrack();
  assert.equal(f.get('track-issues-row').hidden,true,'不再单独占一条问题轨');
  const ticks=f.get('issue-ticks'),tick=ticks.children[0];
  assert.equal(ticks.hidden,false);
  assert.equal(tick.className,'issue-tick');
  assert.equal(f.get('cut-overlay').querySelector('.issue-tick'),null,'标记不在剪辑层里，才不会跟着片段一起被拖');
  assert.match(tick.title,/成片 00:00:00\.16/);
  assert.match(tick.title,/漏换/);
  const before=JSON.stringify(f.doc().clips);
  tick.onclick();
  assert.deepEqual(located,['issue'],'点标记 = 选中那段 + 跳到问题帧（page.select 负责）');
  assert.equal(JSON.stringify(f.doc().clips),before);
});

test('分析还在跑的时候，已经出来的标记照样可点',()=>{
  const f=setup(),clip=f.context.CutEditor.document().clips[0];
  issuePage(f,[issue(clip,'issue',5,8)]);
  f.context.CutEditor.renderTrack();
  f.context.AutoIdentity={busy:true};f.context.CutEditor.renderIssueLane();
  assert.equal(f.get('issue-ticks').children.length,1);
  assert.equal(f.get('issue-ticks').hidden,false);
});

test('已处理的标记从编辑轨上撤掉，去处是审阅页的「已处理」',()=>{
  const f=setup(),clip=f.context.CutEditor.document().clips[0];
  const all=[issue(clip,'issue',5,8),issue(clip,'done',20,24,'applied')];
  issuePage(f,all);
  f.context.CutEditor.renderTrack();
  assert.equal(f.get('issue-ticks').children.length,1,'只画待处理');
  assert.equal(f.get('issue-ticks').children[0].dataset.state,'pending');
  all.forEach(e=>e.state='applied');
  f.context.CutEditor.renderIssueLane();
  assert.equal(f.get('issue-ticks').children.length,0);
  assert.equal(f.get('issue-ticks').hidden,true);
});

test('actual controller ripple drag changes one source window and every downstream sequence position',()=>{
  const f=setup();splitThree(f);const before=f.doc().clips.map(c=>({...c})),id=before[1].id;
  const handle=f.get('cut-overlay').querySelector('.cut-handle[data-cut-id="'+id+'"][data-edge="end"]');pointer(handle,400);
  assert.equal(handle.dataset.trimming,'true');handle.emit('pointermove',{clientX:280});
  const next=f.get('cut-overlay').querySelector('.cut-segment[data-cut-id="'+before[2].id+'"]');assert.equal(next.style.left,'280px');
  handle.emit('pointerup',{clientX:280});const after=f.doc().clips;
  assert.deepEqual(after[0],before[0]);assert.deepEqual(after[2],before[2]);assert.equal(after[1].sourceOut,140);assert.equal(f.app.state.totalFrames,240);assert.equal(f.context.CutEditor.sourceFrame(140),200);
  assert.equal(handle.dataset.trimming,undefined);press(f,'z',{ctrlKey:true});assert.equal(f.app.state.totalFrames,300);
});
test('pointer cancellation does not commit the preview and removes trim affordance',()=>{
  const f=setup();splitThree(f);const before=JSON.stringify(f.doc()),id=f.doc().clips[1].id;
  const handle=f.get('cut-overlay').querySelector('.cut-handle[data-cut-id="'+id+'"][data-edge="start"]');pointer(handle,200);handle.emit('pointermove',{clientX:240});handle.emit('pointercancel');
  assert.equal(JSON.stringify(f.doc()),before);assert.equal(handle.dataset.trimming,undefined);
});
test('actual controller persists reordered duplicates and restores sequence/native playback mapping',()=>{
  const f=setup();splitThree(f);const clips=f.doc().clips,id=clips[2].id;
  const node=f.get('cut-overlay').querySelector('.cut-segment[data-cut-id="'+id+'"]');pointer(node,500);node.emit('pointermove',{clientX:0});node.emit('pointerup',{clientX:0});duplicateSelected(f);
  assert.deepEqual(f.doc().clips.map(c=>c.sourceIn),[200,200,0,100]);assert.equal(f.app.state.totalFrames,400);
  assert.equal(f.context.CutEditor.sourceFrame(100),200);assert.deepEqual(JSON.parse(JSON.stringify(f.context.CutEditor.playbackFrame(300,99))),{frame:100,seek:true});
  f.context.CutEditor.loadVideo('other.mp4',100);f.context.CutEditor.loadVideo('sample.mp4',300);
  assert.deepEqual(f.doc().clips.map(c=>c.sourceIn),[200,200,0,100]);assert.equal(f.app.state.totalFrames,400);assert.equal(f.context.CutEditor.sourceFrame(200),0);
});
test('in-flight source analysis attaches to latest cuts and does not replace manual edits',async()=>{
  const f=setup();let complete;f.context.API={noFaceScan:()=>new Promise(resolve=>{complete=resolve;})};
  const pending=f.context.CutEditor.scanOriginal();splitThree(f);duplicateSelected(f);const before=JSON.stringify(f.doc().clips);
  complete({status:'complete',result:{total:300,candidates:[{start:0,end:299}],scan_version:5}});await pending;
  assert.equal(JSON.stringify(f.doc().clips),before);assert.equal(f.doc().assets[0].originalRanges.length,0);assert.equal(f.app.state.totalFrames,400);
});

test('body drag within its existing slot springs back without saving an edit or moving the playhead',()=>{
  const f=setup();splitThree(f);const before=f.store.get('ms-sequence-v3:sample.mp4'),id=f.doc().clips[1].id;
  f.app.state.currentFrame=120;const node=f.get('cut-overlay').querySelector('.cut-segment[data-cut-id="'+id+'"]');pointer(node,300);
  node.emit('pointermove',{clientX:340});assert.equal(node.style.transform,'translateX(40px)');
  assert.equal(f.get('cut-overlay').querySelectorAll('.is-insertion').length,0);
  node.emit('pointerup',{clientX:340});assert.equal(f.store.get('ms-sequence-v3:sample.mp4'),before);assert.equal(f.app.state.currentFrame,120);
  assert.equal(node.style.transform,'');assert.equal(node.classList.contains('is-dragging'),false);
  const animation=node.animations[0];assert.equal(animation.options.duration,220);
  assert.equal(animation.frames[0].transform,'translateX(40px)');assert.equal(animation.frames.at(-1).transform,'translateX(0px)');
  assert.deepEqual(f.get('cut-overlay').querySelectorAll('.cut-segment').map(n=>n.style.left),['0px','200px','400px']);
  press(f,'z',{ctrlKey:true});assert.equal(f.doc().clips.length,2,'a failed reorder adds no undo entry');
});

test('single-clip and terminal-slot drags cannot create a free-positioned clip',()=>{
  const f=setup(),before=f.store.get('ms-sequence-v3:sample.mp4'),node=f.get('cut-overlay').querySelector('.cut-segment');
  pointer(node,100);node.emit('pointermove',{clientX:800});node.emit('pointerup',{clientX:800});
  assert.equal(f.store.get('ms-sequence-v3:sample.mp4'),before);assert.equal(node.style.left,'0px');assert.equal(node.style.transform,'');assert.equal(node.animations.length,1);
});

test('cancel, lost capture and Escape restore the original slot even over a valid insertion point',()=>{
  for(const type of ['pointercancel','lostpointercapture','Escape']){
    const f=setup();splitThree(f);const before=f.store.get('ms-sequence-v3:sample.mp4'),id=f.doc().clips[2].id;
    const node=f.get('cut-overlay').querySelector('.cut-segment[data-cut-id="'+id+'"]');pointer(node,500);node.emit('pointermove',{clientX:0});
    assert.equal(f.get('cut-overlay').querySelectorAll('.is-insertion').length,1);
    if(type==='Escape')press(f,'Escape');else node.emit(type);
    assert.equal(f.store.get('ms-sequence-v3:sample.mp4'),before);assert.equal(node.style.transform,'');assert.equal(node.animations.length,1);
    assert.equal(f.get('cut-overlay').querySelectorAll('.is-insertion').length,0);
  }
});

test('dropping outside the video track cannot submit an otherwise valid reorder',()=>{
  const f=setup();splitThree(f);const before=f.store.get('ms-sequence-v3:sample.mp4'),id=f.doc().clips[2].id;
  const node=f.get('cut-overlay').querySelector('.cut-segment[data-cut-id="'+id+'"]');pointer(node,500);
  node.emit('pointermove',{clientX:0,clientY:120});node.emit('pointerup',{clientX:0,clientY:120});
  assert.equal(f.store.get('ms-sequence-v3:sample.mp4'),before);assert.equal(node.style.transform,'');assert.equal(node.animations.length,1);
});

test('reduced motion restores instantly and a return animation can be interrupted by a new drag',()=>{
  const reduced=setup({reducedMotion:true}),first=reduced.get('cut-overlay').querySelector('.cut-segment');
  pointer(first,100);first.emit('pointermove',{clientX:120});first.emit('pointerup',{clientX:120});assert.equal(first.style.transform,'');assert.equal(first.animations,undefined);
  const f=setup(),node=f.get('cut-overlay').querySelector('.cut-segment');pointer(node,100);node.emit('pointermove',{clientX:140});node.emit('pointerup',{clientX:140});
  const previous=node.animations[0];node.returnOffset=20;pointer(node,120);assert.equal(node.style.transform,'translateX(20px)');node.emit('pointermove',{clientX:130});
  assert.equal(previous.cancelled,true);assert.equal(node.style.transform,'translateX(30px)');node.emit('pointerup',{clientX:130});
  assert.equal(node.animations[1].frames[0].transform,'translateX(30px)');assert.equal(node.style.transform,'');
});

test('returning from a valid insertion to the original slot commits no reorder',()=>{
  const f=setup();splitThree(f);const before=f.store.get('ms-sequence-v3:sample.mp4'),id=f.doc().clips[2].id;
  const node=f.get('cut-overlay').querySelector('.cut-segment[data-cut-id="'+id+'"]');pointer(node,500);
  node.emit('pointermove',{clientX:0});assert.equal(f.get('cut-overlay').querySelectorAll('.is-insertion').length,1);
  node.emit('pointermove',{clientX:520});node.emit('pointerup',{clientX:520});
  assert.equal(f.store.get('ms-sequence-v3:sample.mp4'),before);assert.equal(node.style.transform,'');assert.equal(node.animations[0].frames[0].transform,'translateX(20px)');
});

test('switching sources during a drag cancels capture and late release cannot edit the new sequence',()=>{
  const f=setup();splitThree(f);const before=f.store.get('ms-sequence-v3:sample.mp4'),id=f.doc().clips[2].id;
  const node=f.get('cut-overlay').querySelector('.cut-segment[data-cut-id="'+id+'"]');pointer(node,500);node.emit('pointermove',{clientX:0});
  f.context.CutEditor.loadVideo('other.mp4',100);const other=f.store.get('ms-sequence-v3:other.mp4');node.emit('pointerup',{clientX:0});
  assert.equal(node.hasPointerCapture(1),false);assert.equal(node.style.transform,'');
  assert.equal(f.store.get('ms-sequence-v3:sample.mp4'),before);assert.equal(f.store.get('ms-sequence-v3:other.mp4'),other);
});

function addPeople(f){const policy=f.context.MergeIdentity;policy.addReference('0_0',{},{id:'A',label:'A',model:'model-A'});policy.addReference('0_1',{},{id:'B',label:'B',model:''});}

test('project people persist explicit original binding beside one loaded model and survive reopen',async()=>{
  const f=setup({identity:true});addPeople(f);splitThree(f);duplicateSelected(f);
  const identity=await f.context.MergeIdentity.prepare();
  assert.equal(identity.face_model_map['0_0'],'model-A');assert.equal(identity.face_model_map['0_1'],'');
  assert.equal(f.context.MergeIdentity.people().find(p=>p.id==='B').model,'');
  const doc=await f.context.CutEditor.exportDocument({...identity,identity_scope:'selected'});
  assert.deepEqual(Array.from(doc.clips,c=>c.sourceIn),[0,100,200,200]);assert.equal(doc.people.find(p=>p.id==='B').model,'');
  assert.equal(doc.people.find(p=>p.id==='B').name,'B');assert.equal(doc.people.find(p=>p.id==='B').references.length,1);
  const reopened=setup({identity:true,storage:f.store});assert.equal(reopened.context.MergeIdentity.people().find(p=>p.id==='B').model,'');
  assert.equal(reopened.doc().clips.length,4);assert.equal(reopened.store.has('ms-people-v1:sample.mp4'),false,'legacy key is not overwritten');
});

test('local target previews do not mutate cached project bindings and reset is one undoable command',async()=>{
  const f=setup({identity:true});addPeople(f);f.context.MergeIdentity.assignModel('0_1','model-A');splitThree(f);
  f.context.CutEditor.selectTargets(['A']);const revision=f.context.CutEditor.revisionToken();
  const preview=await f.context.MergeIdentity.preview(200);assert.equal(preview.identity_models['0_1'],'');
  assert.equal(f.context.CutEditor.revisionToken(),revision,'reference computation is not a user edit');
  assert.equal((await f.context.MergeIdentity.prepare()).face_model_map['0_1'],'model-A');
  // 片段页已退役：直接走同一引擎命令验证「恢复项目设置」的撤销语义
  f.context.CutEditor.updateDocument('恢复项目人物设置',d=>{const c=d.clips.find(c=>c.id===f.context.CutEditor.selectedId());c.mode='inherit';delete c.legacyPersonMode;c.targetPersonIds=[];});
  assert.equal(f.doc().clips[2].targetPersonIds.length,0);press(f,'z',{ctrlKey:true});assert.deepEqual(f.doc().clips[2].targetPersonIds,['A']);
});

test('person original choice, correction, asset declaration and merge use the shared undo history',async()=>{
  const f=setup({identity:true});addPeople(f);f.context.CutEditor.selectClip(0);f.context.MergeIdentity.assignModel('0_0','');
  assert.equal(f.context.CutEditor.isOriginal(0),true);press(f,'z',{ctrlKey:true});assert.equal(f.context.CutEditor.isOriginal(0),false);
  f.context.CutEditor.setSinglePerson('A');assert.deepEqual(Array.from(f.context.CutEditor.targetsAt(0)),['A']);
  press(f,'z',{ctrlKey:true});assert.equal(f.context.CutEditor.targetsAt(0).length,0);
  f.context.MergeIdentity.moveReference('0_1','A');assert.equal(f.doc().people.length,1);
  assert.equal(f.app.state.faceModelMap['0_1'],'model-A');press(f,'z',{ctrlKey:true});assert.equal(f.doc().people.length,2);assert.equal(f.app.state.faceModelMap['0_1'],'');
  f.context.CutEditor.selectTargets(['B']);assert.equal(f.context.CutEditor.isOriginal(0),true);
  assert.equal(f.context.MergeIdentity.removePerson('B'),false,'cannot silently widen a deleted explicit target');assert.equal(f.doc().people.length,2);
});

test('a fresh project can detect targets before binding and all-original export needs no DFM',async()=>{
  const f=setup({identity:true});assert.equal(f.context.CutEditor.isOriginal(0),true);
  const preview=await f.context.MergeIdentity.preview(0);assert.equal(preview.person_mode,'unknown');assert.equal(preview.identity_scope,'selected');
  const prepared=await f.context.MergeIdentity.prepare();assert.equal(Object.keys(prepared.face_model_map).length,0);
  f.app.state.loadedModel='';f.app.state.modelKey='';assert.equal((await f.context.MergeIdentity.prepare()).default_model,'');
});

test('an original-only local target retains its person in the export document',async()=>{
  const f=setup({identity:true});addPeople(f);f.context.CutEditor.selectClip(0);f.context.CutEditor.selectTargets(['B']);
  const identity=await f.context.MergeIdentity.prepare();
  assert.equal(Object.keys(identity.face_db).length,0,'original-only plan needs no computed embeddings');
  const document=await f.context.CutEditor.exportDocument({...identity,identity_scope:'selected'});
  assert.equal(document.people.find(p=>p.id==='B').model,'');assert.deepEqual(Array.from(document.clips[0].targetPersonIds),['B']);
});

test('an old backend blocks protected-person inference and a lost DFM does not erase bindings',async()=>{
  const f=setup({identity:true});addPeople(f);f.context.API.getExportFeatures=async()=>({edit_version:2});
  await assert.rejects(f.context.MergeIdentity.prepare(),/人物原画规则/);
  f.context.MergeIdentity.assignModel('0_0','lost-model');
  await f.context.MergeIdentity.restore();assert.equal(f.app.state.faceModelMap['0_0'],'lost-model');assert.equal(f.app.state.faceModelMap['0_1'],'');
  assert.match(f.app.message,/失效模型/);
});

test('legacy unresolved binding is not silently turned into an explicit original choice',async()=>{
  const legacy={db:{'0_0':{person_id:'A'},'0_1':{person_id:'B'}},mapping:{'0_0':'model-A'},models:{'model-A':true,'model-B':true}};
  const f=setup({identity:true,legacy});assert.equal(f.context.MergeIdentity.people().find(p=>p.id==='B').needsBinding,true);
  f.context.MergeIdentity.renamePerson('A','Renamed A');assert.equal(f.doc().people.find(p=>p.id==='B').bindingUnresolved,true);
  assert.equal(f.doc().identityScope,'all','renaming must not change legacy processing scope');
  f.context.MergeIdentity.assignModel('0_0','model-A');
  await assert.rejects(f.context.MergeIdentity.prepare(),/未确定的人物处理/);
  f.context.CutEditor.selectClip(0);f.context.CutEditor.selectTargets(['A']);assert.equal((await f.context.MergeIdentity.prepare()).face_model_map['0_1'],'','an excluded unresolved person cannot block this clip');
  f.context.MergeIdentity.assignModel('0_1','');assert.equal(f.doc().people.find(p=>p.id==='B').bindingUnresolved,undefined);
  assert.equal((await f.context.MergeIdentity.prepare()).face_model_map['0_1'],'');assert.equal(legacy.mapping['0_1'],undefined);
});

test('a local target plus a legacy single clip only requires bindings for reference-based clips',async()=>{
  const legacy={db:{'0_0':{person_id:'A'},'0_1':{person_id:'B'}},mapping:{'0_0':'model-A'},models:{'model-A':true,'model-B':true}};
  const f=setup({identity:true,legacy});f.context.MergeIdentity.assignModel('0_0','model-A');
  const identity=await f.context.MergeIdentity.prepare([{start:0,end:99,targetPersonIds:['A']},{start:100,end:199,person_mode:'single'}]);
  assert.equal(identity.default_model,'model-A');assert.equal(identity.face_model_map['0_0'],'model-A');assert.equal(identity.face_model_map['0_1'],'');
  assert.equal(f.doc().people.find(p=>p.id==='B').bindingUnresolved,true);
});

test('trim hint is temporary and full-source recovery appears only on an empty sequence',()=>{
  const f=setup(), editor=f.context.CutEditor;
  assert.equal(f.get('cut-add').hidden,true);
  press(f,'+');
  assert.equal(editor.document().clips.length,1,'no selection must not append a duplicate source');
  f.get('cut-overlay').querySelector('.cut-segment').onfocus();
  f.app.state.currentFrame=90;
  f.get('cut-in').onpointerenter();
  assert.equal(f.get('cut-overlay').querySelector('.trim-hint').style.width,'30%');
  assert.equal(editor.document().clips[0].sourceIn,0);
  f.get('cut-in').onpointerleave();
  assert.equal(f.get('cut-overlay').querySelector('.trim-hint'),null);
  press(f,'Delete');
  assert.equal(f.get('cut-add').hidden,false);
  f.get('cut-add').onclick();
  assert.equal(editor.document().clips[0].sourceOut,300);
  assert.equal(f.get('cut-add').hidden,true);
});

test('single model binds the top full-source candidate, preserves manual decisions and skips ties',async()=>{
  for(const kind of ['winner','tie','manual','sampled']){
    const f=setup({identity:true,automatic:true}), editor=f.context.CutEditor, auto=f.context.AutoIdentity;
    const face={frame:7,rect:[1,2,10,12],embedding:[1,0]};
    let requests=0;
    f.context.fetch=async(url,options)=>({ok:true,json:async()=>{
      if(url.endsWith('/sequence/assets'))return {asset:{totalFrames:300,fps:'30',fingerprint:'source'}};
      requests++;
      assert.equal(JSON.parse(options.body).full_survey,true);
      if(kind==='manual')editor.updateDocument('保留原画',d=>{d.people=[{id:'manual',name:'手选',model:'',references:[]}];});
      return {status:'complete',fullSurvey:kind!=='sampled',autoCandidates:[{count:20,faces:[face]},{count:kind==='tie'?20:10,faces:[face]}]};
    }});
    await auto.maybeBindPrimary();
    assert.equal(requests,1,f.app.message || JSON.stringify({model:auto.primaryModel(),cuts:auto.workingCuts(),people:auto.doc()?.people}));
    const people=editor.document().people;
    if(kind==='winner'){
      assert.equal(people[0].model,'model-A');
      assert.equal(people[0].references[0].frame,7);
      press(f,'z',{ctrlKey:true});
      assert.equal(editor.document().people.length,0);
      await auto.maybeBindPrimary();
      assert.equal(requests,1,'undo does not immediately bind again');
    }else if(kind==='manual')assert.equal(people[0].id,'manual');
    else assert.equal(people.length,0);
  }
});

test('automatic processing attaches a source plan without replacing current cuts; disable and review choices undo',async()=>{
  const f=setup({identity:true,automatic:true});addPeople(f);splitThree(f);const clips=JSON.stringify(f.doc().clips);
  assert.equal(f.context.AutoIdentity.busy,false,'model binding does not start full-source analysis');
  assert.equal(f.context.AutoIdentity.blockingAll(),false,'export can match faces without a precomputed plan');
  const event={id:'e',start:5,end:8,reason:'identity_unmatched',previewFrames:[5,6,8]};
  f.context.fetch=async url=>({ok:true,json:async()=>url.endsWith('/sequence/assets')?{asset:{totalFrames:300,fps:'30',width:96,height:64,fingerprint:'fixture'}}:
    {id:'job',status:'complete',plan:{jobId:'job',signature:'signature',version:'source-identity-2'},events:[event],recoveredEvents:2,recoveredFaces:3,autoReferences:1}});
  await f.context.AutoIdentity.start();assert.equal(f.context.AutoIdentity.ready(),true);assert.equal(JSON.stringify(f.doc().clips),clips);
  assert.equal(f.doc().assets[0].identityEvents.length,1);const context=f.context.AutoIdentity.key();
  f.context.CutEditor.keepIdentityEventOriginal(event);assert.equal(f.doc().assets[0].identityOriginalRanges.length,1);
  assert.equal(f.context.CutEditor.isOriginal(6),true);assert.equal(f.context.AutoIdentity.key(),context);assert.equal(JSON.stringify(f.doc().clips),clips);
  press(f,'z',{ctrlKey:true});assert.equal(f.doc().assets[0].identityOriginalRanges,undefined);
  f.context.AutoIdentity.disable();assert.equal(f.doc().automaticIdentity,false);assert.equal(f.context.AutoIdentity.blocking(),false);
  press(f,'z',{ctrlKey:true});assert.equal(f.context.AutoIdentity.ready(),true);
  f.context.MergeIdentity.renamePerson('A','Another name');assert.equal(f.context.AutoIdentity.ready(),true);
  f.context.CutEditor.setIdentityThreshold(.6);assert.equal(f.context.AutoIdentity.ready(),false);assert.equal(f.context.AutoIdentity.blocking(),false);
});

test('a cancelled preparation cannot overwrite the status of a later completed analysis',async()=>{
  const f=setup({identity:true,automatic:true});addPeople(f);let failOld;
  f.context.API.getExportFeatures=()=>new Promise((_,reject)=>{failOld=reject;});
  const old=f.context.AutoIdentity.start();await f.context.AutoIdentity.cancel();
  f.context.API.getExportFeatures=async()=>({people_policy:2,identity_plan:1});
  f.context.fetch=async url=>({ok:true,json:async()=>url.endsWith('/sequence/assets')?{asset:{totalFrames:300,fps:'30',width:96,height:64,fingerprint:'fixture'}}:
    {id:'new-job',status:'complete',plan:{jobId:'new-job',signature:'new-signature',version:'source-identity-2'},events:[],recoveredEvents:0,recoveredFaces:0,autoReferences:0}});
  await f.context.AutoIdentity.start();const message=f.context.AutoIdentity.message;assert.equal(f.context.AutoIdentity.ready(),true);
  failOld(Error('old preparation failed'));await old;
  assert.equal(f.context.AutoIdentity.message,message);assert.equal(f.context.AutoIdentity.ready(),true);assert.equal(f.context.AutoIdentity.busy,false);
});

test('selected light analysis is requested and persisted without changing cuts',async()=>{
  const f=setup({identity:true,automatic:true});addPeople(f);splitThree(f);
  const cuts=JSON.stringify(f.doc().clips),requests=[];
  f.get('stage-card__analysis-mode').value='light';
  f.context.fetch=async(url,options)=>({ok:true,json:async()=>{
    if(url.endsWith('/sequence/assets'))return {asset:{totalFrames:300,fps:'30',width:96,height:64,fingerprint:'fixture'}};
    requests.push(JSON.parse(options.body));
    return {id:'light-job',status:'complete',plan:{jobId:'light-job',signature:'signature',version:'source-identity-2',analysisMode:'light'},events:[],recoveredEvents:0,recoveredFaces:0,autoReferences:0};
  }});
  await f.context.AutoIdentity.start();
  assert.equal(requests.length,1);
  assert.equal(requests[0].analysis_mode,'light');
  assert.equal(f.doc().assets[0].identityPlan.analysisMode,'light');
  assert.equal(f.context.AutoIdentity.ready(),true);
  assert.equal(JSON.stringify(f.doc().clips),cuts);
});


test('a newly confirmed replacement target requires a deliberate model choice and preserves other people',async()=>{
  const f=setup({identity:true,automatic:true}),policy=f.context.MergeIdentity;
  policy.addReference('0_0',{frameIdx:0},{id:'A',label:'Target',model:'',needsBinding:true});
  assert.equal(f.doc().people.length,1);
  assert.equal(f.doc().people[0].bindingUnresolved,true);
  assert.equal(f.doc().identityScope,'selected');
  assert.equal(f.context.AutoIdentity.eligible(),false);
  await f.context.AutoIdentity.start();
  assert.equal(f.context.AutoIdentity.busy,false);
  assert.equal(f.doc().assets[0].identityPlan,undefined);
  policy.assignModel('0_0','model-A');
  assert.equal(f.doc().people[0].bindingUnresolved,undefined);
  assert.equal(f.context.AutoIdentity.eligible(),true);
  policy.addReference('0_1',{frameIdx:0},{id:'B',label:'Other',model:''});
  assert.equal(f.doc().people.find(p=>p.id==='B').model,'');
  assert.equal(f.doc().people.find(p=>p.id==='A').model,'model-A');
  policy.addReference('10_0',{frameIdx:10},{id:'C',label:'Second target',model:'',needsBinding:true});
  assert.equal(f.doc().people.find(p=>p.id==='C').bindingUnresolved,true);
  policy.assignModel('10_0','');
  assert.equal(f.doc().people.find(p=>p.id==='C').bindingUnresolved,undefined);
});

test('an unfinished no-face scan can be retried without changing the edit',async()=>{
  const f=setup(),before=JSON.stringify(f.doc().clips);
  f.context.API={noFaceScan:async()=>{throw Error('scan offline');}};
  await f.context.CutEditor.scanOriginal();
  assert.equal(f.context.CutEditor.scanning(),false);
  assert.equal(f.get('no-face-scan-status').textContent,'分析待继续');
  assert.equal(f.get('no-face-scan-action').textContent,'继续分析');
  assert.equal(f.context.CutEditor.originalScanIncomplete([{mode:'swap'}]),true);
  assert.equal(f.context.CutEditor.originalScanIncomplete([{mode:'original'}]),false);
  f.context.API.noFaceScan=async()=>({status:'complete',result:{total:300,ranges:[],scan_version:4}});
  await f.context.CutEditor.scanOriginal();
  assert.equal(f.context.CutEditor.originalScanIncomplete([{mode:'swap'}]),false);
  assert.match(f.get('no-face-scan-status').textContent,/逐帧检查完成/);
  assert.equal(JSON.stringify(f.doc().clips),before);
});

test('a paused scan can be cancelled with one click and never applies a late result',async()=>{
  const f=setup(),editor=f.context.CutEditor;
  let finish;
  f.context.API={noFaceScan:()=>new Promise(resolve=>{finish=resolve;})};
  const pending=editor.scanOriginal();
  f.context.ExportFlow={_progressMode:'running'};
  editor.refreshOriginalScanStatus();
  assert.match(f.get('no-face-scan-status').textContent,/已暂停/);
  assert.equal(f.get('no-face-scan-action').textContent,'取消');
  f.get('no-face-scan-action').onclick();
  assert.equal(f.get('no-face-scan-status').textContent,'分析已暂停');
  assert.equal(f.get('no-face-scan-action').textContent,'继续分析');
  finish({status:'complete',result:{total:300,ranges:[{start:10,end:150}],scan_version:4}});
  await pending;
  assert.equal(editor.originalScanIncomplete([{mode:'swap'}]),true);
});

test('timeline scan keeps its own status alongside toolbar analysis',async()=>{
  const f=setup(),editor=f.context.CutEditor;
  let finish;
  f.context.API={noFaceScan:()=>new Promise(resolve=>{finish=resolve;})};
  const pending=editor.scanOriginal();
  assert.equal(f.get('no-face-scan-bar').hidden,false);
  assert.equal(f.get('no-face-scan-status').textContent,'分析中 · 逐帧检查');
  f.context.AutoIdentity={busy:true};
  editor.refreshOriginalScanStatus();
  assert.equal(f.get('no-face-scan-bar').hidden,false);
  assert.equal(f.get('timeline-task-status').hidden,false);
  f.get('auto-chip').hidden=true;
  f.context.AutoIdentity=null;
  editor.refreshOriginalScanStatus();
  assert.equal(f.get('no-face-scan-bar').hidden,false);
  assert.equal(f.get('timeline-task-status').hidden,false);
  assert.equal(f.get('auto-chip').hidden,true);
  finish({status:'complete',result:{total:300,ranges:[],scan_version:4}});
  await pending;
  assert.match(f.get('no-face-scan-status').textContent,/逐帧检查完成/);
});

test('refresh shows the backend analysis progress instead of the inactive scan error',async()=>{
  const f=setup(),editor=f.context.CutEditor;
  f.context.API={
    noFaceScan:async()=>{throw Error('scan offline');},
    backgroundAnalysisProgress:async()=>({analysis:{label:'人物分析',progress:53}})
  };
  await editor.queueOriginalScans();
  assert.equal(f.get('no-face-scan-bar').hidden,true);
  const status=f.get('timeline-background-analysis');
  assert.equal(status.hidden,false);
  assert.equal(status.textContent,'人物分析 53%');
});

test('a lost scan polling id reattaches without cancelling the backend job',async()=>{
  const f=setup(),calls=[];
  f.context.API={noFaceScan:async(path,id,cancel)=>{
    calls.push([path,id,cancel]);
    if(calls.length===1)return {id:'old',status:'running',done:2,total:3};
    if(calls.length===2)throw Object.assign(Error('job gone'),{status:404});
    return {id:'new',status:'complete',result:{total:300,ranges:[],scan_version:4}};
  }};
  const pending=f.context.CutEditor.scanOriginal();
  await new Promise(setImmediate);f.timers.shift()();
  await new Promise(setImmediate);f.timers.shift()();
  await pending;
  assert.deepEqual(calls,[['sample.mp4',null,false],['','old',undefined],['sample.mp4',null,false]]);
  assert.match(f.get('no-face-scan-status').textContent,/逐帧检查完成/);
});

test('analysis card restores saved results and continues only unfinished checks',()=>{
  const f=setup({identity:true,automatic:true}), {AutoIdentity:auto,CutEditor:editor}=f.context;
  const asset=editor.document().assets[0];
  asset.identitySummary={recoveredEvents:3};
  const incomplete={id:asset.id,name:'sample.mp4',text:'待完成逐帧检查'};
  let checks=[incomplete,{id:'queued',name:'other.mp4',text:'逐帧检查排队中',active:true}];
  const started=[];
  editor.reviewPage={analysisChecks:()=>checks};
  editor.continueAnalysis=ids=>started.push(...ids);
  auto.render();
  assert.equal(f.get('stage-card__cancel').hidden,false);
  assert.equal(f.get('stage-card__start').hidden,true);
  assert.equal(f.get('stage-card__body').hidden,true);
  checks=[incomplete];
  auto.render();
  assert.equal(f.get('stage-card__start').textContent,'继续分析');
  assert.equal(f.get('stage-card__start').hidden,false);
  assert.equal(f.get('stage-card__cancel').hidden,true);
  assert.equal(f.get('stage-card__body').hidden,true);
  auto.startFromCard();
  assert.deepEqual(started,[asset.id]);
  checks=[];
  auto.render();
  assert.equal(f.get('stage-card__progress').hidden,true);
  assert.equal(f.get('stage-card__start').hidden,true);
  assert.equal(f.get('stage-card__body').hidden,false);
  assert.equal(f.get('stage-card__stats').children[2].children[0].textContent,'3 处');
});

test('review selection stays paused, reuses prefetched source frames, and shows an empty card',async()=>{
  const f=setup();
  const editor=f.context.CutEditor;
  editor.document().assets[0].fingerprint='source';
  vm.runInContext(fs.readFileSync('MergeStudio/ui/js/review-page.js','utf8'),f.context);
  const page=editor.reviewPage;
  const calls=[];
  f.context.API={getFrame:async(frame)=>{calls.push(frame);return {blob:async()=>({frame})};}};
  f.app.togglePlay=()=>assert.fail('review selection started playback');
  f.app.seekFrame=(frame,quick,options)=>{
    assert.equal(quick,false);
    assert.equal(options.reviewFirstFrame,true);
    return page.firstFrame(frame);
  };
  function item(id,start){
    return {id,kind:'manual',state:'pending',places:1,occurrences:[{clipId:editor.document().clips[0].id,start,end:start+2}]};
  }
  page.mode='review';
  page.data.items=[item('first',10),item('second',20)];
  const render=page.render;
  page.render=()=>{};
  await page.select('first');
  await page.select('second');
  assert.deepEqual(calls,[10,20]);
  assert.deepEqual(Array.from(page.loop),[20,22]);
  page.filter='unsure';
  page.activeId=null;
  page.render=render;
  page.render();
  assert.equal(f.get('review-page-card').children[0].textContent,'暂无「待定」条目');
});
