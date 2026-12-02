/* View-only monitor enhancements and read-only training output. */
var monitorRuntime = {mode:'unknown', capabilities:{preview:false,save:false,quit:false,edit:false,trash:false}};
var quitPending=false, terminalTimer=null, trainingState='unknown', trainingEvents=null, trainingStatusBusy=false, trainingStreamConnected=false, trainingRetryTimer=null;
var trainingTarget=null, trainingStopBusy=false;
var _runtimeProbeAt=0;
// 连接状态圆点已从工具栏移除；保留一个空安全函数，旧页面/旧调用不会报错。
function setDotLive(live){
  var dot=document.getElementById('dot');
  if(!dot||!dot.classList)return;
  dot.classList.toggle('live',!!live);
}   // 启动中探测 /api/runtime 的节流时间戳
async function refreshTrainingStatus(reconnect) {
  if(trainingStatusBusy)return;trainingStatusBusy=true;
  try {
    var r=await fetch('/api/training/resume');
    if(!r.ok)return;
    var data=await r.json();if(data.demo||typeof data.running!=='boolean')return;
    trainingTarget=data.process_present&&Number.isInteger(data.pid)&&Number.isFinite(data.process_started_at)?{pid:data.pid,started_at:data.process_started_at,model:data.model||''}:null;
    var stopButton=document.getElementById('btn-force-stop');
    stopButton.disabled=trainingStopBusy||!trainingTarget;
    stopButton.title=trainingTarget?'强制中止训练 · 不保存进度 · '+trainingTarget.model:'没有可中止的训练进程';
    var before=trainingState;
    // 进程已在跑、但 6789 还没开始服务（正在加载模型与样本）→ 单独的“启动中”，
    // 否则这段时间会被当成“未启动”，看起来像压根没起来。
    // 计算训练进程已跑多久：加载阶段正常是 3–5 分钟，
    // 超过 8 分钟还连不上 6789，那不是“启动中”，而是看板端口没了。
    var _ageMin=(Number.isFinite(data.process_started_at)&&data.process_started_at>0)
      ?(Date.now()/1000-data.process_started_at)/60:0;
    var starting=data.state==='starting'||(!!data.running&&monitorRuntime.mode!=='proxy'&&_ageMin<8);
    var unreachable=!!data.running&&!starting&&monitorRuntime.mode!=='proxy';
    if(quitPending){
      // 已经点了退出：进程还在就是“退出中”，不能被 running 覆盖回去
      trainingState=data.running?(data.state==='starting'?'starting':'stopping'):'exited';
    }else{
      trainingState=starting?'starting'
        :(unreachable?'unreachable':(data.state||(data.running?'running':'stopped')));
    }
    if(window.AppShell&&data.model)AppShell.setTitle(data.model);
    var button=document.getElementById('btn-start-training');
    button.disabled=trainingStopBusy||data.running||data.process_present||!data.available;
    button.title=(data.running?'训练中 · ':data.process_present?'旧训练进程尚未退出 · ':'继续上次训练 · ')+(data.model||data.reason||'无可用模型');
    if(data.running)ensureTerminalTimer();
    if(!data.running){
      monitorRuntime.capabilities={preview:false,save:false,quit:false,edit:false,trash:false};
      if(trainingEvents){trainingEvents.close();trainingEvents=null;}
      trainingStreamConnected=false;clearTimeout(trainingRetryTimer);trainingRetryTimer=null;
      clearTimeout(_bootPreviewTimer);_bootPreviewTimer=null;
      // 退出训练是"保存完再退出"，退出后别再说"未启动"，否则像没保存上
      var _exited=(trainingState==='exited');
      setDotLive(false);
      setConnectionStatus(_exited?'已退出':'未启动');
      setPreviewLoading(false,_exited?'训练已退出 · 权重已保存':'训练未启动');
      // 训练没了就不会再有预览推回来：把"等待中"的转圈和提示一起收掉，
      // 否则按钮会一直转到看门狗超时才停（看起来像卡死）。
      abortPreviewWait();
      ['btn-save','btn-quit','btn-refresh','btn-auto-refresh','btn-trash','btn-trash-refresh'].forEach(id=>document.getElementById(id).disabled=true);
    }else if(trainingState==='stopping'){
      setPreviewLoading(false,'正在保存并退出 · 进度见终端上方的进度条…');
      setTerminalEmptyHint('正在保存并退出 · 进度见终端上方的进度条…');
    }else if(starting){
      setPreviewLoading(true,'训练启动中 · 正在加载模型与样本（约 3–5 分钟）…');
      setTerminalEmptyHint('训练启动中 · 正在加载模型与样本（约 3–5 分钟）…');
      // 6789 一旦开始服务就自动接上，不让用户手动刷新
      try{
        if(Date.now()-(_runtimeProbeAt||0)>4000){
          _runtimeProbeAt=Date.now();
          var _rt=await (await fetch('/api/runtime')).json();
          if(_rt&&(_rt.mode==='proxy'||_rt.mode==='legacy')){location.reload();return;}
        }
      }catch(_){}
    }else if(reconnect&&(before==='stopped'||!trainingEvents)){
      await initMonitorRuntime();connect();
    }
    setConnectionStatus('');
  }catch(_){}finally{trainingStatusBusy=false;}
}
async function quickStartTraining(){
  var button=document.getElementById('btn-start-training');button.disabled=true;
  trainingState='starting';
  setConnectionStatus('正在启动训练…');
  try{
    var response=await fetch('/api/training/resume',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
    var data=await response.json();if(!response.ok)throw new Error(data.error||'启动失败');
    await refreshTrainingStatus(true);
  }catch(error){trainingState='stopped';setConnectionStatus('');addLog(error.message,true);button.disabled=false;}
}
async function forceStopTraining(){
  if(trainingStopBusy||!trainingTarget)return;
  var target={...trainingTarget};
  if(!confirm('强制中止 '+target.model+' 的训练及其子进程？\n不会保存尚未保存的训练进度。此操作无法撤销。'))return;
  trainingStopBusy=true;
  var button=document.getElementById('btn-force-stop');button.disabled=true;button.setAttribute('aria-busy','true');
  document.getElementById('btn-start-training').disabled=true;
  try{
    var response=await fetch('/api/training/force-stop',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({pid:target.pid,started_at:target.started_at})});
    var data=await response.json();
    if(!response.ok||!data.ok){
      var detail=(data.remaining||[]).map(item=>'PID '+item.pid+': '+item.error).join('；');
      throw new Error((data.error||data.message||'强制中止失败')+(detail?' · '+detail:''));
    }
    addLog(data.message||'已强制中止训练');
  }catch(error){addLog(error.message,true);}
  finally{trainingStopBusy=false;button.removeAttribute('aria-busy');await refreshTrainingStatus(false);}
}
setInterval(function(){if(!document.hidden)refreshTrainingStatus(true);},5000);

// ?autostart=1：入口页的「看板」卡片一直指向它，但以前没有任何代码消费这个参数，
// 于是只是把"没连训练的看板"打开。这里按需拉起训练，起来后自动刷新。
async function autostartTraining() {
  var query = new URLSearchParams(location.search);
  if (query.get('autostart') !== '1') return;
  // 'proxy'/'legacy' = 6789 已应答，不用再启动；其余（archive/offline/demo）都该去启动训练。
  if (monitorRuntime.mode === 'proxy' || monitorRuntime.mode === 'legacy') return;
  // 30 秒内不重复尝试（防抖），超过就允许重试 —— 之前是"一个标签页只试一次"，
  // 第一次失败后刷新都没用，看起来就是"永远连不上"。
  var triedAt = Number(sessionStorage.getItem('dfl-autostart-at') || 0);
  if (Date.now() - triedAt < 30000) return;
  sessionStorage.setItem('dfl-autostart-at', String(Date.now()));
  setStatusText('正在启动训练…');
  try {
    var response = await fetch('/api/training/resume', {method: 'POST'});
    var result = await response.json().catch(function () { return {}; });
    if (!response.ok) throw new Error(result.error || ('启动失败（HTTP ' + response.status + '）'));
    setStatusText('训练已启动 · 正在加载模型与样本（约 3–5 分钟，完成后自动刷新）…');
    for (var i = 0; i < 300; i++) {
      await new Promise(function (resolve) { setTimeout(resolve, 2000); });
      try {
        var runtime = await (await fetch('/api/runtime')).json();
        if (runtime && (runtime.mode === 'proxy' || runtime.mode === 'legacy')) { location.reload(); return; }
        if (i % 7 === 6) {
          try {
            var status = await (await fetch('/api/training/resume')).json();
            if (status && status.running === false && status.process_present === false) {
              setStatusText('训练进程在加载阶段退出了，去看 logs\\training-resume.log');
              return;
            }
          } catch (_) { /* ignore */ }
        }
      } catch (_) { /* 训练刚起，接口还没通 */ }
    }
    setStatusText('训练启动超时：去看板看终端输出，或检查 logs\\ui-services\\monitor.log');
  } catch (error) {
    sessionStorage.removeItem('dfl-autostart-at');   // 允许马上重试
    setStatusText(error.message);
  }
}

// 状态栏：没有终端卡片时也要有地方显示（复用 #terminal-status）
function setStatusText(text) {
  var status = document.getElementById('terminal-status');
  if (status) status.textContent = text || '';
  addLog(text);
}

async function initMonitorRuntime() {
  try {
    var response = await fetch('/api/runtime');
    if (!response.ok || !(response.headers.get('Content-Type') || '').includes('application/json')) throw new Error();
    monitorRuntime = await response.json();
  } catch (_) {
    // Existing embedded trainer versions lack this route. The UI does not invent a command.
    monitorRuntime = {mode:'legacy',label:'训练服务 · 旧版接口',capabilities:{preview:true,save:true,quit:true,edit:true,trash:true}};
  }
  await refreshTrainingStatus(false);
  var caps = monitorRuntime.capabilities || {};
  if(trainingState==='stopped')caps=monitorRuntime.capabilities={preview:false,save:false,quit:false,edit:false,trash:false};
  setConnectionStatus(trainingState==='stopped'?'未启动':caps.preview?'连接中':'未连接');
  restorePreviewCache();
  refreshUndoStatus();
  refreshTerminal();
  [['btn-refresh','preview'],['btn-auto-refresh','preview'],['btn-save','save'],['btn-quit','quit'],['btn-trash','trash'],['btn-trash-refresh','trash']].forEach(function(pair){
    var el = document.getElementById(pair[0]);
    el.disabled = !caps[pair[1]];
    if (!caps[pair[1]]) el.title = '当前模式不支持此操作';
  });
  setPreviewLoading(!!caps.preview, trainingState==='stopped'?'训练未启动':caps.preview ? '正在连接预览，稍后自动加载…' : '训练界面暂不可用');
  autostartTraining();
}

function previewImageReady() {
  var image=document.getElementById('preview-img');
  return image.style.display!=='none'&&image.complete&&image.naturalWidth>0;
}

function setPreviewLoading(loading,message) {
  if(trainingState==='stopped'){loading=false;message='训练未启动';}
  var empty=document.getElementById('preview-empty');
  document.querySelector('.preview-wrap').setAttribute('aria-busy',String(loading));
  empty.hidden=previewImageReady();
  document.getElementById('preview-skeleton').hidden=!loading;
  document.getElementById('preview-empty-text').textContent=message||'正在加载预览…';
  document.getElementById('preview-retry').hidden=loading||!monitorRuntime.capabilities.preview;
  fitPreview();
}

function fitPreviewPlaceholder() {
  var empty=document.getElementById('preview-empty');
  var skeleton=document.getElementById('preview-skeleton');
  if(empty.hidden||skeleton.hidden)return;
  layoutPreviewTools(1.25);
  var area=document.querySelector('.preview-wrap');
  var messageHeight=document.getElementById('preview-empty-text').offsetHeight;
  var gap=parseFloat(getComputedStyle(empty).rowGap)||8;
  var height=Math.max(1,area.clientHeight-messageHeight-gap);
  skeleton.style.width=Math.max(1,Math.floor(Math.min(area.clientWidth,height*1.25)))+'px';
}

function choosePreviewLayout(width,height,ratio,tools){
  var gap=8,fullWidth=Math.min(width,height*ratio),fullHeight=fullWidth/ratio;
  function candidate(position,right,bottom){
    var w=Math.max(1,Math.min(width-right,(height-bottom)*ratio));
    return {position:position,right:right,bottom:bottom,width:w,height:w/ratio};
  }
  if((width-fullWidth)/2>=tools.width+gap&&height>=tools.height)return candidate('right',0,0);
  if((height-fullHeight)/2>=tools.horizontalHeight+gap)return candidate('bottom',0,0);
  var right=candidate('right',tools.width+gap,0);
  var bottom=candidate('bottom',0,tools.horizontalHeight+gap);
  return height>=tools.height&&right.width>=bottom.width?right:bottom;
}
// 一个 flex 容器的两个方向的高度：导航组竖排是两行按钮，横排折成一行。
// 不能直接读 offsetHeight——读到的高度决定选哪种布局，而布局又决定高度，
// 两者互相拉扯会让工具栏在「右侧」和「底部」之间反复跳。
function bothOrientations(node){
  var style=getComputedStyle(node),children=Array.from(node.children);
  var columnGap=parseFloat(style.columnGap)||0;
  var padY=(parseFloat(style.paddingTop)||0)+(parseFloat(style.paddingBottom)||0);
  var marY=(parseFloat(style.marginTop)||0)+(parseFloat(style.marginBottom)||0);
  var heights=children.map(function(child){return child.offsetHeight;});
  return {
    width:node.offsetWidth,
    column:heights.reduce(function(a,b){return a+b;},0)+columnGap*Math.max(0,children.length-1)+padY+marY,
    row:Math.max(0,...heights)+padY+marY
  };
}
function layoutPreviewTools(ratio){
  var content=document.querySelector('.preview-content'),area=document.querySelector('.preview-wrap');
  var toolbar=document.querySelector('.preview-toolbar'),style=getComputedStyle(toolbar);
  var gap=parseFloat(style.columnGap)||0,padX=(parseFloat(style.paddingLeft)||0)+(parseFloat(style.paddingRight)||0);
  var padY=(parseFloat(style.paddingTop)||0)+(parseFloat(style.paddingBottom)||0);
  var nav=toolbar.querySelector('.preview-nav'),navBox=nav?bothOrientations(nav):null;
  var items=Array.from(toolbar.children).map(function(node){
    if(navBox&&node===nav)return navBox;
    var height=node.offsetHeight;
    return {width:node.offsetWidth,column:height,row:height};
  });
  var maxWidth=Math.max(32,...items.map(item=>item.width));
  var maxRowHeight=Math.max(32,...items.map(item=>item.row));
  var rows=1,rowWidth=0,available=Math.max(1,content.clientWidth-padX);
  items.forEach(function(item){if(rowWidth&&rowWidth+gap+item.width>available){rows++;rowWidth=0;}rowWidth+=(rowWidth?gap:0)+item.width;});
  var tools={width:maxWidth+padX,height:items.reduce((sum,item)=>sum+item.column,0)+(items.length-1)*gap+padY,
             horizontalHeight:rows*maxRowHeight+(rows-1)*gap+padY};
  var layout=choosePreviewLayout(content.clientWidth,content.clientHeight,ratio,tools);
  content.dataset.tools=layout.position;
  area.style.right=layout.right+'px';area.style.bottom=layout.bottom+'px';
  return layout;
}
// 预览图贴着卡片边（尤其是贴到圆角上）时，四角跟卡片同心：
// 内圆角 = 卡片圆角 − 图到卡片边界的实际距离。
// 只在两个方向都贴近的那个角上生效——悬空的角保持直角，
// 否则会出现"离边很远却自己圆了"的假圆角。
function applyPreviewCorners() {
  var img = document.getElementById('preview-img');
  var content = document.querySelector('.preview-content');
  if (!img || !content || img.style.display === 'none' || !img.naturalWidth) return;
  var card = content.closest('.card--preview') || content.parentElement;
  if (!card) return;
  var outer = parseFloat(getComputedStyle(card).borderTopLeftRadius) || 0;
  var rect = img.getBoundingClientRect(), box = card.getBoundingClientRect();
  if (!outer || rect.width < 1 || rect.height < 1) { img.style.borderRadius = ''; return; }
  var limit = Math.min(rect.width, rect.height) / 2;
  function edge(distance) { return Math.max(0, Math.min(outer - distance, limit)); }
  var top = edge(rect.top - box.top), left = edge(rect.left - box.left);
  var right = edge(box.right - rect.right), bottom = edge(box.bottom - rect.bottom);
  var corners = [Math.min(top, left), Math.min(top, right), Math.min(bottom, right), Math.min(bottom, left)];
  img.style.borderRadius = corners.map(function (v) { return (Math.round(v * 10) / 10) + 'px'; }).join(' ');
}

function chooseChartHeight(budget,previewWidth,ratio,minimum,maximum,toolbarReserve){
  return Math.max(minimum,Math.min(maximum,budget-previewWidth/ratio-toolbarReserve));
}
function balanceWorkspace(){
  var main=document.querySelector('main'),dash=document.getElementById('dash');
  var content=document.querySelector('.preview-content'),bottom=document.querySelector('.workspace-bottom');
  var body=document.querySelector('.activity-body'),image=document.getElementById('preview-img');
  if(!main||!content.clientWidth||!content.clientHeight)return;
  var style=getComputedStyle(main),padding=(parseFloat(style.paddingTop)||0)+(parseFloat(style.paddingBottom)||0);
  var gap=parseFloat(style.rowGap)||0,chartOverhead=dash.offsetHeight-body.offsetHeight;
  var bottomOverhead=bottom.offsetHeight-content.clientHeight;
  var ratio=image.naturalWidth&&image.naturalHeight?image.naturalWidth/image.naturalHeight:1.25;
  var narrow=main.clientWidth<760;
  var next=Math.round(chooseChartHeight(main.clientHeight-padding-gap-chartOverhead-bottomOverhead,
    content.clientWidth,ratio,narrow?160:168,narrow?220:260,content.clientWidth>=292?48:84));
  if(main.style.getPropertyValue('--chart-height')!==next+'px')main.style.setProperty('--chart-height',next+'px');
}
function fitPreview() {
  balanceWorkspace();
  var img = document.getElementById('preview-img');
  var wrap = document.querySelector('.preview-img-wrap');
  var area = document.querySelector('.preview-wrap');
  if (!img || !img.naturalWidth || img.style.display === 'none') {fitPreviewPlaceholder();return;}
  var layout=layoutPreviewTools(img.naturalWidth/img.naturalHeight);
  var width = layout.width;
  var nextWidth=Math.max(1,Math.floor(width))+'px';
  var changed=wrap.style.width!==nextWidth;
  if(changed)wrap.style.width=nextWidth;
  document.getElementById('preview-empty').hidden = true;
  if (changed && typeof renderLabels === 'function') renderLabels();
  applyPreviewCorners();
}

function setConnectionStatus(label){
  var text=label;
  if(trainingState==='exited')text='训练进程已退出';
  else if(trainingState==='stopping')text='退出训练中 · 正在保存（进度见终端）';
  else if(trainingState==='stopped')text='未启动';
  else if(trainingState==='starting')text='启动中 · 加载模型与样本';
  else if(trainingState==='unreachable')text='训练中 · 看板端口未响应（数据来自日志）';
  else if(trainingState==='running')text=trainingStreamConnected?'训练中':'训练中 · 预览暂不可用';
  document.getElementById('runtime-label').textContent=text;
}
function setBottomPane(pane){
  document.querySelector('.workspace-bottom').dataset.pane=pane;
  document.querySelectorAll('[data-bottom-pane]').forEach(button=>button.setAttribute('aria-selected',String(button.dataset.bottomPane===pane)));
  fitPreview();
  if(pane==='terminal'){var output=document.getElementById('training-output');output.scrollTop=output.scrollHeight;}
}

function toggleLossLine(index) {
  if (hiddenLossIndices.has(index)) hiddenLossIndices.delete(index); else hiddenLossIndices.add(index);
  document.querySelectorAll('#legend [data-idx]').forEach(function(el){
    el.setAttribute('aria-pressed',String(!hiddenLossIndices.has(Number(el.dataset.idx))));
  });
  drawChart();
}

function renderLossLegend() {
  var host = document.getElementById('legend');
  host.replaceChildren();
  lossNames.forEach(function(name,index){
    var button = document.createElement('button');
    button.type = 'button'; button.className = 'leg'; button.dataset.idx = index;
    button.setAttribute('aria-pressed',String(!hiddenLossIndices.has(index)));
    button.setAttribute('aria-label','显示 ' + name + ' 曲线');
    var mark = document.createElement('span');mark.className = 'leg-dot';mark.style.color = COLORS[index % COLORS.length];
    button.append(mark,document.createTextNode(name));
    button.addEventListener('click',function(){toggleLossLine(index);});host.append(button);
  });
}

document.addEventListener('DOMContentLoaded',function(){
  var image = document.getElementById('preview-img');
  image.addEventListener('load',function(){
    setPreviewLoading(false);
    fitPreview();
    var wrap = image.parentElement;
    wrap.classList.remove('is-changing');
    requestAnimationFrame(function(){wrap.classList.add('is-changing');});
  });
  image.addEventListener('error',function(){
    image.style.display='none';
    abortPreviewWait();
    setPreviewLoading(false,'预览图片加载失败，请重试');
  });
  document.getElementById('preview-retry').addEventListener('click',function(){requestPreview();});
  var previousPreviewWidth=-1,previousPreviewHeight=-1;
  var resize = new ResizeObserver(function(entries){entries.forEach(function(entry){
    if(entry.target.classList.contains('preview-wrap')){
      if(Math.abs(entry.contentRect.width-previousPreviewWidth)>.5||Math.abs(entry.contentRect.height-previousPreviewHeight)>.5){previousPreviewWidth=entry.contentRect.width;previousPreviewHeight=entry.contentRect.height;fitPreview();}
    }else{
      if(typeof resizeCanvas === 'function')resizeCanvas();
      fitPreview();
    }
  });});
  resize.observe(document.querySelector('.preview-wrap'));
  resize.observe(document.getElementById('chart-wrap'));
  document.querySelectorAll('[data-bottom-pane]').forEach(button=>button.addEventListener('click',()=>setBottomPane(button.dataset.bottomPane)));
  window.addEventListener('resize',fitPreview);
  document.addEventListener('visibilitychange',function(){if(!document.hidden)refreshTerminal();});
  terminalTimer=setInterval(refreshTerminal,3000);
});

var terminalFollowing=true,terminalFetching=false,terminalStreams=[];
var legacyTerminal={pid:null,snapshots:{},rows:[]},learningRatePid=null;
function formatTerminalText(text){
  return String(text||'').replace(/正在创建备份(?:\.{3}|…+)?/g,'Creating backup...').replace(/正在保存(?:\.{3}|…+)?/g,'Saving model...').replace(/\[lr:[^\]\r\n]*\]/g,'').split('\n').map(function(line){
    return line.startsWith('[WebUI]')?line.replace(/（本地）|\(本地\)/g,'(local)').replace(/（/g,'(').replace(/）/g,')'):line;
  }).join('\n');
}
function terminalResponseText(data){
  if(legacyTerminal.pid!==data.pid)legacyTerminal={pid:data.pid,snapshots:{},rows:[]};
  // New monitors deliver merged history; old embedded trainers only return the
  // latest CR iteration. Retain those observed iterations across polls too.
  if(data.text!==undefined)return formatTerminalText(data.text);
  (data.streams||[]).forEach(function(stream){
    var text=formatTerminalText(stream.text),lines=text.split('\n');
    if(lines[lines.length-1]==='')lines.pop();
    var previous=legacyTerminal.snapshots[stream.name];
    if(previous&&previous.text===text)return;
    var old=previous?previous.lines:[],best=0,end=0;
    var lengths=new Array(lines.length+1).fill(0);
    old.forEach(function(line){
      var next=new Array(lines.length+1).fill(0);
      lines.forEach(function(value,index){
        if(line===value){next[index+1]=lengths[index]+1;if(next[index+1]>=best){best=next[index+1];end=index+1;}}
      });lengths=next;
    });
    var added=lines.slice(best?end:0);
    var completeLoss=/^\[\d\d:\d\d:\d\d\]\[#\d+\]\[[^\]]+\](?:\[-?[0-9.]+(?:[eE][+-]?\d+)?\]){2,10}$/;
    if(previous&&!previous.text.endsWith('\n')&&added.length&&!completeLoss.test(old[old.length-1]||'')){
      for(var i=legacyTerminal.rows.length-1;i>=0;i--)if(legacyTerminal.rows[i].name===stream.name){legacyTerminal.rows.splice(i,1);break;}
    }
    added.forEach(function(line){legacyTerminal.rows.push({name:stream.name,line:line});});
    legacyTerminal.snapshots[stream.name]={text:text,lines:lines};
  });
  legacyTerminal.rows=legacyTerminal.rows.slice(-180);
  return legacyTerminal.rows.map(function(row){return row.line;}).join('\n');
}
function applyLearningRate(data){
  // 训练没了就别把 LR 清成破折号：退出后这些数字应该冻结在最后一刻，方便回看
  if(!data||!data.pid)return;
  if(learningRatePid!==data.pid){learningRatePid=data.pid;document.getElementById('s-lr').textContent='—';}
  var raw=data.text!==undefined?data.text:(data.streams||[]).map(function(stream){return stream.text||'';}).join('\n');
  var matches=Array.from(raw.matchAll(/\[lr:([^\]]+)\]/g));
  if(!matches.length)return;
  var value=matches.length?Number(matches[matches.length-1][1]):NaN;
  document.getElementById('s-lr').textContent=Number.isFinite(value)&&value>=0?value.toExponential(2).toUpperCase():'—';
}
function applyTrainingSummary(summary){
  var card=document.getElementById('stat-card');
  if(!summary)return;
  if(summary.status!=='ready'||!Number.isFinite(summary.iter)||!Number.isFinite(summary.src)||!Number.isFinite(summary.dst)){
    document.getElementById('s-loss-src').textContent='—';document.getElementById('s-loss-dst').textContent='—';
    card.title='WAITING FOR MODEL SAVE SUMMARY';return;
  }
  document.getElementById('s-loss-src').textContent=summary.src.toFixed(4);
  document.getElementById('s-loss-dst').textContent=summary.dst.toFixed(4);
  card.title=summary.note||('SAVED MEAN · #'+summary.iter.toLocaleString()+' · '+summary.time+(summary.count?' · '+summary.count+' STEPS':'')+'\n'+(summary.start_iter?'ITER '+summary.start_iter+'–'+summary.iter:'PREVIOUS SAVE INTERVAL; START ITER UNKNOWN'));
}
function applyLossRate(rate){
  var host=document.getElementById('loss-rate-stat');
  if(!rate)return;   // 进程刚退出时后端可能不给这一项：保留上一次的数字
  var ready=rate.status==='ready'&&Number.isFinite(rate.src_per_hour)&&Number.isFinite(rate.dst_per_hour);
  ['src','dst'].forEach(function(side){
    var value=ready?rate[side+'_per_hour']:null;
    document.getElementById('s-rate-'+side).textContent=ready?(Math.abs(value).toFixed(4)+' '+(Math.abs(value)<.00005?'→':value<0?'↓':'↑')):'—';
  });
  host.title=ready&&rate.estimated?(rate.note||'ESTIMATE'):
    (ready?'SAVED MEAN TREND · LAST 1 H · '+rate.span_minutes+' MIN · '+rate.count+' SAVES · ↓ DOWN / ↑ UP':'WAITING FOR AT LEAST 3 SAVES SPANNING 30 MIN');
}
// —— 阶段账本（后端 WebUI/training_stages.py）——
// 参数一变就是一个新阶段，后端记下这个阶段练了多少 iter，以及相对上一阶段动了哪些参数。
function _stageBrief(value){
  if(value===true)return '开';
  if(value===false)return '关';
  if(value===null||value===undefined)return '—';
  if(typeof value==='number')return (value!==0&&Math.abs(value)<.001)?value.toExponential(2):String(value);
  return String(value);
}
function _stageChangeText(changed){
  var keys=Object.keys(changed||{});
  if(!keys.length)return '';
  var parts=keys.slice(0,6).map(function(key){
    var pair=changed[key]||[];
    return key+' '+_stageBrief(pair[0])+' → '+_stageBrief(pair[1]);
  });
  if(keys.length>6)parts.push('…共 '+keys.length+' 项');
  return parts.join('；');
}
function applyStage(stage,session){
  var host=document.getElementById('stat-stage'),key=document.getElementById('s-stage-k'),value=document.getElementById('s-stage');
  if(!host||!value)return;
  if(session&&session.status==='ready'&&Number.isFinite(session.steps)){
    key.textContent='RUN STEPS';value.textContent=session.steps.toLocaleString();
    host.title='CURRENT PROCESS · START #'+session.start_iter.toLocaleString()+' → #'+session.current_iter.toLocaleString()
      +(stage&&stage.status==='ready'?'\nSTAGE '+stage.index+' · '+Number(stage.iters||0).toLocaleString()+' ITER':'');
    return;
  }
  if(!stage||stage.status!=='ready'){
    key.textContent='STAGE';value.textContent='—';
    host.title='等待训练输出：参数一变就是一个新阶段，后端同时记下这个阶段练了多少 iter';
    return;
  }
  var iters=Number(stage.iters||0);
  key.textContent='STAGE '+(stage.index||1);
  value.textContent=iters.toLocaleString();
  var lines=['本阶段 #'+(stage.index||1)+' · '+iters.toLocaleString()+' ITER',
             '起始 #'+Number(stage.first_iter||0).toLocaleString()+' → 当前 #'+Number(stage.last_iter||0).toLocaleString()];
  if(stage.runs>1)lines.push('中途断开 '+stage.runs+' 次，参数没变仍算同一阶段');
  var changed=_stageChangeText(stage.changed);
  lines.push(changed?'相对上一阶段: '+changed:'首个阶段：完整参数已入账 train_stages.json');
  host.title=lines.join('\n');
}
// 终端没有真实输出时显示一句提示（启动中/未连接），有输出就不再覆盖
function setTerminalEmptyHint(text){
  var output=document.getElementById('training-output');
  var card=document.getElementById('terminal-card');
  if(!output||!output.dataset)return;
  if(output.dataset.hint!=='1'&&(output.textContent||'').trim()!=='')return;
  output.textContent=text||'';
  output.dataset.hint='1';
  if(card&&card.classList)card.classList.toggle('is-empty',!(text||'').trim());
}
function renderTerminalOutput(text){
  var output=document.getElementById('training-output');
  if((text||'').trim()&&output.dataset)delete output.dataset.hint;
  if(output.textContent!==text)output.textContent=text||'';
  output.scrollTop=output.scrollHeight;
  // 没有输出时把「尚未连接训练终端」这类提示摆到卡片正中（而不是底部一行脚注）
  var card=document.getElementById('terminal-card');
  if(card&&card.classList)card.classList.toggle('is-empty',!(text||'').trim());
}
// —— 保存/退出进度 ——
// 退出训练要写 2–3 GB（data.dat + 5 个权重），训练侧只打一行 \r 进度，终端来不及显示；
// 以前 refreshTerminal 一见 quitPending 就停轮询，用户看到的就是"点了退出就直接断线"。
// 现在：进度条读 WebUI/save_progress.py（模型目录里 .tmp 的写入量），
// 进程真的没了才结束终端，并把最后一屏保留下来 + 追加一行退出记录。
var lastTerminalText = '', terminalExited = false;

function applySaveProgress(save){
  var host = document.getElementById('save-progress');
  if(!host) return;
  var fill = document.getElementById('save-progress-fill');
  var text = document.getElementById('save-progress-text');
  var label = '', percent = null;
  if(save && save.status === 'saving'){
    var step = (Number.isFinite(save.total) && save.total > 0)
      ? '（' + Math.min((save.completed || 0) + 1, save.total) + '/' + save.total + '）' : '';
    label = '正在保存 ' + (save.current || '权重') + step + ' · ' + (save.percent || 0) + '%';
    percent = save.percent || 0;
  } else if(save && save.status === 'done'){
    label = '保存完成 · 100%'; percent = 100;
  } else if(trainingState === 'stopping'){
    // 点了退出但训练还在当前迭代里：说明还没走到能保存的边界
    label = '等待训练走到迭代边界，随后开始保存…'; percent = null;
  }
  host.setAttribute('data-show', label ? '1' : '0');
  if(!label){ if(fill) fill.style.width = '0'; return; }
  if(text) text.textContent = label;
  host.setAttribute('aria-label', label);
  if(fill){
    fill.setAttribute('data-indeterminate', percent === null ? '1' : '0');
    fill.style.width = (percent === null ? 100 : Math.max(0, Math.min(100, percent))) + '%';
  }
}

// 进程没了：保留最后一屏（以前会变回"未找到可验证的训练进程输出"），
// 追加一行退出记录，然后停掉轮询。
function terminateTerminal(reason){
  applySaveProgress(null);
  if(!terminalExited){
    terminalExited = true;
    var stamp = new Date().toLocaleTimeString();
    var head = (lastTerminalText || '').replace(/\s+$/, '');
    lastTerminalText = (head ? head + '\n' : '') + '[WebUI] ' + (reason || '训练进程已退出') + ' · ' + stamp;
    renderTerminalOutput(lastTerminalText);
  }
  var status = document.getElementById('terminal-status');
  if(status) status.textContent = '训练已退出，可以关闭此页';
  if(terminalTimer){clearInterval(terminalTimer);terminalTimer=null;}
}

// 重新开训（快速启动/入口页拉起）时把轮询接回来
function ensureTerminalTimer(){
  terminalExited = false;
  if(!terminalTimer) terminalTimer = setInterval(refreshTerminal, 3000);
}

async function refreshTerminal(){
  if(terminalFetching||document.hidden)return;terminalFetching=true;
  var output=document.getElementById('training-output');var status=document.getElementById('terminal-status');
  try{
    var response=await fetch('/api/terminal');
    if(!response.ok||!(response.headers.get('Content-Type')||'').includes('application/json'))throw new Error();
    var data=await response.json();terminalStreams=data.streams||[];
    applyTrainingSummary(data.summary);
    applyLossRate(data.loss_rate);
    applyStage(data.stage,data.session);
    applyLearningRate(data);
    applySaveProgress(data.save);
    var text=terminalResponseText(data);
    if(text)lastTerminalText=text;
    renderTerminalOutput(text||lastTerminalText);
    // 没有 pid = 训练进程真的没了（不是"暂时读不到输出"）。这时候才收尾。
    if(!data.pid){
      if(quitPending||trainingState==='exited'||trainingState==='stopping'||(lastTerminalText||'').trim()){
        terminateTerminal((quitPending||trainingState==='exited')?'训练进程已退出 · 权重已保存':'训练进程已退出');
        return;
      }
      status.textContent=trainingState==='stopped'?'训练未启动':'';
      return;
    }
    status.textContent=trainingState==='stopped'?'训练未启动'
      :(data.streams&&data.streams.length?'' : (data.message||''));
    document.getElementById('terminal-card').title='PID '+data.pid;
  }catch(_){status.textContent='终端输出暂不可用，请从控制中心打开独立看板；保留最后输出';}
  finally{terminalFetching=false;}
}
