/* Diagnostics and repair previews use one persistent source-frame contract. */
(function(){
  'use strict';
  const labels={not_detected:'未检出',alignment_failed:'对齐失败',identity_unmatched:'身份未匹配',identity_ambiguous:'身份歧义',processing_failed:'处理失败',matched:'已分配模型',composited:'已合成',original:'已忽略',original_person:'已忽略人物',manual_ignored:'已忽略误检'};
  const geometryProblems=new Set(['not_detected','alignment_failed']);
  const identityProblems=new Set(['identity_unmatched','identity_ambiguous']);
  async function call(path,body){const response=await fetch('/api'+path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const data=await response.json();if(!response.ok)throw Error(data.detail||'操作失败');return data;}
  const ui={job:null,plan:null,anchor:null,undo:null,intervals:[],busy:false,_generation:0,
    create(){
      if(this.dialog)return;
      const dialog=document.createElement('dialog');dialog.className='merge-analysis';dialog.setAttribute('aria-labelledby','analysis-title');
      const close='<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:x" aria-hidden="true"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg>';
      const undo='<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:undo-2" aria-hidden="true"><path d="M9 14 4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 5.5 5.5a5.5 5.5 0 0 1-5.5 5.5H11"/></svg>';
      dialog.innerHTML=`<header class="merge-analysis__header"><h2 id="analysis-title">修复片段</h2><div class="merge-analysis__head"><button type="button" class="merge-analysis__close" data-action="undo" aria-label="撤销最近一次修复" title="撤销最近一次修复">${undo}</button><button type="button" class="merge-analysis__close" data-action="close" aria-label="关闭修复面板" title="关闭">${close}</button></div></header>`+
        '<div class="merge-analysis__body"><div class="merge-analysis__range"><div><p id="analysis-range-time" class="merge-analysis__time"></p><p id="analysis-range-frames" class="merge-analysis__meta"></p></div><button type="button" class="btn btn--quiet" data-action="adjust">在时间轴选择</button></div>'+
        '<div class="merge-analysis__compare" id="analysis-compare" hidden>'+
          '<div class="merge-analysis__versions" role="group" aria-label="对比版本">'+
            '<button type="button" class="btn btn--quiet" data-version="before" aria-pressed="true">修复前</button>'+
            '<button type="button" class="btn btn--quiet" data-version="after" aria-pressed="false">修复后</button>'+
          '</div>'+
          '<div class="merge-analysis__frames">'+
            '<button type="button" class="btn btn--quiet" data-action="frame-prev" aria-label="上一帧">‹</button>'+
            '<span class="num" id="analysis-frame-no"></span>'+
            '<button type="button" class="btn btn--quiet" data-action="frame-next" aria-label="下一帧">›</button>'+
          '</div>'+
        '</div>'+
        '<div class="merge-analysis__summary" id="analysis-summary" hidden><div class="merge-analysis__bar" id="analysis-bar" role="img"></div><p class="merge-analysis__legend" id="analysis-legend"></p></div>'+
        '<p id="analysis-status" class="merge-analysis__status" role="status" aria-live="polite"></p>'+
'<p id="analysis-recall" class="merge-analysis__status" role="status" aria-live="polite" hidden></p>'+
        '<p id="analysis-hint" class="merge-analysis__hint" hidden></p>'+
        '<div class="merge-analysis__chips" id="analysis-chips" hidden>'+
          '<button class="btn btn--quiet" data-action="continuity" title="身份判定闪了一下：前后两帧都确认是同一人时，把中间断开的几帧接上。只在 0.8 秒内、且每帧都有脸的短缺口里补，跨不过切镜和缺脸"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:arrow-left-right" aria-hidden="true"><path d="M8 3 4 7l4 4"/><path d="M4 7h16"/><path d="m16 21 4-4-4-4"/><path d="M20 17H4"/></svg>补闪断</button>'+
          '<button class="btn btn--quiet" data-action="scan" title="「身份未匹配 / 身份歧义」的这几帧：脸在、位置也对，只是分数差一点没认出来。放宽阈值再认一次；只认画面里唯一那张脸、且前后对得上才认，避免认错人"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:user-search" aria-hidden="true"><circle cx="10" cy="7" r="4"/><path d="M10.3 15H7a4 4 0 0 0-4 4v2"/><circle cx="17" cy="17" r="3"/><path d="m21 21-1.9-1.9"/></svg>再认身份</button>'+
          '<button class="btn btn--quiet" data-action="redetect" title="两种修法：五官标歪了 → 换一个标记器重新标（不用手动画框）；整帧没检出 → 只在这一帧重抽一次。要亲手拖点位，用工具栏的「五官校正」"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:scan" aria-hidden="true"><path d="M3 7V5a2 2 0 0 1 2-2h2"/><path d="M17 3h2a2 2 0 0 1 2 2v2"/><path d="M21 17v2a2 2 0 0 1-2 2h-2"/><path d="M7 21H5a2 2 0 0 1-2-2v-2"/></svg>重标五官</button>'+
        '</div>'+
        '<div id="analysis-list" class="merge-analysis__list"></div>'+
        '<div id="analysis-fallback" class="merge-analysis__actions" hidden><button type="button" class="btn btn--quiet" data-action="alignment" hidden>五官校正</button><button type="button" class="btn btn--quiet" data-action="person-review" hidden>再认身份</button></div>'+
        '<details class="merge-analysis__advanced"><summary>更多</summary><div class="merge-analysis__fields"><label class="form-label">指定人物<select id="analysis-person" class="form-input select"></select></label><label class="form-label">重标用的标记器<select id="analysis-marker" class="form-input select" title="重标五官时用哪个算法；原来那个标不上时，换一个常常就好了"><option value="insightface-2d106det">InsightFace 2D106</option><option value="3DFAN-4">3DFAN-4</option></select></label></div><div class="merge-analysis__actions"><button class="btn btn--quiet" data-action="assign">指定这段人物</button></div></details>'+
        '</div>'+
        '<footer class="merge-analysis__footer"><div class="merge-analysis__actions"><button class="btn btn--quiet" data-action="cancel" hidden>取消</button><button class="btn btn--primary" data-action="analyze">自动检查与修复</button><button class="btn" data-action="apply">应用修复</button></div></footer>';
      document.body.append(dialog);this.dialog=dialog;
      dialog.addEventListener('close',()=>{this.hideCompare();this.restoreReturn();});
      dialog.querySelectorAll('[data-version]').forEach(button=>button.onclick=()=>this.setVersion(button.dataset.version));
      dialog.querySelectorAll('[data-action]').forEach(button=>button.onclick=()=>
        button.dataset.action==='analyze'?this.toggleAutoRepair(true):this.action(button.dataset.action));
      this.controls();
    },
    syncPickers(){
      const select=document.getElementById('analysis-person');
      if(select){
        select.replaceChildren();
        MergeIdentity.people().forEach(person=>select.add(new Option(person.label,person.id)));
        if(!select.options.length)select.add(new Option('人脸库还没有人物',''));
      }
      // 重标默认取「跟检测时不同的那个」：要重标的帧本来就是当前算法标不上的。
      const marker=document.getElementById('analysis-marker');
      if(marker)marker.value=(App.state.landmarker==='insightface-2d106det')?'3DFAN-4':'insightface-2d106det';
    },
    async open(anchor,selectedRange){
      this.create();
      const path=App.state.videoPath;
      if(this._source!==path){if(this.busy&&this.job)call('/analysis/jobs/'+this.job.id+'/cancel',{}).catch(()=>{});this._generation++;this._autoRun=null;this.busy=false;this.job=null;this.plan=null;this.undo=null;this.intervals=[];this._range=null;this._jobRange=null;this._source=path;document.getElementById('analysis-list').replaceChildren();}
      if(!this.dialog.open){if(!this._return)this.captureReturn();this.dialog.showModal();}
      this.syncPickers();
      if(this.busy){this.message('任务正在运行，完成或取消后可诊断其他片段');return false;}
      if(JSON.stringify(this.anchor)!==JSON.stringify(anchor||null))this.plan=null;
      this.anchor=anchor?.frame!==undefined?anchor:null;
      const selected=selectedRange||window.CutEditor?.selectedRange();
      let range=anchor&&(!selected||anchor.frame<selected.start||anchor.frame>selected.end)?{start:anchor.frame,end:anchor.frame}:selected;
      const fps=App.state.sourceFps||App.state.fps||30;
      const limit=Math.max(1,Math.ceil(fps*10));
      let narrowed=false;
      if(range&&range.end-range.start+1>limit){
        const frame=window.CutEditor?.sourceFrame?.(App.state.currentFrame)??App.state.currentFrame;
        const middle=Math.max(range.start,Math.min(range.end,frame));
        const start=Math.max(range.start,Math.min(range.end-limit+1,middle-Math.floor(limit/2)));
        range={start,end:start+limit-1};
        narrowed=true;
      }
      const project=window.CutEditor?.document?.();
      this._clipId=selected?.clipId||(project&&window.SequenceModel?.at(project,App.state.currentFrame)?.clip?.id)||null;
      this.setRange(path?range:null);
      this._compareFrame=this._range?.start??App.state.currentFrame;
      this.hideCompare();
      if(this.plan?.status==='complete'&&path)this.showCompare();
      if(!path||!this._range){this.message('');this.controls();return false;}
      this.message(narrowed?'已选取播放头附近的 10 秒。可在时间轴重新定位问题。':'只检查上面所示的片段。');this.controls();
      try{await this.restoreUndo(path);}catch(error){if(this._source===path)this.message(error.message);}
      return path===App.state.videoPath;
    },
    async diagnoseRange(range){
      if(!range||range.end===null)return;
      const source=App.state.videoPath;
      if(await this.open(null,range)&&source===App.state.videoPath&&!this.busy)return this.toggleAutoRepair(true);
    },
    /* 同帧对比：原片窗不动，合成窗按版本切换；只换图，不换布局。 */
    setVersion(version,silent){
      const next=version==='after'?'after':'before';
      if(next==='after'&&(!this._canCompareAfter||!this.plan)){
        if(!silent)this.message('当前服务尚不能预览这份修复预案');
        return;
      }
      this.version=next;
      const host=document.getElementById('analysis-compare');
      if(host)host.querySelectorAll('[data-version]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.version===next)));
      this.dialog?.classList.add('merge-analysis--compare');
      if(!silent)void this.applyComparePreview();
    },

    async showCompare(){
      const host=document.getElementById('analysis-compare');
      if(!host)return;
      const after=host.querySelector('[data-version="after"]');
      const project=!!window.WorkspaceProject?.active?.();
      const capability={};this._compareCapability=capability;
      this._canCompareAfter=false;
      if(after){
        after.disabled=true;
        after.title=project?'正在检查后台的修复预览能力':'修复后预览需要项目模式（导入视频后自动开启）';
      }
      this._compareFrame=this.range()?.start??App.state.currentFrame;
      host.hidden=false;
      this.setVersion('before',true);
      void this.applyComparePreview();
      if(!project||!after)return;
      const features=await window.API?.getExportFeatures?.().catch(()=>({}));
      if(this._compareCapability!==capability)return;
      this._canCompareAfter=!!features?.repair_preview;
      after.disabled=!this._canCompareAfter;
      after.title=this._canCompareAfter?'':'当前后台不支持修复后预览，请重新启动换脸服务';
    },

    hideCompare(){
      const host=document.getElementById('analysis-compare');
      if(host)host.hidden=true;
      this.dialog?.classList.remove('merge-analysis--compare');
      this.version='before';
      this._compareRequest=null;
      this._compareCapability=null;this._canCompareAfter=false;
      const buttons=host&&host.querySelectorAll('[data-version]');
      if(buttons)buttons.forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.version==='before')));
    },

    async stepFrame(delta){
      const range=this.range();if(!range)return;
      const next=Math.max(range.start,Math.min(range.end,this._compareFrame+delta));
      if(next===this._compareFrame)return;
      this._compareFrame=next;
      await this.applyComparePreview();
    },

    async applyComparePreview(){
      const label=document.getElementById('analysis-frame-no');
      if(label)label.textContent=String(this._compareFrame??'');
      if(!this.range())return;
      const editor=window.CutEditor;
      const sequence=this._clipId
        ?editor?.sequenceFrameInClip?.(this._compareFrame,this._clipId)
        :editor?.sequenceFrame?.(this._compareFrame);
      if(!Number.isInteger(sequence)){this.message('这一帧已不在成片里');return;}
      const repair=this.version==='after'&&this.plan?{job:this.job?.id,plan:this.plan.id}:null;
      if(repair&&!(repair.job&&repair.plan))return;
      const request={};this._compareRequest=request;
      try{
        const ok=await App.seekFrame(sequence,false,{repairComparison:true,...(repair?{repairPreview:repair}:{})});
        if(ok===false&&this._compareRequest===request&&this.dialog?.open)
          this.message('预览未能刷新，请检查修复预案后重试');
      }catch(error){if(this._compareRequest===request&&this.dialog?.open)this.message(error.message);}
    },

    /* 修复入口的位置记录与恢复：只在面板真的关掉时回位，不打断用户正在做的对比。 */
    captureReturn(){
      const d=window.CutEditor?.document?.();
      const point=d&&window.SequenceModel?.at(d,App.state.currentFrame);
      this._return={
        projectId:d?.id||'',
        path:App.state.videoPath||'',
        clipId:point?.clip?.id||'',
        fingerprint:point?.asset?.fingerprint||'',
        selectedId:window.CutEditor?.selectedId?.()||null,
        sequenceFrame:App.state.currentFrame,
        sourceFrame:window.CutEditor?.sourceFrame?.(App.state.currentFrame),
        revision:window.CutEditor?.revisionToken?.(),
        zoom:App.state.zoom,
        scrollLeft:document.getElementById('track-scrollbar')?.scrollLeft??null,
        focusId:document.activeElement?.id||null
      };
    },

    restoreReturn(){
      const snapshot=this._return;this._return=null;
      const logic=window.App?.RepairReturn;
      const d=window.CutEditor?.document?.();
      if(!snapshot||!logic||!d||(d.id||'')!==snapshot.projectId||App.state.videoPath!==snapshot.path)return false;
      const clipExists=d.clips.some(c=>c.id===snapshot.clipId);
      if(!clipExists)return false;
      const clip=window.SequenceModel?.layout(d).find(row=>row.id===snapshot.clipId);
      const clipEnd=clip?clip.sequenceOut-1:null;
      const asset=d.assets.find(asset=>asset.id===clip?.assetId);
      if(!asset||asset.path!==snapshot.path||(asset.fingerprint||'')!==snapshot.fingerprint)return false;
      let movedFrame=window.CutEditor.sequenceFrameInClip?.(snapshot.sourceFrame,snapshot.clipId)??null;
      if(clip&&snapshot.sourceFrame<clip.sourceIn)movedFrame=clip.sequenceIn;
      if(clip&&snapshot.sourceFrame>=clip.sourceOut)movedFrame=clipEnd;
      const decision=logic.decide(snapshot,{
        projectId:d.id,path:App.state.videoPath,clipExists,
        revision:window.CutEditor.revisionToken?.(),
        movedFrame,
        clipStart:clip?.sequenceIn,clipEnd
      });
      if(!decision.restore)return false;
      if(snapshot.selectedId)window.CutEditor.selectReviewClip?.(snapshot.selectedId);
      else window.CutEditor.clearSelection?.();
      if(Number.isFinite(snapshot.zoom))App.state.zoom=snapshot.zoom;
      void App.seekFrame(decision.frame);
      if(Number.isFinite(snapshot.zoom))window.Timeline?.updateZoom?.(snapshot.zoom,App.state.totalFrames,decision.frame);
      const sb=document.getElementById('track-scrollbar');
      if(sb&&snapshot.scrollLeft!=null)sb.scrollLeft=snapshot.scrollLeft;
      if(snapshot.focusId){const el=document.getElementById(snapshot.focusId);if(el&&el.focus)el.focus({preventScroll:true});}
      return true;
    },

    async openRepair(range=window.CutEditor?.selectedRange?.()){
      if(!range){App.setStatus('请先在时间轴选中要修复的片段','live');return false;}
      if(range.assetId&&window.CutEditor?.currentAsset?.()?.id!==range.assetId){
        await App.seekFrame(range.sequenceStart);
        if(window.CutEditor?.currentAsset?.()?.id!==range.assetId)return false;
      }
      return this.open(null,range);
    },
    async toggleAutoRepair(enabled){
      if(!enabled){this._autoRun=null;this.controls();if(this.busy)await this.action('cancel');return;}
      const run={};this._autoRun=run;this.controls();
      try{
        const analyzed=await this.action('analyze');
        if(analyzed&&this._autoRun===run&&this.job?.status==='complete'){
          const geometry=this.intervals.some(row=>geometryProblems.has(row.status));
          await this.action(geometry?'redetect':'continuity');
          if(this._autoRun===run)this._attempted=true;
        }
      }finally{
        if(this._autoRun===run)this._autoRun=null;
        this.controls();
      }
    },
    stamp(frame){const ms=Math.round(frame/(App.state.fps||30)*1000);return [Math.floor(ms/3600000),Math.floor(ms/60000)%60,Math.floor(ms/1000)%60].map(n=>String(n).padStart(2,'0')).join(':')+'.'+String(ms%1000).padStart(3,'0');},
    setRange(range){
      const valid=range&&Number.isInteger(range.start)&&Number.isInteger(range.end)&&range.start>=0&&range.end>=range.start&&range.end<(window.CutEditor?.sourceTotal?.()||App.state.totalFrames);
      const next=valid?{start:range.start,end:range.end}:null;
      if(JSON.stringify(next)!==JSON.stringify(this._range)){
        this._attempted=false;
        this.plan=null;
        if(!next||!this._jobRange||next.start<this._jobRange.start||next.end>this._jobRange.end){this.job=null;this._jobRange=null;this.intervals=[];document.getElementById('analysis-list').replaceChildren();window.MergeIdentityFixScores=null;this.paintTrack();}
      }
      this._range=next;
      if(!this.plan)this.hideCompare();
      const time=document.getElementById('analysis-range-time');
      time.textContent=next?this.stamp(next.start)+' — '+this.stamp(next.end+1):(App.state.videoPath?'先在时间轴设置入点和出点':'尚未打开视频');
      time.classList.toggle('is-empty',!next);
      document.getElementById('analysis-range-frames').textContent=next?((next.end-next.start+1)/(App.state.fps||30)).toFixed(2)+' 秒 · '+(next.end-next.start+1)+' 帧 · 帧 '+next.start+'–'+next.end:'';
      this.controls();
    },
    async restoreUndo(source){const state=await call('/repairs/state?video_path='+encodeURIComponent(source));if(source!==App.state.videoPath)return;this.undo=state.operation_id?{...state,video_path:source}:null;this.controls();},
    range(){const range=this._range;if(this._source!==App.state.videoPath||!range||range.end>=(window.CutEditor?.sourceTotal?.()||App.state.totalFrames))throw Error('请返回时间轴重新选择要验的片段');return {...range};},
    message(text){document.getElementById('analysis-status').textContent=text;},
    controls(){if(!this.dialog)return;const ready=this.job?.status==='complete'&&!!this._range,applyable=this.plan?.status==='complete'&&!!this.plan.affected_frames;this.dialog.querySelectorAll('input,select').forEach(input=>input.disabled=this.busy);const cancel=this.dialog.querySelector('[data-action="cancel"]');if(cancel)cancel.hidden=!this.busy;const chips=document.getElementById('analysis-chips');if(chips)chips.hidden=true;
      const hint=document.getElementById('analysis-hint');
      if(hint){const pre=!!this._range&&!ready&&!this.busy;hint.hidden=!pre;if(pre)hint.textContent='先自动检查并生成修复预案。还有问题时，会显示对应的手动工具。';}const footer=this.dialog.querySelector('.merge-analysis__footer');if(footer)footer.hidden=!this._range;this.dialog.querySelectorAll('[data-action]').forEach(button=>{const action=button.dataset.action;button.disabled=action==='close'?false:action==='cancel'?!this.busy:action==='apply'?this.busy||!applyable:action==='undo'?this.busy||!this.undo:action==='assign'?this.busy||!ready||!this.anchor||this.anchor.frame<this._range.start||this.anchor.frame>this._range.end||!document.getElementById('analysis-person').options.length:['continuity','redetect','scan'].includes(action)?this.busy||!ready:action==='adjust'?this.busy||!App.state.videoPath:this.busy||!this._range;});this.dialog.querySelector('[data-action="analyze"]').classList.toggle('btn--primary',!applyable);this.dialog.querySelector('[data-action="apply"]').classList.toggle('btn--primary',applyable);
      const unresolved=this._attempted&&ready&&(!applyable||this.plan.unresolved?.length);
      const unresolvedFrames=applyable?(this.plan.unresolved||[]).map(row=>row.frame):null;
      const stillNeeds=problems=>this.intervals.some(row=>problems.has(row.status)&&
        (!unresolvedFrames||unresolvedFrames.some(frame=>row.start<=frame&&frame<=row.end)));
      const alignment=this.dialog.querySelector('[data-action="alignment"]');
      const person=this.dialog.querySelector('[data-action="person-review"]');
      alignment.hidden=!(unresolved&&stillNeeds(geometryProblems));
      person.hidden=!(unresolved&&stillNeeds(identityProblems));
      document.getElementById('analysis-fallback').hidden=alignment.hidden&&person.hidden;
      this.dialog.querySelector('.merge-analysis__advanced').hidden=!(unresolved||this.anchor&&ready);
      const analyze=this.dialog.querySelector('[data-action="analyze"]'),apply=this.dialog.querySelector('[data-action="apply"]');
      if(analyze)analyze.title=this.busy?'任务进行中':(!this._range?(App.state.videoPath?'先在时间轴设置入点和出点':'先导入视频'):'检查这段哪里没换上');
      if(apply)apply.title=applyable?'把预案写进成片':'先跑一种修复，等预案算完';},
    async action(name){
      if(name==='frame-prev'){void this.stepFrame(-1);return;}
      if(name==='frame-next'){void this.stepFrame(1);return;}
      if(name==='close'){this.dialog.close();return;}
      if(name==='adjust'){this._return=null;this.dialog.close();window.CutEditor?.setEnabled(true);document.querySelector('.cut-segment[aria-pressed="true"]')?.focus({preventScroll:true});return;}
      if(name==='cancel'){this._autoRun=null;this._generation++;const job=this.job;this.job=null;this.plan=null;this.busy=false;this.controls();if(job)try{await call('/analysis/jobs/'+job.id+'/cancel',{});}catch(error){this.message(error.message);return;}this.message('已取消修复');return;}
      if(this.busy)return;
      if(name==='person-review')return this.action('scan');
      if(name==='alignment'){
        const issue=this.intervals.find(row=>geometryProblems.has(row.status));
        const pending=this.plan?.unresolved?.find(row=>this.intervals.some(interval=>
          geometryProblems.has(interval.status)&&interval.start<=row.frame&&row.frame<=interval.end));
        if(issue&&(await App.seekSourceFrame(pending?.frame??issue.start))===false)return;
        return window.MergeAlignment?.open();
      }
      this.busy=true;this.controls();const source=App.state.videoPath,generation=++this._generation;
      const valid=()=>source===App.state.videoPath&&generation===this._generation;
      try{
        if(name==='analyze'){
          const range=this.range(),cuts=(App.state.cutSegments||[]).filter(s=>s.start<=range.end&&s.end>=range.start),identity=await MergeIdentity.prepare(cuts,{allowEmpty:true});
          if(!valid())return;
          this._context=JSON.stringify([App.state.videoPath,App.state.config,App.state.detector,App.state.landmarker,App.state.faceModelMap,MergeIdentity.settings(),App.state.faceDatabase,App.state.cutSegments]);
          const settings={...range,...identity,cut_segments:cuts,video_path:source,scope:MergeIdentity.settings().scope,identity_threshold:MergeIdentity.settings().threshold,detector:App.state.detector,landmarker:App.state.landmarker,config:App.state.config};
          this.plan=null;this.job=null;this.intervals=[];document.getElementById('analysis-list').replaceChildren();this.paintSummary(null);this.paintTrack();this._jobRange={...range};
          let job=await call('/analysis/jobs',settings);
          if(!valid()){call('/analysis/jobs/'+job.id+'/cancel',{}).catch(()=>{});return;}this.job=job;
          do{if(!valid())return;this.message(job.total?'诊断中 '+job.done+' / '+job.total+' 帧':'正在核对源视频…');await new Promise(r=>setTimeout(r,600));if(!valid())return;job=await call('/analysis/jobs/'+job.id);if(!valid())return;this.job=job;}while(job.status==='running');
          if(this.job.status!=='complete')throw Error(this.job.error||'诊断已取消');
          const data=await call('/analysis/jobs/'+this.job.id+'/intervals');if(!valid())return;this.intervals=data.intervals;this.render();this.publishIdentityScores();
          this.paintSummary(this.job.summary);
          this.showRecall();
          const auto=this.job.auto_summary;
          this.message(auto?(auto.assigned?'已认出主要人物（'+auto.size+' 帧为同一人），'+auto.assigned+' 帧已分配模型':'已认出主要人物（'+auto.size+' 帧），但未选择换脸模型'):'');
        }else if(['continuity','redetect','assign','scan'].includes(name)){
          const range=this.range(),request={...range,operation:name,landmarker:document.getElementById('analysis-marker').value};
          if(name==='assign'){
            const identity=await MergeIdentity.prepare([{...range,person_mode:'multi'}]),pid=document.getElementById('analysis-person').value;
            const reference=Object.keys(identity.face_db).find(k=>identity.face_db[k].person_id===pid);
            if(!reference)throw Error('请先为此人物添加参考并绑定模型');
            Object.assign(request,{anchor_frame:this.anchor.frame,face_idx:this.anchor.face,person_id:pid,model_id:identity.face_model_map[reference]});
          }
          const jobId=this.job.id;
          let plan=await call('/analysis/jobs/'+jobId+'/repair-preview',request);
          if(!valid()){void call('/analysis/jobs/'+jobId+'/cancel',{}).catch(()=>{});return;}
          while(plan.status==='running'){
            this.message('正在计算修复预案，尚未应用…');await new Promise(r=>setTimeout(r,600));if(!valid())return;
            plan=await call('/analysis/jobs/'+jobId+'/plans/'+plan.id);if(!valid())return;
          }
          this.plan=plan;
          if(this.plan.status!=='complete')throw Error(this.plan.error||'预检已取消');
          const models=await MergeIdentity.models(),modelNames=(this.plan.models||[]).map(id=>models.find(m=>m.id===id)?.name||id);
          const verb={continuity:'补闪断',redetect:'补漏检帧',scan:'捞回低分帧',assign:'指定人物'}[name]||'修复';
          this.message(verb+'：'+this.plan.affected_frames+' 帧可修复 · '+this.plan.unresolved.length+' 帧仍未确认'+(name==='assign'&&document.getElementById('analysis-person').selectedOptions[0]?' · '+document.getElementById('analysis-person').selectedOptions[0].textContent:'')+(modelNames.length?' · 模型 '+modelNames.join('、'):'')+(this.plan.affected_frames?' — 确认后点「应用修复」':''));
          this.showCompare();
        }else if(name==='apply'){
          if(!valid())return;
          if(this._context!==JSON.stringify([App.state.videoPath,App.state.config,App.state.detector,App.state.landmarker,App.state.faceModelMap,MergeIdentity.settings(),App.state.faceDatabase,App.state.cutSegments]))throw Error('片段、人物、模型或参数已改变，请重新诊断');
          this.undo=await call('/repairs/'+this.job.id+'/'+this.plan.id+'/apply',{});this.undo.video_path=source;this.plan=null;this.message('修复已应用 · '+this.undo.affected_frames+' 帧 · 可撤销');this.hideCompare();
          if(valid()){window.AutoIdentity?.refreshAfterRepair?.();this.dialog.close();}
        }else if(name==='undo'){
          await call('/repairs/undo',this.undo);await this.restoreUndo(source);this.plan=null;this.message('已撤销最近一次修复');App.loadFrame(App.state.currentFrame,{forceDetect:true});
          if(valid())window.AutoIdentity?.refreshAfterRepair?.();
        }
        return true;
      }catch(error){if(valid()){this.message(error.message);App.setStatus(error.message,'error');}}
      finally{if(valid()){this.busy=false;this.controls();}}
    },
    paintSummary(summary){
      const box=document.getElementById('analysis-summary'),bar=document.getElementById('analysis-bar'),legend=document.getElementById('analysis-legend');
      if(!box||!bar||!legend)return;
      const entries=Object.entries(summary||{}).filter(([,count])=>count>0).sort((a,b)=>b[1]-a[1]);
      if(!entries.length){box.hidden=true;bar.replaceChildren();legend.textContent='';return;}
      box.hidden=false;bar.replaceChildren();legend.textContent=entries.map(([key,count])=>(labels[key]||key)+' '+count).join(' · ');
      bar.setAttribute('aria-label',legend.textContent);
      entries.forEach(([key,count])=>{const seg=document.createElement('span');seg.className='merge-analysis__bar-seg';seg.dataset.state=key;seg.style.flexGrow=String(count);seg.title=(labels[key]||key)+' · '+count+' 帧';bar.append(seg);});
    },
    render(){
      const list=document.getElementById('analysis-list');list.replaceChildren();
      this.intervals.forEach(row=>{
        const button=document.createElement('button');button.type='button';button.className='merge-analysis__item';
        const dot=document.createElement('span');dot.className='merge-analysis__dot';dot.dataset.state=row.status;
        const text=document.createElement('span');text.className='merge-analysis__item-text';text.textContent=row.label;
        const time=document.createElement('span');time.className='merge-analysis__item-time';time.textContent=this.stamp(row.start)+' — '+this.stamp(row.end+1);
        button.append(dot,text,time);
        button.title='帧 '+row.start+'–'+row.end;
        button.onclick=()=>{if(this.busy)return;this.setRange(row);App.seekSourceFrame(row.start);};
        list.append(button);
      });
      this.paintTrack();
    },
    paintTrack(){
      const track=document.querySelector('#track-faces .track-inner');if(!track)return;
      track.querySelectorAll('.analysis-segment').forEach(el=>el.remove());
      if(this._source!==App.state.videoPath||!this.intervals.length)return;
      // 全部均为未匹配 = 参考问题（没设/选错），不能画成整段红。
      if(!this.intervals.some(row=>row.status==='matched')){
        this.message('没有可比对的参考人脸：请指定参考，或确认参考是否选错。');
        return;
      }
      const total=Math.max(1,App.state.totalFrames||1);
      (window.CutEditor?.projectRanges?.(this.intervals)||this.intervals).forEach(row=>{const el=document.createElement('span');el.className='analysis-segment';el.dataset.state=row.status;el.title=row.label+' '+row.start+'–'+row.end;el.style.left=(100*row.start/total)+'%';el.style.width=(100*(row.end-row.start+1)/total)+'%';track.append(el);});
    },
    publishIdentityScores(){
      // 分数本来就在诊断结果里（intervals[·].score），这里只是把它展开成
      // 逐帧形式交给身份修复弹窗；没分数的段不似会参与推荐。
      const api=window.CutSegments;
      const rows=(api&&api.identityScores)?api.identityScores(this.intervals):[];
      window.MergeIdentityFixScores=rows.length?rows:null;
    },
    async showRecall(){
      const box=document.getElementById('analysis-recall');if(!box)return;
      box.hidden=true;box.replaceChildren();
      if(!this.job||this.job.status!=='complete')return;
      let data=null;
      try{data=await call('/analysis/jobs/'+this.job.id+'/recall');}catch(_){return;}
      const auto=(data&&data.auto?data.auto.length:0),review=(data&&data.review?data.review.length:0);
      if(!auto&&!review)return;
      box.hidden=false;
      box.textContent='断裂 '+(auto+review)+' 帧 · 可自动接回 '+auto+' 帧 · 需确认 '+review+' 帧 ';
      const ranges=(data&&data.ranges)||[];
      if(!ranges.length)return;
      const btn=document.createElement('button');
      btn.type='button';btn.className='btn btn--quiet';
      btn.textContent='应用局部阈值';
      btn.title='只对可自动接回的帧降低阈值，其余帧不变';
      btn.onclick=()=>{
        if(!window.MergeIdentityFixApply)return;
        window.MergeIdentityFixApply(ranges.map(r=>({start:r.start,end:r.end})),ranges[0].threshold);
        btn.disabled=true;btn.textContent='已应用';
      };
      box.append(btn);
    }
  };
  window.MergeAnalysis=ui;
  document.addEventListener('DOMContentLoaded',()=>{
    document.getElementById('cut-repair')?.addEventListener('click',()=>ui.openRepair().catch(error=>App.setStatus(error.message,'error')));
    document.getElementById('track-faces')?.addEventListener('contextmenu',event=>{event.preventDefault();const range=window.CutEditor?.selectedRange(),scanning=window.CutEditor?.scanning?.();window.Timeline._showContextMenu(event.clientX,event.clientY,[
      {label:range?'修复此片段':'修复此片段（请先选择片段）',disabled:!range,action:()=>ui.openRepair(range)},
      // 原工具栏按钮退役：素材级动作归入人脸轨右键。
      {label:scanning?'正在查找无脸区间':'重新查找无脸区间',disabled:scanning||!window.CutEditor?.sourceTotal?.(),action:()=>window.CutEditor?.scanOriginal?.()}
    ]);});
  });
})();
