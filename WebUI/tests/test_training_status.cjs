const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'../../assets/monitor-ui.js'),'utf8');
const nodes=new Map();
const node=id=>{if(!nodes.has(id))nodes.set(id,{classList:{remove(){}},disabled:false,setAttribute(){},removeAttribute(){}});return nodes.get(id);};
let status='',preview='',closed=0,connected=0;
let reply={running:false,available:true,model:'Example_SAEHD'};
let answer=false,requests=[],messages=[],forceReply={ok:true,message:'stopped'};
const context=vm.createContext({window:{AppShell:{setTitle(){}}},AppShell:{setTitle(){}},document:{getElementById:node,hidden:false},
  fetch:async(url,options)=>{if(options){requests.push({url,options});if(forceReply.ok)reply={running:false,available:true,process_present:false};return {ok:true,json:async()=>forceReply};}return {ok:true,json:async()=>reply};},
  confirm:()=>answer,addLog:(message,error)=>messages.push({message,error}),setInterval(){},clearTimeout(){},
  _bootPreviewTimer:null,setConnectionStatus:s=>status=s,setPreviewLoading:(busy,s)=>{assert.equal(busy,false);preview=s;},
  initMonitorRuntime:async()=>{},connect:()=>connected++});
vm.runInContext(source.slice(0,source.indexOf('async function initMonitorRuntime()')),context);
vm.runInContext(source.slice(source.indexOf('function setConnectionStatus('),source.indexOf('function setBottomPane(')),context);
(async()=>{
  context.trainingEvents={close(){closed++;}};
  await context.refreshTrainingStatus(false);
  assert.equal(node('runtime-label').textContent,'未启动');assert.equal(preview,'训练未启动');assert.equal(closed,1);
  for(const label of ['未连接','连接中','已连接','训练中']){
    context.setConnectionStatus(label);
    assert.equal(node('runtime-label').textContent,'未启动','connection callbacks cannot overwrite stopped training');
  }
  assert.equal(node('btn-save').disabled,true);assert.equal(node('btn-start-training').disabled,false);
  assert.match(node('btn-start-training').title,/Example_SAEHD/);
  reply={running:true,available:true,model:'Example_SAEHD'};
  await context.refreshTrainingStatus(true);
  assert.equal(connected,1);assert.equal(node('btn-start-training').disabled,true);
  context.trainingState='starting';context.trainingEvents=null;
  await context.refreshTrainingStatus(true);
  assert.equal(connected,2,'quick resume must connect after the starting state');
  for(const label of ['未连接','连接中']){
    context.setConnectionStatus(label);
    assert.equal(node('runtime-label').textContent,'训练中 · 预览暂不可用');
  }
  reply={running:false,available:true,process_present:true,pid:77,process_started_at:123.5,model:'Example_SAEHD'};
  await context.refreshTrainingStatus(false);
  assert.equal(node('btn-force-stop').disabled,false,'lingering trainer can be stopped');
  assert.equal(node('btn-start-training').disabled,true);
  await context.forceStopTraining();assert.equal(requests.length,0,'cancel does not submit');
  answer=true;forceReply={ok:false,message:'partial failure'};
  await context.forceStopTraining();
  assert.equal(messages.at(-1).error,true);assert.equal(node('btn-force-stop').disabled,false);
  forceReply={ok:true,message:'stopped'};
  await context.forceStopTraining();
  assert.equal(requests.at(-1).url,'/api/training/force-stop');
  assert.deepEqual(JSON.parse(requests.at(-1).options.body),{pid:77,started_at:123.5});
  assert.equal(node('btn-force-stop').disabled,true);assert.equal(node('btn-start-training').disabled,false);
  assert.equal(node('runtime-label').textContent,'未启动');
  console.log('Training status: stopped feedback, stream restore, force-stop confirmation/identity/failure/recovery passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
