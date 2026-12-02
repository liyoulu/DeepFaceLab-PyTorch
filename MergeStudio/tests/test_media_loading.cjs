const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const {create,readyFrame}=require('../ui/js/media-loading.js');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
class Video extends EventTarget {
  constructor(){super();this.readyState=0;this.currentTime=0;this.seeking=false;this.error=null;}
  emit(name){this.dispatchEvent(new Event(name));}
}
test('editor boot hides incomplete layout, retries once, and shows the button only on failure',()=>{
  const html=fs.readFileSync('MergeStudio/ui/index.html','utf8');
  const startup=[...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].find(match=>match[1].includes('merge-booting'))[1];
  const boot=(previous={},ready=false)=>{
    const classes=new Set(), handlers=new Map(), nodes=new Map();
    let reloads=0, timeout;
    const history={state:previous,replaceState(state){this.state=state;}};
    const document={
      documentElement:{classList:{add:value=>classes.add(value),remove:value=>classes.delete(value)}},
      addEventListener(){},
      querySelector:()=>ready?{}:null,
      getElementById(id){
        if(!nodes.has(id))nodes.set(id,{hidden:true,textContent:''});
        return nodes.get(id);
      },
    };
    const window={addEventListener:(event,fn)=>handlers.set(event,fn),
      App:ready?{_initError:null}:undefined,Preview:ready?{canvasSwapped:{}}:undefined};
    vm.runInNewContext(startup,{window,document,history,location:{reload(){reloads++;}},
      setTimeout(fn,delay){if(delay===15000)timeout=fn;return 1;},clearTimeout(){}});
    return {classes,history,load:handlers.get('load'),timeout,button:document.getElementById('merge-boot-retry'),get reloads(){return reloads;}};
  };
  const first=boot();
  assert.equal(first.classes.has('merge-booting'),true);
  assert.equal(first.button.hidden,true);
  first.timeout();
  assert.equal(first.reloads,1);
  assert.equal(first.history.state.mergeBootRetried,true);
  const failed=boot(first.history.state);
  failed.load();
  assert.equal(failed.reloads,0);
  assert.equal(failed.classes.has('merge-boot-failed'),true);
  assert.equal(failed.button.hidden,false);
  failed.button.onclick();
  assert.equal(failed.reloads,1);
  assert.equal(failed.history.state.mergeBootRetried,undefined);
  const recovered=boot(first.history.state,true);
  recovered.load();
  assert.equal(recovered.classes.has('merge-booting'),false);
  assert.equal(recovered.history.state.mergeBootRetried,undefined);
});

test('feedback is immediate, reports real progress, and an older completion cannot hide a newer operation',()=>{
  let state;const feedback=create(next=>state=next),first=feedback.begin({label:'读取信息'});
  assert.equal(state.label,'读取信息');const second=feedback.begin({label:'上传',progress:0});
  feedback.update(second,{progress:.43});assert.equal(state.progress,.43);
  feedback.end(first);assert.equal(state.label,'上传');feedback.end(second);assert.equal(state,null);
  feedback.update(first,{label:'过期请求'});assert.equal(state,null);
});
test('upload feedback remains until the nested first-frame operation completes',()=>{
  let state;const feedback=create(next=>state=next),upload=feedback.begin({label:'上传'}),frame=feedback.begin({label:'首帧'});
  feedback.end(upload);assert.equal(state.label,'首帧');feedback.end(frame);assert.equal(state,null);
});
test('metadata alone does not finish loading; the requested frame must be decoded and seeked',async()=>{
  const video=new Video();let done=false;const pending=readyFrame(video,2).then(()=>done=true);
  video.readyState=1;video.emit('loadedmetadata');assert.equal(video.currentTime,2);await tick();assert.equal(done,false);
  video.readyState=2;video.seeking=true;video.emit('loadeddata');await tick();assert.equal(done,false);
  video.seeking=false;video.emit('seeked');await pending;assert.equal(done,true);
});
test('switching sources cancels pending frame waits and media errors remain recoverable',async()=>{
  const video=new Video(),abort=new AbortController(),pending=readyFrame(video,0,abort.signal);
  abort.abort();await assert.rejects(pending,{name:'AbortError'});
  const failed=readyFrame(video,0);video.emit('error');await assert.rejects(failed,/无法播放/);
  video.readyState=2;await readyFrame(video,0);
});
test('already aborted requests do not leave listeners or timeout work running',async()=>{
  const video=new Video(),abort=new AbortController();abort.abort();await assert.rejects(readyFrame(video,0,abort.signal),{name:'AbortError'});
});
test('legacy selection keeps visible loading through actual first-frame rendering and clears it on failure',async()=>{
  const nodes=new Map(),get=id=>{if(!nodes.has(id))nodes.set(id,{value:0,textContent:'',classList:{add(){}},removeAttribute(){},load(){}});return nodes.get(id);};
  const painted=[],ended=[];let frameResolve,selectResolve;
  const context=vm.createContext({window:{},document:{getElementById:get},API:{selectVideo:()=>new Promise(resolve=>selectResolve=resolve)},
    CutEditor:{loadVideo(){}},Timeline:{updateZoom(){},updatePlayhead(){},_syncScroll(){}},localStorage:{},console});
  const source=fs.readFileSync('MergeStudio/ui/js/app.js','utf8').split("  document.addEventListener('DOMContentLoaded'")[0]+'})();';vm.runInContext(source,context);
  const app=context.App=context.window.App;Object.assign(app,{stopPlayback(){},beginMediaLoad(label){painted.push(label);return 1;},updateMediaLoad(token,state){painted.push(state.label);},endMediaLoad(token){ended.push(token);},setStatus(){},renderVideoList(){},renderFaceSection(){},updateTimecode(){},_startCachePoll(){},loadFrame(){return new Promise(resolve=>frameResolve=resolve);}});
  const pending=app.selectVideo('A.mp4','A.mp4');assert.equal(painted[0],'正在载入视频…');assert.equal(ended.length,0);
  selectResolve({status:'ok',total_frames:120,fps:30});await tick();assert.equal(painted.at(-1),'正在生成首帧…');assert.equal(ended.length,0);
  frameResolve(true);await pending;assert.equal(ended.length,1);
  context.API.selectVideo=async()=>{throw Error('missing');};await app.selectVideo('missing.mp4','missing.mp4');assert.equal(ended.length,2);
});
test('current workspace exposes only ripple handles, without a second shared-boundary editor',()=>{
  const {Model}=require('../ui/js/cut-sequence.js');
  const m=new Model('source.mp4',90,30);m.split(30);m.split(60);const [left,selected,right]=m.doc.clips.map(c=>({...c}));
  m.trim(selected.id,'start',40);
  assert.deepEqual(m.doc.clips[0],left);assert.deepEqual(m.doc.clips[2],right);
  assert.equal(m.total,80);assert.equal(m.sourceFrame(30),40);assert.equal(m.sourceFrame(50),60);
});

test('continuous playback inherits panel count, orientation and split ratio',()=>{
  function node(){
    const classes=new Set();
    return {style:{},classList:{
      contains:name=>classes.has(name),add:name=>classes.add(name),remove:name=>classes.delete(name),
      toggle(name,on){if(on)classes.add(name);else classes.delete(name);}
    },addEventListener(){},setAttribute(){},insertBefore(child){child.parentElement=this;}};
  }
  const nodes=new Map();
  const get=id=>{if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);};
  const document={getElementById:get,addEventListener(){}};
  const window={};
  const sandbox={window,document,innerWidth:1600,localStorage:{getItem:key=>key==='ms_layout_ratio'?'65':null,setItem(){}}};
  const source=fs.readFileSync('MergeStudio/ui/js/app.js','utf8');
  vm.runInNewContext(source.split("  document.addEventListener('DOMContentLoaded'")[0]+'})();',sandbox);
  const layout=source.indexOf('// ── Draggable preview layout');
  vm.runInNewContext(source.slice(layout,source.indexOf('// ── Preview zoom',layout)),sandbox);
  vm.runInNewContext(fs.readFileSync('MergeStudio/ui/js/preview.js','utf8'),sandbox);
  sandbox.Preview=window.Preview;
  sandbox.MSLayoutApply=window.MSLayoutApply;
  window.Preview.init();
  window.Preview.refit=()=>{};
  const original=get('preview-original'), detection=get('preview-detection'), result=get('preview-swapped');
  const area=get('preview-area'), video=get('video-original');
  get('canvas-original').parentElement=original;
  get('canvas-detection').parentElement=detection;
  video.parentElement=original;
  video.pause=()=>{};
  const sizes=()=>[original,detection,result].map(({style})=>[style.width,style.height]);
  for(const twoColumns of [true,false]){
    for(const vertical of [true,false]){
      area.classList.toggle('layout-2col',twoColumns);
      area.classList.toggle('layout-vertical',vertical);
      window.App.setPlaybackMode('merge',false);
      const before=sizes();
      window.App.setPlaybackMode('source',false);
      window.Preview.showPlayback();
      assert.deepEqual(sizes(),before);
      assert.equal(area.classList.contains('layout-2col'),twoColumns);
      assert.equal(area.classList.contains('layout-vertical'),vertical);
      assert.equal(video.parentElement,twoColumns?detection:original);
      assert.equal(video.style.display,'block');
      assert.equal(get('sw-orient').disabled,false);
      window.Preview.stopPlayback();
      assert.equal(video.parentElement,original);
      assert.equal(area.classList.contains('is-native-playing'),false);
    }
  }
});

test('continuous playback inherits panel count, orientation and split ratio',()=>{
  function node(){
    const classes=new Set();
    return {style:{},classList:{
      contains:name=>classes.has(name),add:name=>classes.add(name),remove:name=>classes.delete(name),
      toggle(name,on){if(on)classes.add(name);else classes.delete(name);}
    },addEventListener(){},setAttribute(){},insertBefore(child){child.parentElement=this;}};
  }
  const nodes=new Map();
  const get=id=>{if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);};
  const document={getElementById:get,addEventListener(){}};
  const window={};
  const sandbox={window,document,innerWidth:1600,localStorage:{getItem:key=>key==='ms_layout_ratio'?'65':null,setItem(){}}};
  const source=fs.readFileSync('MergeStudio/ui/js/app.js','utf8');
  vm.runInNewContext(source.split("  document.addEventListener('DOMContentLoaded'")[0]+'})();',sandbox);
  const layout=source.indexOf('// ── Draggable preview layout');
  vm.runInNewContext(source.slice(layout,source.indexOf('// ── Preview zoom',layout)),sandbox);
  vm.runInNewContext(fs.readFileSync('MergeStudio/ui/js/preview.js','utf8'),sandbox);
  sandbox.Preview=window.Preview;
  sandbox.MSLayoutApply=window.MSLayoutApply;
  window.Preview.init();
  window.Preview.refit=()=>{};
  const original=get('preview-original'), detection=get('preview-detection'), result=get('preview-swapped');
  const area=get('preview-area'), video=get('video-original');
  get('canvas-original').parentElement=original;
  get('canvas-detection').parentElement=detection;
  video.parentElement=original;
  video.pause=()=>{};
  const sizes=()=>[original,detection,result].map(({style})=>[style.width,style.height]);
  for(const twoColumns of [true,false]){
    for(const vertical of [true,false]){
      area.classList.toggle('layout-2col',twoColumns);
      area.classList.toggle('layout-vertical',vertical);
      window.App.setPlaybackMode('merge',false);
      const before=sizes();
      window.App.setPlaybackMode('source',false);
      window.Preview.showPlayback();
      assert.deepEqual(sizes(),before);
      assert.equal(area.classList.contains('layout-2col'),twoColumns);
      assert.equal(area.classList.contains('layout-vertical'),vertical);
      assert.equal(video.parentElement,twoColumns?detection:original);
      assert.equal(video.style.display,'block');
      assert.equal(get('sw-orient').disabled,false);
      window.Preview.stopPlayback();
      assert.equal(video.parentElement,original);
      assert.equal(area.classList.contains('is-native-playing'),false);
    }
  }
});


test('manual seek shows the source on both sides and fades to the merge beneath the face spinner', async () => {
  const nodes = new Map();
  const get = id => {
    if (!nodes.has(id)) nodes.set(id, { setAttribute() {} });
    return nodes.get(id);
  };
  const draws = [], loading = [], timers = new Map();
  let completeMerge;
  const project = { active: () => true, canPreviewModels: () => true,
    preview: () => new Promise(resolve => { completeMerge = resolve; }) };
  const context = vm.createContext({
    window: { WorkspaceProject: project, crypto: { getRandomValues(bytes) { bytes.fill(42); return bytes; } } }, WorkspaceProject: project,
    Timeline: {},
    fetch: async url => {
      assert.match(url,/\/preview-progress\/2a2a2a2a-2a2a-4a2a-aa2a-2a2a2a2a2a2a$/);
      return {ok:true,json:async()=>({rects:[[30,40,80,100]]})};
    },
    document: { getElementById: get },
    Preview: { stopPlayback() {}, hideDebugGrid() {}, canvasOriginal: 'original',
      canvasDetection: 'left', canvasSwapped: 'right',
      _drawImage(canvas, image) { draws.push([canvas, image.src]); },
      showMergePlaceholder(image) { this._drawImage('right', image); },
      showMergeProgress(rect) { draws.push(['spinner', rect]); },
      fadeMergePlaceholder() { draws.push('fade'); } },
    API: { getFrame: async () => ({ blob: async () => ({}) }) },
    URL: { createObjectURL: () => 'source-frame', revokeObjectURL() {} },
    Image: class { set src(value) { this.value = value; this.onload(); } get src() { return this.value; } },
    setTimeout(fn, delay) { timers.set(delay, fn); return delay; },
    clearTimeout(id) { timers.delete(id); }
  });
  const source = fs.readFileSync('MergeStudio/ui/js/app.js', 'utf8').split("  document.addEventListener('DOMContentLoaded'")[0] + '})();';
  vm.runInContext(source, context);
  const app = context.window.App;
  app.state.videoPath = 'sample.mp4';
  Object.assign(app, { setPanelLoading(id, show) { loading.push([id, show]); },
    setStatus() {}, renderPrimaryPicks() {}, updateConfirmPrimary() {}, renderFaceSection() {}, _saveState() {} });
  app.state.totalFrames = 100;
  assert.equal(await app.seekFrame(0, false, {sourceOnly:true}), true);
  assert.deepEqual(draws.splice(0), [['original', 'source-frame'], ['left', 'source-frame'], ['right', 'source-frame']]);
  assert.equal(completeMerge, undefined);
  const rect = [30, 40, 80, 100];
  loading.length = 0;
  const pending = app.loadFrame(25);
  await tick();
  assert.deepEqual(draws, [['original', 'source-frame'], ['left', 'source-frame'], ['right', 'source-frame']]);
  assert.deepEqual(loading.slice(0, 3), [['loading-original', true], ['loading-detection', true], ['loading-swapped', true]]);
  assert.deepEqual(loading.slice(3, 6), [['loading-original', false], ['loading-detection', false], ['loading-swapped', false]]);
  await timers.get(180)();
  assert.deepEqual(draws.at(-1), ['spinner', rect]);
  completeMerge({ image: 'merged-frame', faces: [] });
  assert.equal(await pending, true);
  assert.deepEqual(draws.slice(-2), ['fade', ['right', 'merged-frame']]);
  assert.deepEqual(loading.at(-1), ['loading-swapped', false]);

  const commits = [];
  context.window.PreviewPeople = { enabled:true, commit(...args) { commits.push(args); } };
  project.canPreviewModels = () => false;
  project.preview = async (frame, inspect) => {
    assert.equal(frame, 26);
    assert.equal(inspect, true);
    return { image:'source-preview', faces:[{rect, face_idx:2}] };
  };
  assert.equal(await app.seekFrame(26), true);
  const [[frame, generation, image, faces, allowed]] = commits;
  assert.equal(frame, 26);
  assert.equal(generation, app._frameGen);
  assert.equal(image.src, 'source-frame');
  assert.equal(faces[0].key, '26_2');
  assert.equal(allowed, true);

  context.window.MSFaceFocus = {
    enabled: () => true,
    setFrame(frame) { draws.push(['focus', frame.sequenceFrame]); }
  };
  project.canPreviewModels = () => true;
  project.preview = (frame, inspect, progressId) => {
    assert.equal(frame, 27);
    assert.equal(inspect, false);
    assert.ok(progressId, 'keep source geometry for the final preview');
    return new Promise(resolve => { completeMerge = resolve; });
  };
  draws.length = 0;
  loading.length = 0;
  const focused = app.seekFrame(27);
  await tick();
  assert.deepEqual(draws, []);
  assert.deepEqual(loading.at(-1), ['loading-swapped', true]);
  assert.equal(timers.has(180), false);
  completeMerge({image:'focused-merge', faces:[{rect}]});
  assert.equal(await focused, true);
  assert.deepEqual(draws, [
    ['original', 'source-frame'],
    ['left', 'source-frame'],
    ['right', 'focused-merge'],
    ['focus', 27]
  ]);
  assert.deepEqual(loading.at(-1), ['loading-swapped', false]);
});

test('App confirms the detected trial face and exposes an actionable merge error',()=>{
  const nodes=new Map(), get=id=>{
    if(!nodes.has(id))nodes.set(id,{hidden:true,style:{},replaceChildren(){}});
    return nodes.get(id);
  };
  const bindings=[],frames=[];
  const context=vm.createContext({document:{getElementById:get},clearTimeout,
    WorkspaceProject:{trialModel:()=> 'test-model'},
    MergeIdentity:{addReference(key,face,person){bindings.push([key,person.model]);return true;}}});
  context.window=context;
  const source=fs.readFileSync('MergeStudio/ui/js/app.js','utf8').split("  document.addEventListener('DOMContentLoaded'")[0]+'})();';
  vm.runInContext(source,context);
  const app=context.App;
  app.ConfirmPrimary=require('../ui/js/confirm-primary.js');
  app.PreviewFeedback=require('../ui/js/preview-feedback.js');
  Object.assign(app,{setStatus(){},renderFaceSection(){},loadFrame(frame){frames.push(frame);}});
  Object.assign(app.state,{videoPath:'sample.mp4',currentFrame:4,modelKey:'test-model',
    currentFaces:[{key:'4_0',frameIdx:4,face:{rect:[1,1,5,5]}}]});
  app._currentFaceSource='sample.mp4';
  app.updateConfirmPrimary();
  assert.equal(get('confirm-primary').hidden,false);
  assert.equal(get('confirm-primary-ok').disabled,false);
  app.confirmPrimary();
  assert.deepEqual(bindings,[['4_0','test-model']]);
  assert.deepEqual(frames,[4]);
  let retries=0;
  app.showSwappedError('model failed',()=>{retries++;});
  assert.equal(get('swapped-error').hidden,false);
  assert.equal(get('swapped-error-text').textContent,'model failed');
  get('swapped-error-retry').onclick();
  assert.equal(retries,1);
  assert.equal(get('swapped-error').hidden,true);
});
