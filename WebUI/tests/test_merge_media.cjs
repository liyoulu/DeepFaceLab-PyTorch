const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../../MergeStudio/ui/js/media-controls.js'),'utf8');
const events={},nodes={'video-import-input':{files:[],value:''},'video-drop-hint':{hidden:true}};
const calls=[],loaded=[];
const app={state:{models:[],videos:[],selectedModels:{}},setStatus(){}};
const context=vm.createContext({window:{addEventListener(){}},setInterval(){},App:app,SelectMenu:{},document:{getElementById:id=>nodes[id],addEventListener:(name,fn)=>events[name]=fn},
  MediaLoading:{mount:()=>({begin:()=>1,update(){},end(){}}),upload:async(file,onProgress)=>{onProgress(.5);onProgress(1);const options={method:'POST',body:file},url='/api/videos/import?name='+encodeURIComponent(file.name);calls.push({url,options});return {path:'F:/imports/clip.mp4',name:'clip.mp4'};}},
  fetch:async(url,options)=>{calls.push({url,options});return {ok:true,json:async()=>options?{path:'F:/imports/clip.mp4',name:'clip.mp4'}:{models:[],videos:[]}};}});
vm.runInContext(source,context);
const realImport=app.importVideoFiles;
app.renderModelList=()=>{};app.renderVideoList=()=>{};app.selectVideo=async(name,file)=>loaded.push({name,file});
(async()=>{
  const files=[{name:'clip.mp4'}];
  await realImport.call(app,files);
  assert.equal(calls[0].options.body,files[0]);assert.match(calls[0].url,/videos\/import\?name=clip.mp4/);
  assert.equal(loaded[0].file,'F:/imports/clip.mp4');
  const count=calls.length;await realImport.call(app,[{name:'wrong.exe'}]);assert.equal(calls.length,count);
  let dropped;app.importVideoFiles=files=>{dropped=files;};app.initDragDrop();
  let prevented=false;events.dragover({dataTransfer:{types:['Files']},preventDefault(){prevented=true;}});
  assert.equal(nodes['video-drop-hint'].hidden,false);assert.equal(prevented,true);
  events.drop({dataTransfer:{files},preventDefault(){}});
  assert.equal(nodes['video-drop-hint'].hidden,true);assert.equal(dropped[0],files[0]);
  console.log('Merge media: real import request, video load, invalid extension, drop feedback and file forwarding passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
