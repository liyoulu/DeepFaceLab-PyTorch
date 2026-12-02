const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
let calls=[],errors=[],advanced=0,ranges=[{start:0,end:9},{start:20,end:29}];
const app={state:{config:{},videoPath:'fixture.mp4',loadedModel:'fixture'},setStatus:s=>errors.push(s)};
const context=vm.createContext({window:{App:app,API:{inspectExport:async()=>({total_frames:40}),getExportFeatures:async()=>({original_segments:true}),startExport:async settings=>{calls.push(settings);return {status:'started'};}}},
  CutEditor:{reconcileTotal(){},exportRanges:()=>{if(!ranges.length)throw Error('no ranges');return ranges;}},
  document:{addEventListener(){},getElementById:()=>null},console});
vm.runInContext(fs.readFileSync('MergeStudio/ui/js/export-flow.js','utf8'),context);
let flow=context.window.ExportFlow;
Object.assign(flow,{advance(){advanced++;},_stopPolling(){},_resetProgressUI(){},_pollProgress(){},_setStatusText:s=>errors.push(s)});
(async()=>{
  flow.startExport();await new Promise(resolve=>setImmediate(resolve));
  assert.equal(calls.length,1);assert.deepEqual(calls[0].cut_segments,ranges);
  ranges=[{start:0,end:9,mode:'original'},{start:20,end:29}];flow._starting=false;flow.startExport();await new Promise(resolve=>setImmediate(resolve));
  assert.equal(calls.at(-1).cut_segments[0].mode,'original','processing mode must reach the export API');
  context.window.API.getExportFeatures=async()=>({});flow.startExport();await new Promise(resolve=>setImmediate(resolve));
  assert.equal(calls.length,2,'old backend must not silently drop original protection');
  assert.match(errors.at(-1),/重启换脸服务/);
  ranges=[];advanced=0;flow.startExport();
  assert.equal(calls.length,2);assert.equal(advanced,0);assert.equal(flow._starting,false);assert.equal(errors.at(-1),'no ranges');
  ranges=[{start:0,end:9}];app.state.faceDatabase={'30_0':{label:'Reference'}};app.state.selectedModels={fixture:true};
  let prepared=0;
  context.document.getElementById=id=>id==='export-scope'?{value:'selected'}:null;
  context.window.API.computeEmbeddings=async()=>{prepared++;return {embeddings:{'30_0':[1,0,0]},clusters:{}};};
  const identity=await flow._prepareIdentity(ranges);
  assert.equal(prepared,1);assert.equal(identity.face_model_map['30_0'],'fixture');assert.equal(identity.default_model,'');
  await flow._prepareIdentity([{start:0,end:9,mode:'original'}]);
  assert.equal(prepared,1,'original-only exports must not prepare identities');
  app.state.modelKey='fixture-catalogue-id';
  assert.equal((await flow._prepareIdentity(ranges)).face_model_map['30_0'],'fixture-catalogue-id');
  context.window.API.computeEmbeddings=async()=>({embeddings:{}});
  await assert.rejects(flow._prepareIdentity(ranges),/参考已失效/);
  // The current workspace submits the ordered document, including repeated sources.
  ranges=[{start:20,end:29,mode:'original'},{start:0,end:9,mode:'original'},{start:20,end:29,mode:'original'}];
  const document={schemaVersion:3,clips:ranges.map((r,i)=>({id:String(i),sourceIn:r.start,sourceOut:r.end+1}))};
  let token=1;
  context.CutEditor.revisionToken=()=>token;
  context.CutEditor.exportDocument=async()=>document;
  context.window.API.getExportFeatures=async()=>({sequence_documents:true,project_schema:3});
  await flow.startExport();assert.equal(calls.length,3);assert.deepEqual(calls.at(-1).sequence_document.clips,document.clips);
  context.CutEditor.exportDocument=async()=>{token++;return document;};
  await flow.startExport();assert.equal(calls.length,3,'an edited sequence cannot race export preparation');assert.match(errors.at(-1),/剪辑在准备期间已改变/);
  context.window.API.getExportFeatures=async()=>({original_segments:true,edit_version:2});
  await flow.startExport();assert.equal(calls.length,3,'an old backend cannot fall back to unioning sequence ranges');assert.match(errors.at(-1),/连续主线导出/);
  ranges=[{start:0,end:9}];document.peoplePolicyVersion=1;document.assets=[{identityPlan:{jobId:'job'}}];document.automaticIdentity=true;
  context.CutEditor.exportDocument=async()=>document;flow._prepareIdentity=async()=>({face_db:{},face_model_map:{}});
  context.window.API.getExportFeatures=async()=>({sequence_documents:true,project_schema:3,people_policy:2});
  await flow.startExport();assert.equal(calls.length,3,'saved automatic decisions cannot silently run through an older backend');assert.match(errors.at(-1),/自动人物处理/);
  console.log('Cut export: retained ranges reach the actual request; empty edit never submits or advances');
})().catch(e=>{console.error(e);process.exitCode=1;});
