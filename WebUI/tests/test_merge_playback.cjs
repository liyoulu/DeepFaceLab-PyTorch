const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync('MergeStudio/ui/js/app.js','utf8').split("  document.addEventListener('DOMContentLoaded'")[0]+'})();';
const nodes=new Map(),draws=[],calls=[];let pendingAnalyze,releaseSwap,holdSwap=false;
const get=id=>{if(!nodes.has(id))nodes.set(id,{id,value:0,textContent:'',style:{},classList:{toggle(){}},setAttribute(){},src:'',readyState:4,currentTime:0,paused:true,pause(){this.paused=true;},play(){this.paused=false;return Promise.resolve();}});return nodes.get(id);};
class Img{constructor(){this.naturalWidth=100;this.naturalHeight=100;}set src(value){this.url=value;if(holdSwap&&value.startsWith('/swap'))releaseSwap=()=>this.onload();else queueMicrotask(()=>this.onload());}}
const preview={stopPlayback(){},refit(){},hideDebugGrid(){},showDebugGrid(){},_drawImage(canvas,img){draws.push({canvas,url:img.url});},canvasOriginal:'original',canvasDetection:'detection',canvasSwapped:'swapped',showPlayback(){},setVideoSrc(url){get('video-original').src=url;},bufferedAhead(){return 0;}};
let slowStarts=0;
const context=vm.createContext({window:{},innerWidth:1280,document:{getElementById:get},Image:Img,URL:{createObjectURL:()=>'/original',revokeObjectURL(){}},localStorage:{setItem(){}},Preview:preview,
 API:{getFrame:async(...args)=>{calls.push(args);return {ok:true,blob:async()=>({})};},analyzeFrame:()=>pendingAnalyze?pendingAnalyze:Promise.resolve({face_count:0,faces:[]})},
 Heat:{playing:false,inHeat(){throw Error('implicit cache routing must not run');},startSlow(){slowStarts++;}},
 Timeline:{_syncScroll(){},updatePlayhead(){}},setInterval:()=>1,clearInterval(){},setTimeout,clearTimeout,console});
vm.runInContext(source,context);const app=context.window.App;context.App=app;Object.assign(app.state,{videoPath:'clip.mp4',totalFrames:10,fps:30,loadedModel:'model.dfm'});
Object.assign(app,{setStatus(){},setPanelLoading(){},renderFaceSection(){},_saveState(){},updateTimecode(){},_setPlayButtonIcon(){}});
const tick=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{
 app.state.playbackMode='source';assert.equal(await app.loadFrame(3),true);assert.equal(calls.at(-1)[3],true);assert.equal(draws.length,3);
 draws.length=0;app.state.playbackMode='merge';let resolveAnalyze;pendingAnalyze=new Promise(resolve=>resolveAnalyze=resolve);holdSwap=true;
 let done=false;const render=app.loadFrame(4).then(v=>{done=true;return v;});await tick();assert.equal(draws.length,0);assert.equal(done,false);
 resolveAnalyze({face_count:1,faces:[],detection_url:'/detection',swapped_url:'/swap'});await tick();assert.equal(done,false);assert.equal(draws.length,0);
 releaseSwap();assert.equal(await render,true);assert.equal(draws.length,3);assert.equal(draws[2].url.startsWith('/swap'),true);
 // A superseded merge result cannot paint over the selected source frame.
 draws.length=0;holdSwap=false;pendingAnalyze=new Promise(resolve=>resolveAnalyze=resolve);const old=app.loadFrame(5);await tick();
 app.state.playbackMode='source';await app.loadFrame(6);resolveAnalyze({face_count:0,faces:[]});assert.equal(await old,false);assert.equal(draws.length,3);
 app.state.playbackMode='merge';app.togglePlay();assert.equal(slowStarts,1);
 app.state.playbackMode='source';app.togglePlay();assert.equal(slowStarts,1);assert.equal(get('video-original').paused,false);assert.ok(app._playInterval);app.stopPlayback();
 // Repeated/reordered sources use source frames for decoding, retaining sequence coordinates for the playhead and identity policy.
 context.CutEditor=context.window.CutEditor={sourceFrame:n=>n+20,isOriginal:()=>false,playbackFrame:()=>({frame:5,seek:true})};
 app.state.currentFrame=2;await app.loadFrame(3);assert.equal(calls.at(-1)[0],23);assert.equal(app.state.currentFrame,2);
 assert.equal(get('frame-info').textContent,'成片 3 · 素材 23');
 app._syncSourcePlayback(1);assert.equal(app.state.currentFrame,5);assert.equal(get('video-original').currentTime,25/30);
 delete context.window.CutEditor;delete context.CutEditor;
 // Verify the real API's existing original-frame escape hatch (no read-ahead cache).
 let requested;const apiCtx=vm.createContext({window:{},fetch:async url=>{requested=url;return {};}});vm.runInContext(fs.readFileSync('MergeStudio/ui/js/api.js','utf8'),apiCtx);
 await apiCtx.window.API.getFrame(3,85,'clip.mp4',true);assert.match(requested,/src=original/);
 let timers=[],resolves=[],frames=[];
 const slowApp={state:{currentFrame:0,totalFrames:3,mergePlayRate:4},_setPlayButtonIcon(){},seekFrame(n){this.state.currentFrame=n;},
   loadFrame(n){frames.push(n);return new Promise(resolve=>resolves.push(resolve));}};
 const heatCtx=vm.createContext({window:{},App:slowApp,fetch:()=>Promise.resolve({}),setTimeout(fn){timers.push(fn);return timers.length;},clearTimeout(){},Date,document:{}});
 vm.runInContext(fs.readFileSync('MergeStudio/ui/js/heat.js','utf8'),heatCtx);const heat=heatCtx.Heat;
 heat.startSlow();assert.deepEqual(frames,[0]);await tick();assert.equal(timers.length,0);
 resolves.shift()(true);await tick();assert.equal(timers.length,1);timers.shift()();assert.deepEqual(frames,[0,1]);
 heat.stopSlow();resolves.shift()(true);await tick();assert.equal(timers.length,0);
 console.log('Sequential merge: waits for the actual first frame, no overlap, pause prevents further advancement');
 console.log('Playback: source bypass, explicit routing, decode completion, atomic frame pair, stale result isolation and source-only request passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
