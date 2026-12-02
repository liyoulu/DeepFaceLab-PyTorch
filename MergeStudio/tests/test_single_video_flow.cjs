const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const S=require('../ui/js/sequence-model.js');
function fixture(initial={},originalLoad=()=>{}){
  const storage=new Map(Object.entries(initial)), events={}, nodes=new Map();
  const node=id=>{if(!nodes.has(id))nodes.set(id,{hidden:true,textContent:'',value:'',classList:{toggle(){}},replaceChildren(){},append(){},pause(){},close(){},showModal(){},focus(){}});return nodes.get(id)};
  let doc=S.empty(), syncs=0;
  const asset=path=>({id:S.id(),path,name:path.split('/').pop(),fps:'30',width:640,height:480,totalFrames:100,fingerprint:'same'});
  const requests=[];
  const context={console,Promise,JSON,Date,Set,AbortController,URL,Blob,setTimeout:()=>1,clearTimeout(){},setInterval(){},clearInterval(){},requestAnimationFrame(){},
    localStorage:{getItem:k=>storage.get(k)||null,setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)},
    document:{getElementById:node,addEventListener:(event,fn)=>{events[event]=fn},createElement:()=>node('created')},
    fetch:async (url,opts={})=>{requests.push(url);let data;if(url==='/api/sequence/preview')data=JSON.parse(opts.body);else if(url==='/api/projects')data={projects:[]};else if(url==='/api/sequence/assets')data={asset:asset(JSON.parse(opts.body).path)};else if(url==='/api/projects/validate')data={document:JSON.parse(opts.body).document,changedAssets:[]};else if(url.startsWith('/api/projects/')){if(opts.method==='PUT'){const d=JSON.parse(opts.body).document;data={document:{...d,revision:d.revision+1}}}else throw Error('broken project');}else throw Error(url);return {ok:true,json:async()=>data}},
    App:{state:{config:{},videoPaths:{}},setStatus(){},stopPlayback(){},_setPlayButtonIcon(){},seekFrame:async()=>{},loadFrame:originalLoad,togglePlay(){},_saveState(){},_syncFromBackend(){syncs++}},
    CutEditor:{document:()=>doc,currentAsset:()=>doc.assets[0],selectedId:()=>doc.clips[0]?.id,loadDocument:d=>{doc=S.clone(d)},activateFrame(){},exportRanges:()=>[]},
    Preview:{clearAll(){}},API:{getExportFeatures:async()=>({workspace_project:true})},SequenceModel:S};
  context.window=context;vm.createContext(context);vm.runInContext(fs.readFileSync(require.resolve('../ui/js/workspace-project.js'),'utf8'),context);
  return {context,events,storage,requests,get doc(){return doc},get syncs(){return syncs}};
}
test('startup remains empty and stale project failure does not block a new video',async()=>{
  const f=fixture({'ms-project-current':'bad','ms-project-last':'bad'});await f.events.DOMContentLoaded();
  assert.equal(f.requests.length,0);assert.equal(f.syncs,0);assert.equal(f.context.WorkspaceProject.restoring,false);
  await f.context.App.selectVideo('a','C:/a.mp4');assert.equal(f.doc.assets.length,1);assert.equal(f.doc.assets[0].path,'C:/a.mp4');
  await f.context.App.selectVideo('b','C:/b.mp4');assert.equal(f.doc.assets.length,1);assert.equal(f.doc.assets[0].path,'C:/b.mp4');
});
for(const playbackMode of ['merge']){
  test(playbackMode+' plays the rendered result and advances only after each frame commits',async()=>{
    const f=fixture(),{App,WorkspaceProject}=f.context;
    await App.selectVideo('a','C:/a.mp4');
    Object.assign(App.state,{playbackMode,currentFrame:1,totalFrames:4,mergePlayRate:4});
    f.doc.people=[{id:'person',model:'model-A'}];
    const timers=[],requests=[],painted=[];
    f.context.setTimeout=fn=>timers.push(fn);
    f.context.Timeline={updatePlayhead:frame=>painted.push(frame)};
    App.updateTimecode=()=>{};
    let complete;
    App.loadFrame=(frame,options)=>{
      requests.push([frame,options]);
      return new Promise(resolve=>complete=resolve);
    };
    App.togglePlay();
    const first=timers.shift()();
    assert.equal(requests[0][0],1);
    assert.equal(requests[0][1].playback,true);
    assert.deepEqual(timers,[]);
    assert.deepEqual(painted,[]);
    complete(true);
    await first;
    assert.deepEqual(painted,[1]);
    const second=timers.shift()();
    assert.equal(requests[1][0],2);
    App.togglePlay();
    assert.equal(requests[1][1].isCurrent(),false);
    complete(true);
    await second;
    assert.deepEqual(painted,[1]);
    assert.deepEqual(timers,[]);
    assert.equal(App.state.currentFrame,1);
  });
}
test('original playback uses the video with a model bound and keeps the review loop',async()=>{
  const {context}=fixture(),{App,CutEditor,WorkspaceProject,Preview}=context;
  await App.selectVideo('a','C:/a.mp4');
  Object.assign(App.state,{playbackMode:'source',modelKey:'model-A',currentFrame:2,totalFrames:100});
  const frames=[],times=[],raf=[];
  const video=context.document.getElementById('video-original');
  Object.assign(video,{dataset:{},play:async()=>{},currentTime:0});
  WorkspaceProject.activate=async frame=>{frames.push(frame);return S.at(CutEditor.document(),frame);};
  CutEditor.reviewPage={loop:[2,3]};
  context.MediaLoading={readyFrame:async (element,time)=>{element.currentTime=time;times.push(time);}};
  context.requestAnimationFrame=callback=>raf.push(callback);
  Preview.setVideoSrc=url=>{video.src=url;};
  Preview.showPlayback=()=>{};
  App.loadFrame=()=>assert.fail('native playback must not request a rendered frame');
  await App.togglePlay();
  assert.equal(video.src,'/api/sequence/media?path=C%3A%2Fa.mp4');
  assert.equal(video.muted,false);
  assert.deepEqual(times,[2/30]);
  video.currentTime=4/30;
  raf.shift()();
  assert.deepEqual(frames,[2,2]);
  const previews=[];
  App.loadFrame=(frame,options)=>previews.push([frame,options.afterSourcePlayback]);
  await App.togglePlay();
  assert.deepEqual(previews,[[2,true]]);
});
test('a pending source activation invalidates the earlier frame before it can be painted',async()=>{
  const painted=[];
  let allowFirst,allowSecond,firstStarted;
  const started=new Promise(resolve=>firstStarted=resolve);
  const f=fixture({},async(frame,options)=>{
    if(frame===3){firstStarted();await new Promise(resolve=>allowFirst=resolve);}
    if(!options.isCurrent())return false;
    painted.push(frame);
    return true;
  });
  const {App,WorkspaceProject}=f.context;
  await App.selectVideo('a','C:/a.mp4');
  WorkspaceProject.activate=frame=>frame===15?new Promise(resolve=>allowSecond=resolve):Promise.resolve();
  const earlier=App.loadFrame(3);
  await started;
  const later=App.loadFrame(15);
  allowFirst();
  assert.equal(await earlier,false);
  assert.deepEqual(painted,[]);
  allowSecond();
  assert.equal(await later,true);
  assert.deepEqual(painted,[15]);
});

test('matching recent draft restores its cuts without appending another asset',async()=>{
  const d=S.empty();d.assets=[{id:'asset',path:'C:/a.mp4',name:'a.mp4',fps:'30',width:640,height:480,totalFrames:100,fingerprint:'same'}];d.clips=[{id:'clip',assetId:'asset',sourceIn:10,sourceOut:40,durationFrames:30}];
  const f=fixture({'ms-video-project:c:/a.mp4':JSON.stringify({id:d.id,updated:Date.now()}),['ms-project-draft:'+d.id]:JSON.stringify({document:d})});await f.events.DOMContentLoaded();await f.context.App.selectVideo('a','C:/a.mp4');
  assert.equal(f.doc.clips[0].sourceIn,10);await f.context.App.selectVideo('a','C:/a.mp4');assert.equal(f.doc.assets.length,1);assert.equal(f.doc.clips.length,1);
});




test('model trial previews the current frame without saving a binding or overriding protected frames',async()=>{
  const f=fixture();
  const {App,WorkspaceProject}=f.context;
  await App.selectVideo('a','C:/a.mp4');
  App.state.modelKey='dfm-model';
  f.doc.assets[0].originalRanges=[{start:0,end:0}];
  assert.equal(WorkspaceProject.trialModel(0),'');
  const result=await WorkspaceProject.preview(1);
  assert.equal(result.document.defaultModel,'dfm-model');
  assert.equal(result.document.clips[0].legacyPersonMode,'single');
  assert.equal(f.doc.defaultModel,undefined);
  assert.equal(f.doc.clips[0].legacyPersonMode,undefined);
  assert.equal(f.doc.people.length,0);
  assert.equal(f.requests.includes('/api/sequence/analysis'),false);
});

test('repair comparison forwards the selected plan and keeps the clip unchanged',async()=>{
  const f=fixture(),{App,WorkspaceProject}=f.context;
  await App.selectVideo('a','C:/a.mp4');
  App.state.modelKey='dfm-model';
  const original=JSON.stringify(f.doc);
  const after=await WorkspaceProject.preview(3,false,'progress-1',{job:'job-1',plan:'plan-1'});
  const before=await WorkspaceProject.preview(3,false,'progress-2');
  assert.equal(after.frame,before.frame);
  assert.equal(after.repairJob,'job-1');
  assert.equal(after.repairPlan,'plan-1');
  assert.equal(after.progressId,'progress-1');
  assert.equal(after.sourceGeometry,true);
  assert.equal(before.repairPlan,undefined);
  assert.equal(JSON.stringify(f.doc),original);
});

test('import loads the first frame and returns without waiting for no-face analysis',async()=>{
  const f=fixture(),{App,CutEditor}=f.context;
  const events=[];
  App.seekFrame=async()=>{events.push('first frame');return true;};
  CutEditor.queueOriginalScans=()=>{events.push('queue scan');return new Promise(()=>{});};
  assert.equal(await App.selectVideo('a','C:/a.mp4'),true);
  assert.deepEqual(events,['first frame','queue scan']);
});

test('export remains in settings until the review gate passes',async()=>{
  const advances=[], events=[];
  let allow=false;
  const context={setTimeout,clearTimeout,
    document:{addEventListener(){},getElementById(){return null;}},
    CutEditor:{exportRanges:()=>[{mode:'swap'}],reviewPage:{gate:async()=>({
      ok:allow,blockers:allow?[]:[{message:'无脸扫描还没有完成'}]
    })}},
    App:{state:{},setStatus(){}},
    API:{startExport:async()=>{events.push('export');return {status:'started'};}}
  };
  context.window=context;
  vm.runInContext(fs.readFileSync(require.resolve('../ui/js/export-flow.js'),'utf8'),vm.createContext(context));
  const flow=context.ExportFlow;
  for(const method of ['_stopPolling','advance','_resetProgressUI','_setStatusText','_inspectVideo','_renderOutput','_pollProgress','_setProgressActions'])flow[method]=()=>{};
  flow.advance=step=>advances.push(step);
  flow._prepareIdentity=async()=>({});
  flow._cacheFormat=()=> 'png';
  await flow.startExport();
  assert.deepEqual(advances,[]);
  assert.deepEqual(events,[]);
  allow=true;
  await flow.startExport();
  assert.deepEqual(advances,[3]);
  assert.deepEqual(events,['export']);
});

test('toolbar and timeline repair entries open the same selected source range',async()=>{
  const events={}, handlers={}, selected={start:10,end:24,assetId:'b',sequenceStart:40};
  let active='a';
  const context={
    document:{addEventListener:(event,fn)=>{events[event]=fn;},
      getElementById:id=>({addEventListener:(event,fn)=>{handlers[id]=fn;}})},
    CutEditor:{selectedRange:()=>selected,currentAsset:()=>({id:active})},
    App:{seekFrame:async frame=>{assert.equal(frame,40);active='b';},setStatus(){}},
    Timeline:{_showContextMenu(x,y,items){return items[0].action();}}
  };
  context.window=context;
  vm.runInContext(fs.readFileSync(require.resolve('../ui/js/analysis-ui.js'),'utf8'),vm.createContext(context));
  const ui=context.MergeAnalysis,opened=[];
  ui.open=async (anchor,range)=>{opened.push(range);return true;};
  events.DOMContentLoaded();
  await handlers['cut-repair']();
  await handlers['track-faces']({preventDefault(){},clientX:0,clientY:0});
  assert.deepEqual(opened,[selected,selected]);
  const actions=[];
  ui.controls=()=>{};
  ui.action=async name=>{actions.push(name);ui.job={status:'complete'};return true;};
  await ui.toggleAutoRepair(true);
  assert.deepEqual(actions,['analyze','continuity']);
});

test('reopening a project shows the source before automatically previewing its saved binding',async()=>{
  const d=S.empty();
  d.assets=[{id:'asset',path:'C:/a.mp4',name:'a.mp4',fps:'30',width:640,height:480,totalFrames:100,fingerprint:'same'}];
  d.clips=[{id:'clip',assetId:'asset',sourceIn:0,sourceOut:100,durationFrames:100,mode:'inherit'}];
  d.people=[{id:'person',model:'身份C',references:[{key:'0_0'}]}];
  const f=fixture({'ms-video-project:c:/a.mp4':JSON.stringify({id:d.id,updated:Date.now()}),['ms-project-draft:'+d.id]:JSON.stringify({document:d})});
  const {App,WorkspaceProject}=f.context;
  const frames=[], deferred=[];
  App.seekFrame=async (frame,quick,options)=>{App.state.currentFrame=frame;frames.push({frame,sourceOnly:options?.sourceOnly===true});return true;};
  App.loadFrame=async frame=>{frames.push({frame,sourceOnly:false});return true;};
  f.context.setTimeout=(fn,delay)=>{if(delay===0)deferred.push(fn);return 1;};
  assert.equal(await App.selectVideo('a','C:/a.mp4'),true);
  assert.deepEqual(frames,[{frame:0,sourceOnly:true}]);
  assert.equal(WorkspaceProject.canPreviewModels(),true);
  assert.equal(App.state.modelKey,'');
  assert.equal(f.doc.people[0].model,'身份C');
  assert.equal(deferred.length,1);
  deferred.shift()();
  assert.deepEqual(frames,[{frame:0,sourceOnly:true},{frame:0,sourceOnly:false}]);
  App.state.modelKey='身份C';App.state.loadedModel='身份C';
  await App.selectVideo('b','C:/b.mp4');
  assert.equal(App.state.modelKey,'');
  assert.equal(App.state.loadedModel,null);
  assert.equal(WorkspaceProject.canPreviewModels(),false);
});

test('switching models preserves the current preview until the new model frame',async()=>{
  const frames=[], feedback=[], person={id:'p',refs:['0_0'],model:'身份C'};
  let finishModel, finishFrame, previewStarted;
  const started=new Promise(resolve=>previewStarted=resolve);
  const app={state:{models:[{id:'new',name:'New model',format:'dfm'}],modelKey:'身份C',loadedModel:'身份C',
    selectedModels:{身份C:true},currentFrame:17,totalFrames:40,videoPath:'clip.mp4',playbackMode:'source'},
    refreshSidebarModel(){},renderFaceSection(){},stopPlayback(){},setStatus(){},
    async loadFrame(frame,options){
      frames.push([frame,person.model,this.state.modelKey,options.modelLoading]);
      await new Promise(resolve=>{finishFrame=resolve;previewStarted();});
    }};
  const context={App:app,WorkspaceProject:{active:()=>true,_modelSession:1},
    MergeIdentity:{people:()=>[person],assignModel(key,model){assert.equal(key,'0_0');person.model=model;return true;}},
    API:{loadModel:()=>new Promise(resolve=>finishModel=resolve)},
    MediaLoading:{mount:()=>require('../ui/js/media-loading.js').create(state=>feedback.push(state))},
    localStorage:{getItem:()=>null,setItem(){}},
    document:{addEventListener(){},getElementById(){return null;},querySelector(){return null;}}};
  context.window=context;
  vm.runInContext(fs.readFileSync(require.resolve('../ui/js/media-controls.js'),'utf8'),vm.createContext(context));
  const pending=app.selectModel('new');
  assert.deepEqual(feedback,[]);
  assert.deepEqual(frames,[]);
  finishModel({status:'loaded',predictor_ready:true});
  await started;
  assert.deepEqual(feedback,[]);
  assert.deepEqual(frames,[[17,'new','new',true]]);
  finishFrame();
  await pending;

  assert.deepEqual(Object.keys(app.state.selectedModels),['new']);
});

test('model trial previews the current frame without saving a binding or overriding protected frames',async()=>{
  const f=fixture();
  const {App,WorkspaceProject}=f.context;
  await App.selectVideo('a','C:/a.mp4');
  App.state.modelKey='dfm-model';
  f.doc.assets[0].originalRanges=[{start:0,end:0}];
  assert.equal(WorkspaceProject.trialModel(0),'');
  const result=await WorkspaceProject.preview(1);
  assert.equal(result.document.defaultModel,'dfm-model');
  assert.equal(result.document.clips[0].legacyPersonMode,'single');
  assert.equal(f.doc.defaultModel,undefined);
  assert.equal(f.doc.clips[0].legacyPersonMode,undefined);
  assert.equal(f.doc.people.length,0);
  assert.equal(f.requests.includes('/api/sequence/analysis'),false);
});

test('toolbar and timeline repair entries open the same selected source range',async()=>{
  const events={}, handlers={}, selected={start:10,end:24,assetId:'b',sequenceStart:40};
  let active='a';
  const context={
    document:{addEventListener:(event,fn)=>{events[event]=fn;},
      getElementById:id=>({addEventListener:(event,fn)=>{handlers[id]=fn;}})},
    CutEditor:{selectedRange:()=>selected,currentAsset:()=>({id:active})},
    App:{seekFrame:async frame=>{assert.equal(frame,40);active='b';},setStatus(){}},
    Timeline:{_showContextMenu(x,y,items){return items[0].action();}}
  };
  context.window=context;
  vm.runInContext(fs.readFileSync(require.resolve('../ui/js/analysis-ui.js'),'utf8'),vm.createContext(context));
  const ui=context.MergeAnalysis,opened=[];
  ui.open=async (anchor,range)=>{opened.push(range);return true;};
  events.DOMContentLoaded();
  await handlers['cut-repair']();
  await handlers['track-faces']({preventDefault(){},clientX:0,clientY:0});
  assert.deepEqual(opened,[selected,selected]);
  const actions=[];
  ui.controls=()=>{};
  ui.action=async name=>{actions.push(name);ui.job={status:'complete'};return true;};
  await ui.toggleAutoRepair(true);
  assert.deepEqual(actions,['analyze','continuity']);
});

test('switching the sidebar model updates the sole binding before requesting the current frame',async()=>{
  const frames=[], person={id:'p',refs:['0_0'],model:'身份C'};
  const app={state:{models:[{id:'new',name:'New model',format:'dfm'}],modelKey:'身份C',loadedModel:'身份C',
    selectedModels:{身份C:true},currentFrame:17,totalFrames:40,videoPath:'clip.mp4',playbackMode:'merge'},
    refreshSidebarModel(){},renderFaceSection(){},stopPlayback(){},setStatus(){},
    async loadFrame(frame){frames.push([frame,person.model,this.state.modelKey]);}};
  const context={App:app,WorkspaceProject:{active:()=>true,_modelSession:1},
    MergeIdentity:{people:()=>[person],assignModel(key,model){assert.equal(key,'0_0');person.model=model;return true;}},
    API:{loadModel:async()=>({status:'loaded',predictor_ready:true})},
    localStorage:{getItem:()=>null,setItem(){}},
    document:{addEventListener(){},getElementById(){return null;},querySelector(){return null;}}};
  context.window=context;
  vm.runInContext(fs.readFileSync(require.resolve('../ui/js/media-controls.js'),'utf8'),vm.createContext(context));
  await app.selectModel('new');
  assert.deepEqual(frames,[[17,'new','new']]);
  assert.deepEqual(Object.keys(app.state.selectedModels),['new']);
});
