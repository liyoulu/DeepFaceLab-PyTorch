/* Chart chrome uses the shared design tokens; data stays in original loss units. */
const CSSV = k => getComputedStyle(document.documentElement).getPropertyValue(k).trim();
const _fpx = k => parseFloat(CSSV(k)) * devicePixelRatio;
const COLORS = [CSSV('--accent'),CSSV('--ink'),CSSV('--ink-2'),CSSV('--ramp-3'),CSSV('--accent')];
let hiddenLossIndices=new Set(),lossHistory=[],lossNames=[];
const chartStore=new LossChartData.Store();
const chartState={axis:'step',range:'all',bounds:null,span:15,band:true,metric:'loss',locked:null,hover:null,hoverY:null,drag:null,expanded:false};
let chartGeometry=null,chartRequest=0,chartHistoryBusy=false,chartPoll=null;
const canvas=document.getElementById('chart'),ctx=canvas.getContext('2d');
const chartOverlay=document.getElementById('chart-overlay'),overlayCtx=chartOverlay.getContext('2d');
const chartTip=document.getElementById('chart-tooltip');
const chartNode=id=>document.getElementById(id);
const chartX=row=>chartState.axis==='time'?row.ts:row.step;
const chartName=i=>(lossNames[i]||('LOSS '+(i+1))).toUpperCase();
const chartColor=i=>chartState.metric==='loss'?COLORS[i%COLORS.length]:COLORS[0];
function chartColumns(){return chartState.metric==='loss'?[0,1].filter(i=>i<lossNames.length):[Number(chartState.metric)].filter(i=>i<lossNames.length);}
function visibleChartColumns(){return chartColumns().filter(i=>!hiddenLossIndices.has(i));}
function syncChartData(){
  const rows=chartStore.rows('step');lossHistory=rows.map(row=>row.loss);
  const count=rows.reduce((n,row)=>Math.max(n,row.loss.length),0);
  const labels=count===5?['src','dst','d_gan','g_gan','opt']:['src','dst','opt'];
  const names=Array.from({length:count},(_,i)=>labels[i]||('loss '+(i+1)));
  if(names.join()!==lossNames.join()){
    lossNames=names;
    const select=chartNode('chart-metric');select.replaceChildren(new Option('SRC / DST','loss'));
    names.forEach((name,i)=>{if(i>1)select.add(new Option(name.toUpperCase(),String(i)));});
    if(chartState.metric!=='loss'&&Number(chartState.metric)>=count)chartState.metric='loss';
    select.value=chartState.metric;renderLossLegend();
  }
  const hasTimes=new Set(chartStore.records.filter(row=>row.ts!==null).map(row=>row.ts)).size>=2;
  chartNode('chart-axis').options[1].disabled=!hasTimes;
  if(chartState.axis==='time'&&!hasTimes){chartState.axis='step';chartNode('chart-axis').value='step';chartState.bounds=null;}
  chartNode('chart-axis-note').textContent=hasTimes?'时间轴仅显示带真实时间戳的记录':'历史没有逐步时间戳，时间轴暂不可用';
  chartNode('chart-band').disabled=chartState.span===0;
  updateChartRangeControls();drawChart();
}
function appendChartRecord(data){if(chartStore.append(data))syncChartData();}
async function loadChartHistory(){
  if(chartHistoryBusy)return;chartHistoryBusy=true;
  try{
    const response=await fetch('/api/loss-series');
    if(!response.ok||!(response.headers.get('Content-Type')||'').includes('application/json'))throw Error('legacy');
    const payload=await response.json(),before=chartStore.modelKey;
    if(!chartStore.replace(payload))throw Error('legacy');
    if(before&&before!==chartStore.modelKey){chartState.bounds=null;chartState.locked=null;chartState.range='all';}
    syncChartData();
  }catch(_){
    try{const response=await fetch('/loss-history');if(response.ok){chartStore.legacyHistory(await response.json());syncChartData();}}catch(_){}
  }finally{chartHistoryBusy=false;}
  if(chartPoll===null)chartPoll=setInterval(()=>{if(!document.hidden)loadChartHistory();},30000);
}
function toggleLossLine(index){
  if(hiddenLossIndices.has(index))hiddenLossIndices.delete(index);else hiddenLossIndices.add(index);
  renderLossLegend();drawChart();
}
function renderLossLegend(){
  const host=chartNode('legend');host.replaceChildren();
  chartColumns().forEach(index=>{
    const button=document.createElement('button');button.type='button';button.className='leg';
    button.dataset.idx=index;button.setAttribute('aria-pressed',String(!hiddenLossIndices.has(index)));
    button.setAttribute('aria-label','显示 '+chartName(index)+' 曲线');
    const mark=document.createElement('span');mark.className='leg-dot';mark.style.color=chartColor(index);
    if(index%2)mark.classList.add('leg-dot--dashed');
    button.append(mark,document.createTextNode(chartName(index)));button.onclick=()=>toggleLossLine(index);host.append(button);
  });
}
function updateChartRangeControls(){
  const time=chartState.axis==='time';
  document.querySelectorAll('[data-chart-range]').forEach(button=>{
    const value=button.dataset.chartRange;
    button.textContent=value==='all'?'已载入':time?(value==='1000'?'1 h':'6 h'):(value==='1000'?'1K':'10K');
    button.title=value==='all'?'全部已载入记录，最多 10,000 点':time?'最近 '+(value==='1000'?'1':'6')+' 小时':'最近 '+Number(value).toLocaleString()+' 次迭代';
    button.setAttribute('aria-label',button.title);
    button.setAttribute('aria-pressed',String(chartState.range===value&&!chartState.bounds));
  });
  chartNode('chart-latest').hidden=!chartState.bounds;
  chartNode('chart-y-lock').setAttribute('aria-pressed',String(!!chartState.locked));
  chartNode('chart-y-lock').textContent=chartState.locked?'Y 轴已锁定':'锁定 Y 轴范围';
}
function setChartRange(value){chartState.range=value;chartState.bounds=null;chartState.hover=null;updateChartRangeControls();drawChart();}
function chartBounds(rows){
  if(chartState.bounds)return chartState.bounds;
  if(!rows.length)return {min:0,max:1};
  const max=chartX(rows.at(-1)),first=chartX(rows[0]);
  const extent=chartState.axis==='time'?(chartState.range==='1000'?3600:21600):Number(chartState.range);
  return {min:chartState.range==='all'?first:Math.max(first,max-extent+(chartState.axis==='step'?1:0)),max};
}
function resizeCanvas(){
  const wrap=chartNode('chart-wrap');if(!wrap.clientWidth||!wrap.clientHeight)return;
  for(const target of [canvas,chartOverlay]){
    target.width=Math.round(wrap.clientWidth*devicePixelRatio);target.height=Math.round(wrap.clientHeight*devicePixelRatio);
    target.style.width=wrap.clientWidth+'px';target.style.height=wrap.clientHeight+'px';
  }
  drawChart();
}
function drawChart(){
  if(chartRequest)return;
  chartRequest=requestAnimationFrame(()=>{chartRequest=0;paintChart();});
}
function paintChart(){
  const dpr=devicePixelRatio,W=canvas.width,H=canvas.height;
  ctx.clearRect(0,0,W,H);ctx.fillStyle=CSSV('--card');ctx.fillRect(0,0,W,H);
  chartGeometry=null;overlayCtx.clearRect(0,0,W,H);chartTip.hidden=true;
  const all=chartStore.rows(chartState.axis),bounds=chartBounds(all),columns=visibleChartColumns();
  const indices=[];all.forEach((row,i)=>{if(chartX(row)>=bounds.min&&chartX(row)<=bounds.max)indices.push(i);});
  const rows=indices.map(i=>all[i]);
  const context=chartNode('chart-history-note');
  const actual=chartStore.records.length>0,axis=chartState.axis==='time'?'TIME':actual?'ITER':'RECORD';
  const source=chartStore.source==='checkpoint'?'检查点历史＋已观测实时记录':'已载入记录';
  context.textContent=axis;context.title=source+' · '+rows.length.toLocaleString()+' 点；缺失的历史时间不作推算';
  chartNode('chart-clipped').hidden=true;
  if(!rows.length||!columns.length){
    ctx.fillStyle=CSSV('--ink-2');ctx.font=_fpx('--fs-1')+'px '+CSSV('--font');
    ctx.fillText(!columns.length&&lossNames.length?'点击图例显示曲线':all.length?'此区间已不在已载入记录中，请返回最新':'暂无损失数据',16*dpr,32*dpr);
    canvas.setAttribute('aria-label','损失趋势，暂无可显示数据');return;
  }
  const hidden=new Set();lossNames.forEach((_,i)=>{if(!columns.includes(i))hidden.add(i);});
  const domain=lossDomain(rows.map(row=>row.loss),hidden);
  const y=chartState.locked||LossChartData.niceScale(domain.min,domain.max,Math.max(2,Math.min(4,Math.floor(H/dpr/52))));
  const PAD={l:64*dpr,r:16*dpr,t:14*dpr,b:30*dpr},cW=W-PAD.l-PAD.r,cH=H-PAD.t-PAD.b;
  if(cW<=0||cH<=0)return;
  const min=bounds.min,max=bounds.max>min?bounds.max:min+1;
  const X=x=>PAD.l+(x-min)/(max-min)*cW,Y=v=>PAD.t+(1-(v-y.min)/(y.max-y.min))*cH;
  ctx.font=_fpx('--fs-dense')+'px '+CSSV('--font-num');ctx.textBaseline='middle';
  y.ticks.forEach(value=>{
    ctx.strokeStyle=CSSV('--hairline');ctx.lineWidth=dpr*.7;ctx.beginPath();ctx.moveTo(PAD.l,Y(value));ctx.lineTo(PAD.l+cW,Y(value));ctx.stroke();
    ctx.fillStyle=CSSV('--ink-2');ctx.textAlign='right';ctx.fillText(LossChartData.tickLabel(value,y.step),PAD.l-10*dpr,Y(value));
  });
  const tickCount=Math.max(2,Math.min(4,Math.floor(cW/dpr/135)));
  let xticks=chartState.axis==='time'?Array.from({length:tickCount+1},(_,i)=>min+(max-min)*i/tickCount):LossChartData.niceScale(min,max,tickCount).ticks.filter(value=>value>=min&&value<=max&&Number.isInteger(value));
  if(chartState.axis!=='time'&&xticks.length<2)xticks=Array.from(new Set([Math.ceil(min),Math.floor(max)])).filter(value=>value>=min&&value<=max);
  ctx.textAlign='center';ctx.textBaseline='bottom';
  xticks.forEach(value=>{
    const label=chartState.axis==='time'?new Date(value*1000).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit',...(max-min<180?{second:'2-digit'}:{})}):Math.round(value).toLocaleString('en-US');
    ctx.textAlign=X(value)>W-50*dpr?'right':X(value)<PAD.l+25*dpr?'left':'center';
    ctx.fillText(label,X(value),H-5*dpr);
  });
  const averages={};
  ctx.save();ctx.beginPath();ctx.rect(PAD.l,PAD.t,cW,cH);ctx.clip();
  columns.forEach(column=>{
    const fullValues=LossChartData.ema(all,column,chartState.span),values=indices.map(i=>fullValues[i]);averages[column]=values;
    const segments=LossChartData.aggregate(rows,values,column,chartX,min,max,Math.max(2,Math.floor(cW/dpr/2)),chartState.span>0);
    segments.forEach(points=>{
      if(chartState.span&&chartState.band){
        ctx.beginPath();points.forEach((p,i)=>i?ctx.lineTo(X(p.x),Y(p.max)):ctx.moveTo(X(p.x),Y(p.max)));
        points.slice().reverse().forEach(p=>ctx.lineTo(X(p.x),Y(p.min)));ctx.closePath();ctx.fillStyle=chartColor(column);ctx.globalAlpha=.055;ctx.fill();
      }
      ctx.beginPath();ctx.setLineDash(column%2?[5*dpr,3*dpr]:[]);ctx.strokeStyle=chartColor(column);ctx.lineWidth=1.7*dpr;ctx.globalAlpha=column===1?.78:1;ctx.lineJoin='round';ctx.lineCap='round';
      points.forEach((p,i)=>i?ctx.lineTo(X(p.x),Y(p.value)):ctx.moveTo(X(p.x),Y(p.value)));ctx.stroke();
      if(points.length===1){ctx.beginPath();ctx.arc(X(points[0].x),Y(points[0].value),2*dpr,0,Math.PI*2);ctx.fillStyle=chartColor(column);ctx.fill();}
    });
  });
  ctx.setLineDash([2*dpr,4*dpr]);ctx.strokeStyle=CSSV('--hairline-strong');ctx.globalAlpha=.65;ctx.lineWidth=dpr;
  const events=chartStore.events.filter(event=>{const x=chartState.axis==='time'?event.ts:event.step;return Number.isFinite(x)&&x>=min&&x<=max;}).slice(-12);
  events.forEach(event=>{const x=chartState.axis==='time'?event.ts:event.step;ctx.beginPath();ctx.moveTo(X(x),PAD.t);ctx.lineTo(X(x),PAD.t+cH);ctx.stroke();});
  ctx.restore();ctx.globalAlpha=1;ctx.setLineDash([]);
  const clipped=!!chartState.locked&&rows.some(row=>columns.some(i=>Number.isFinite(row.loss[i])&&(row.loss[i]<y.min||row.loss[i]>y.max)));
  chartNode('chart-clipped').hidden=!clipped;
  chartGeometry={rows,columns,averages,min,max,y,PAD,cW,cH,X,Y,events};
  const axisLabel=value=>chartState.axis==='time'?new Date(value*1000).toLocaleString():Math.round(value).toLocaleString();
  canvas.setAttribute('aria-label','损失趋势，'+axis+' '+axisLabel(min)+' 至 '+axisLabel(max)+'，'+rows.length+' 个记录点。左右方向键读数，拖动框选放大，Shift 拖动平移，双击复位。');
  paintChartOverlay();
}
function paintChartOverlay(){
  const g=chartGeometry,dpr=devicePixelRatio;overlayCtx.clearRect(0,0,chartOverlay.width,chartOverlay.height);chartTip.hidden=true;
  if(!g)return;
  const c=overlayCtx;
  if(chartState.drag&&!chartState.drag.pan){
    const a=chartState.drag.start,b=chartState.drag.end;c.globalAlpha=.12;c.fillStyle=CSSV('--accent');c.fillRect(Math.min(a,b),g.PAD.t,Math.abs(a-b),g.cH);c.globalAlpha=1;
  }
  if(chartState.hover===null)return;
  const index=LossChartData.nearest(g.rows,chartState.hover,chartX),row=g.rows[index];if(!row)return;
  const x=g.X(chartX(row));
  const active=g.columns.filter(i=>Number.isFinite(g.averages[i][index])).sort((a,b)=>Math.abs(g.Y(g.averages[a][index])-(chartState.hoverY??g.Y(g.averages[a][index])))-Math.abs(g.Y(g.averages[b][index])-(chartState.hoverY??g.Y(g.averages[b][index]))))[0];
  c.strokeStyle=CSSV('--ink-3');c.lineWidth=dpr;c.setLineDash([3*dpr,3*dpr]);c.beginPath();c.moveTo(x,g.PAD.t);c.lineTo(x,g.PAD.t+g.cH);c.stroke();c.setLineDash([]);
  if(active!==undefined){const y=g.Y(g.averages[active][index]);if(y>=g.PAD.t&&y<=g.PAD.t+g.cH){c.setLineDash([3*dpr,3*dpr]);c.beginPath();c.moveTo(g.PAD.l,y);c.lineTo(g.PAD.l+g.cW,y);c.stroke();c.setLineDash([]);}}
  g.columns.forEach(column=>{const value=g.averages[column][index];if(value===null)return;c.fillStyle=chartColor(column);c.beginPath();c.arc(x,g.Y(value),3*dpr,0,Math.PI*2);c.fill();});
  chartTip.replaceChildren();const heading=document.createElement('div');heading.className='chart-tip-title';
  heading.textContent=(chartStore.records.length?'ITER ':'RECORD ')+row.step.toLocaleString('en-US');chartTip.append(heading);
  if(row.ts!==null){const time=document.createElement('div');time.className='chart-tip-time';time.textContent=new Date(row.ts*1000).toLocaleString();chartTip.append(time);}
  const table=document.createElement('table'),head=document.createElement('tr');
  for(const text of ['', 'RAW',...(chartState.span?['EMA '+chartState.span]:[])]){const th=document.createElement('th');th.textContent=text;head.append(th);}table.append(head);
  g.columns.forEach(column=>{
    const tr=document.createElement('tr'),name=document.createElement('th');name.textContent=chartName(column);name.style.color=chartColor(column);tr.append(name);
    if(column===active)tr.className='is-nearest';
    const values=[row.loss[column],...(chartState.span?[g.averages[column][index]]:[])];
    values.forEach(value=>{const td=document.createElement('td');td.textContent=typeof value==='number'&&Number.isFinite(value)?value.toFixed(4):'';tr.append(td);});table.append(tr);
  });chartTip.append(table);
  const event=g.events.find(event=>Math.abs(g.X(chartState.axis==='time'?event.ts:event.step)-x)<6*dpr);
  if(event){const note=document.createElement('div');note.className='chart-tip-time';const fmt=value=>Number.isFinite(value)?value.toFixed(4):'—';note.textContent='模型保存 #'+event.step.toLocaleString()+' · 区间均值 SRC '+fmt(event.src)+' / DST '+fmt(event.dst)+(Number.isFinite(event.lr)?' · LR '+event.lr.toExponential(2):'');chartTip.append(note);}
  chartTip.hidden=false;
  const width=canvas.width/dpr,tipWidth=chartTip.offsetWidth;
  chartTip.style.left=Math.max(6,Math.min(width-tipWidth-6,x/dpr+(x/dpr>width*.55?-tipWidth-12:12)))+'px';chartTip.style.top='8px';
}
function pointerPlotX(event){const rect=canvas.getBoundingClientRect();return Math.max(chartGeometry.PAD.l,Math.min(chartGeometry.PAD.l+chartGeometry.cW,(event.clientX-rect.left)*devicePixelRatio));}
function valueAtPixel(x){const g=chartGeometry;return g.min+(x-g.PAD.l)/g.cW*(g.max-g.min);}
canvas.addEventListener('pointerdown',event=>{
  if(!chartGeometry||event.button!==0)return;
  const rect=canvas.getBoundingClientRect(),y=(event.clientY-rect.top)*devicePixelRatio;
  if(y<chartGeometry.PAD.t||y>chartGeometry.PAD.t+chartGeometry.cH)return;
  const x=pointerPlotX(event);chartState.drag={start:x,end:x,pan:event.shiftKey,bounds:{min:chartGeometry.min,max:chartGeometry.max}};
  canvas.setPointerCapture(event.pointerId);canvas.focus({preventScroll:true});
});
canvas.addEventListener('pointermove',event=>{
  if(!chartGeometry)return;const x=pointerPlotX(event);
  const rect=canvas.getBoundingClientRect();chartState.hoverY=(event.clientY-rect.top)*devicePixelRatio;
  if(!chartState.drag&&(chartState.hoverY<chartGeometry.PAD.t||chartState.hoverY>chartGeometry.PAD.t+chartGeometry.cH)){chartState.hover=null;paintChartOverlay();return;}
  if(chartState.drag){
    const drag=chartState.drag;drag.end=x;
    if(drag.pan){const dx=(x-drag.start)/chartGeometry.cW*(drag.bounds.max-drag.bounds.min);chartState.bounds={min:drag.bounds.min-dx,max:drag.bounds.max-dx};updateChartRangeControls();drawChart();}
  }
  chartState.hover=valueAtPixel(x);paintChartOverlay();
});
function endChartDrag(event,cancel){
  const drag=chartState.drag;if(!drag)return;chartState.drag=null;
  if(!cancel&&!drag.pan&&Math.abs(drag.end-drag.start)>8*devicePixelRatio){chartState.bounds={min:valueAtPixel(Math.min(drag.start,drag.end)),max:valueAtPixel(Math.max(drag.start,drag.end))};chartState.hover=null;updateChartRangeControls();drawChart();}
  else paintChartOverlay();
  if(canvas.hasPointerCapture(event.pointerId))canvas.releasePointerCapture(event.pointerId);
}
canvas.addEventListener('pointerup',event=>endChartDrag(event,false));canvas.addEventListener('pointercancel',event=>endChartDrag(event,true));
canvas.addEventListener('pointerleave',()=>{if(!chartState.drag){chartState.hover=null;paintChartOverlay();}});
canvas.addEventListener('dblclick',()=>setChartRange('all'));
canvas.addEventListener('keydown',event=>{
  const g=chartGeometry;if(!g)return;
  if(event.key==='ArrowLeft'||event.key==='ArrowRight'){
    event.preventDefault();const current=chartState.hover===null?g.rows.length-1:LossChartData.nearest(g.rows,chartState.hover,chartX);
    const index=Math.max(0,Math.min(g.rows.length-1,current+(event.key==='ArrowLeft'?-1:1)));chartState.hover=chartX(g.rows[index]);paintChartOverlay();
  }else if(event.key==='Home'){event.preventDefault();setChartRange('all');}
});
document.querySelectorAll('[data-chart-range]').forEach(button=>button.addEventListener('click',()=>setChartRange(button.dataset.chartRange)));
chartNode('chart-latest').onclick=()=>setChartRange('1000');
chartNode('chart-smoothing').onchange=event=>{chartState.span=Number(event.target.value);chartNode('chart-band').disabled=!chartState.span;drawChart();};
chartNode('chart-band').onchange=event=>{chartState.band=event.target.checked;drawChart();};
chartNode('chart-axis').onchange=event=>{chartState.axis=event.target.value;chartState.bounds=null;chartState.hover=null;updateChartRangeControls();drawChart();};
chartNode('chart-metric').onchange=event=>{chartState.metric=event.target.value;chartState.locked=null;renderLossLegend();updateChartRangeControls();drawChart();};
function unlockChartY(){chartState.locked=null;updateChartRangeControls();drawChart();}
chartNode('chart-y-lock').onclick=()=>{chartState.locked=chartState.locked?null:chartGeometry?{...chartGeometry.y}:null;updateChartRangeControls();drawChart();};
chartNode('chart-clipped').onclick=unlockChartY;
const chartSettings=chartNode('chart-settings'),chartOptions=chartNode('chart-options');
function closeChartSettings(){chartSettings.hidden=true;chartOptions.setAttribute('aria-expanded','false');}
chartOptions.onclick=()=>{
  if(!chartSettings.hidden){closeChartSettings();return;}
  const rect=chartOptions.getBoundingClientRect();chartSettings.hidden=false;
  chartSettings.style.left=Math.max(8,Math.min(innerWidth-chartSettings.offsetWidth-8,rect.right-chartSettings.offsetWidth))+'px';
  chartSettings.style.top=Math.min(innerHeight-chartSettings.offsetHeight-8,rect.bottom+8)+'px';chartOptions.setAttribute('aria-expanded','true');chartNode('chart-smoothing').focus();
};
document.addEventListener('pointerdown',event=>{if(!chartSettings.contains(event.target)&&!chartOptions.contains(event.target))closeChartSettings();});
function toggleChartExpanded(){
  chartState.expanded=!chartState.expanded;document.body.classList.toggle('chart-expanded',chartState.expanded);
  chartNode('chart-expand').setAttribute('aria-pressed',String(chartState.expanded));chartNode('chart-expand').textContent=chartState.expanded?'还原图表':'放大图表';
  chartNode('chart-backdrop').hidden=!chartState.expanded;closeChartSettings();requestAnimationFrame(resizeCanvas);
  chartNode('chart-restore').hidden=!chartState.expanded;
  if(!chartState.expanded&&typeof fitPreview==='function')fitPreview();canvas.focus({preventScroll:true});
}
chartNode('chart-expand').onclick=toggleChartExpanded;chartNode('chart-backdrop').onclick=toggleChartExpanded;
chartNode('chart-restore').onclick=toggleChartExpanded;
document.addEventListener('keydown',event=>{if(event.key==='Escape'){if(!chartSettings.hidden){closeChartSettings();chartOptions.focus();}else if(chartState.expanded)toggleChartExpanded();else{chartState.hover=null;paintChartOverlay();}}});
window.addEventListener('resize',()=>{closeChartSettings();resizeCanvas();});
new ResizeObserver(resizeCanvas).observe(chartNode('chart-wrap'));
window.addEventListener('load',resizeCanvas);resizeCanvas();
