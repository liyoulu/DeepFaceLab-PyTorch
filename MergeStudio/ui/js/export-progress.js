/* Presentation model: percentages and ETA describe the current phase only.
   No equal weighting of phases: their costs differ by model, hardware and video. */
(function(root){
  'use strict';
  var names=['读取画面','检测人脸','识别人物','换脸','生成遮罩','融合画面','编码视频'];
  function duration(seconds){
    if(seconds<60)return Math.max(1,Math.ceil(seconds))+' 秒';
    if(seconds<3600)return Math.ceil(seconds/60)+' 分钟';
    return Math.floor(seconds/3600)+' 小时 '+Math.ceil(seconds%3600/60)+' 分钟';
  }
  function Tracker(){this.key='';this.samples=[];}
  Tracker.prototype.present=function(data,now){
    now=now??Date.now()/1000;
    var stage=Math.max(0,Math.min(6,Number(data.stage)||0)),p=Math.max(0,Math.min(1,Number(data.progress)||0));
    var complete=!data.running&&data.message==='Complete';
    var failed=!data.running&&!complete;
    var finalizing=data.running&&(data.phase==='finalizing'||stage===6&&p>=1);
    var key=[data.job_id,data.scope,stage].join('|');
    if(key!==this.key||p<(this.samples.at(-1)?.p??0)){this.key=key;this.samples=[];}
    var known=data.progress_known!==false&&!finalizing;
    if(data.running&&known&&(!this.samples.length||p!==this.samples.at(-1).p))this.samples.push({t:now,p:p});
    this.samples=this.samples.filter(s=>now-s.t<=45).slice(-20);
    var eta='',samples=this.samples,first=samples[0],last=samples.at(-1);
    // Only estimate a moving phase after enough observed work. Stalled phases
    // lose their estimate rather than counting down to a fictional finish time.
    if(data.running&&known&&p>.05&&p<.97&&samples.length>=4&&last.t-first.t>=12&&now-last.t<8){
      var rates=samples.slice(1).map((s,i)=>(s.p-samples[i].p)/(s.t-samples[i].t)).filter(n=>n>0&&Number.isFinite(n));
      var mean=rates.reduce((a,b)=>a+b,0)/rates.length;
      var spread=Math.sqrt(rates.reduce((n,r)=>n+(r-mean)**2,0)/rates.length)/mean;
      var remaining=(1-p)/((last.p-first.p)/(last.t-first.t));
      if(spread<.5&&remaining>0&&remaining<86400)eta='本阶段预计剩余 '+duration(remaining);
    }
    var skipped=data.scope_kind==='original';
    return {stage:stage,complete:complete,failed:failed,finalizing:finalizing,known:known,
      percent:complete?'100%':failed?'已停止':finalizing?'收尾中':known?Math.floor(p*100)+'%':'处理中',
      fraction:complete?1:p,eta:complete?'文件已就绪':failed?'可展开详情查看原因':finalizing?'正在写入、拼接或校验文件':!known?'此阶段暂无可靠时间预估':eta||'剩余时间估算中',
      title:complete?'导出完成':failed?'导出未完成':'正在导出视频',
      phase:complete?'视频已导出':failed?'任务已停止':finalizing?'正在完成文件写入':names[stage],
      scope:data.scope||'',summary:complete?'所有处理阶段已完成':skipped?'原画片段已跳过人脸处理':(data.scope?'当前片段 · ':'')+(stage?'前 '+stage+' 个处理阶段已完成':'准备开始处理'),
      states:names.map((_,i)=>complete?'complete':skipped&&i<6?'skipped':i<stage?'complete':i===stage?'active':'pending')};
  };
  root.ExportProgress={Tracker:Tracker,names:names};
})(typeof window==='undefined'?globalThis:window);
