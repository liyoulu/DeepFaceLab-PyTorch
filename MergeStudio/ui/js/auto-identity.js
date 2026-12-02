/* Source-scoped automatic identity processing; editing never becomes analysis cuts. */
(function(){
  'use strict';
  const $=id=>document.getElementById(id);
  async function call(path,body){const response=await fetch('/api'+path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const data=await response.json();if(!response.ok)throw Error(data.detail||'自动处理失败');return data;}
  const labels={identity_unmatched:'身份暂未确认',identity_ambiguous:'人物归属有歧义',alignment_failed:'对齐不可靠',not_detected:'未检出可靠人脸',processing_failed:'处理未完成'};
  const stageCopy = {
    surveyPrepare: ['寻找换脸目标', '正在准备素材', '准备好后会从视频里找候选人物。'],
    surveySample: ['寻找换脸目标', '正在抽样', '短暂入镜的人可能不会出现在候选名单里。'],
    surveyCount: ['寻找换脸目标', '正在统计出镜帧数', '用出镜帧数判断最可能的主角。'],
    prepare: ['人物分析', '正在准备人物参考', '读取已选人物的参考图和换脸设置。'],
    wait: ['分析', '正在逐帧检查', '完成片段与运动模糊复核后，继续匹配人物。'],
    preflight: ['人物分析', '正在核对素材', '检查视频和当前的人物设置。'],
    analysis: ['人物分析', '正在匹配人物', '根据已选人物的参考图匹配视频中的人脸。'],
    references: ['人物分析', '正在补充参考', '从已匹配的人脸里挑选清晰画面，供后续匹配使用。'],
    neighbours: ['人物分析', '正在前后帧对照补认', '用前后已认准的帧，逐帧复认短暂没认出来的人脸。'],
    tracks: ['人物分析', '正在按出镜轨迹匹配', '结合前后画面，确认连续出现的人是谁。'],
    fallback: ['人物分析', '正在复核不确定的画面', '对照前后帧，再确认暂时没匹配上的人脸。'],
    replay: ['人物分析', '正在重新匹配', '用更新的人物参考重新检查这段视频。'],
    repair: ['人物分析', '正在修复闪脸', '尝试补全短暂漏换或匹配中断的画面。'],
    finalize: ['人物分析', '正在整理结果', '汇总已修复的画面和仍需检查的位置。']
  };
  const auto={stageCopy,busy:false,job:null,message:'',index:0,_generation:0,_context:null,_invalidJob:'',
    doc(){return window.CutEditor?.identityDocument?.();},
    asset(){return this.doc()?.assets.find(a=>a.path===App.state.videoPath);},
    key(a=this.asset()){const d=this.doc();if(!d||!a)return '';return JSON.stringify([a.path,a.totalFrames,d.identityScope,
      d.people.map(p=>[p.id,!!p.model,!!p.bindingUnresolved,p.references.map(r=>[r.key,r.embedding])]),
      App.state.detector,App.state.landmarker,MergeIdentity.settings().threshold,
      ['face_type','face_margin','detect_mode'].map(k=>App.state.config[k]),a.originalRanges||[],a.assignments||{},a.analysis?.tracks?.filter(t=>a.assignments?.[t.id]==='ignore'),
      a.path===App.state.videoPath?App.state.angleSegments||[]:a.angleSegments||[],a.path===App.state.videoPath?window.MergeIdentityFix?.ranges?.()||[]:a.identityThresholdRanges||[]]);},
    ready(a=this.asset()){const d=this.doc(),token=a?.identityPlan;return d?.automaticIdentity!==false&&!!token&&token.version!=='source-identity-1'&&token.clientContext===this.key(a)&&token.jobId!==this._invalidJob;},
    refreshAfterRepair(){
      this.changed();
      window.App?.loadFrame?.(App.state.currentFrame,{forceDetect:true});
    },
    workingCuts(a=this.asset()){try{return CutEditor.exportRanges().filter(c=>c.mode!=='original'&&(!c.assetId||c.assetId===a?.id));}catch(_){return [];}},
    blockingAll(){return this.busy&&!this._survey;},
    blocking(){return this.blockingAll();},
    eligible(){const d=this.doc();return !!d&&d.identityScope==='selected'&&d.people.some(p=>p.model)&&d.automaticIdentity!==false&&this.workingCuts().length>0;},
    primaryModel(){
      const doc=this.doc();
      if(!doc||doc.assets.length!==1||doc.people.length||doc.identityScope==='all'||!doc.clips.some(c=>c.mode!=='original'&&!c.legacyPersonMode&&!c.targetPersonIds?.length))return '';
      const library=window.MergeIdentity?._models||App.state.models||[];
      const usable=library.filter(row=>row.id&&(!row.format||row.format==='dfm'));
      const ids=[...new Set(doc.candidateModelIds?.length?doc.candidateModelIds:App.state.modelKey?[App.state.modelKey]:usable.map(row=>row.id))];
      return ids.length===1&&usable.some(row=>row.id===ids[0])?ids[0]:'';
    },
    maybeBindPrimary(){
      const model=this.primaryModel(),doc=this.doc(),asset=this.asset();
      if(!model||!asset||this.busy)return;
      const key=JSON.stringify([doc.id,asset.id,asset.path,asset.fingerprint,model]);
      const attempted=this._primaryAttempts||(this._primaryAttempts=new Set());
      if(attempted.has(key))return;
      attempted.add(key);
      return this.startSurvey(model);
    },
    async startSurvey(defaultModel=''){
      if(this.busy)return;const source=App.state.videoPath,asset=this.asset();
      if(!source||!asset)return;
      const projectId=this.doc().id, revision=CutEditor.revisionToken();
      const valid=()=>source===App.state.videoPath&&this.doc()?.id===projectId&&this.asset()?.id===asset.id;
      this.busy=true;this._percent=null;this._survey=true;this._stage='surveyPrepare';this.message='换脸目标匹配 · 正在准备…';const generation=++this._generation;this.render();
      try{
        const features=await API.getExportFeatures();if(!features.identity_plan)throw Error('当前后台不支持人物匹配，请更新换脸服务后重试');
        const data=await call('/sequence/assets',{path:source});
        if(generation!==this._generation)return;
        const document=SequenceModel.clone(this.doc()),target=document.assets.find(a=>a.path===source);
        if(data.asset.totalFrames!==target.totalFrames||target.fingerprint&&target.fingerprint!==data.asset.fingerprint)throw Error('源素材已改变，请先重新链接素材');
        Object.assign(target,data.asset,{id:target.id,analysis:target.analysis,assignments:target.assignments,originalRanges:target.originalRanges||[]});
        document.config=App.state.config;document.detector=App.state.detector;document.landmarker=App.state.landmarker;document.identityThreshold=MergeIdentity.settings().threshold;
        const job=await call('/sequence/analysis',{path:source,document,survey:true,full_survey:!!defaultModel});
        if(generation!==this._generation){await call('/sequence/analysis/'+job.id+'/cancel',{});return;}
        this.job=job.id;
        let state=job;
        while(state.status==='running'){
          this._stage=state.total?(defaultModel?'surveyCount':'surveySample'):'surveyPrepare';
          this.message=state.total?(defaultModel?'正在统计主角出镜帧数':'换脸目标匹配 · 正在抽样'):'正在核对素材…';
          this._percent=Number.isFinite(state.progress)?Math.min(99,Math.round(state.progress)):(state.total?Math.round(100*state.done/state.total):null);
          this.render();
          await new Promise(resolve=>setTimeout(resolve,700));
          if(generation!==this._generation){await call('/sequence/analysis/'+job.id+'/cancel',{});return;}
          state=await call('/sequence/analysis/'+job.id+'?summary=true');
        }
        if(state.status!=='complete')throw Error(state.error||'换脸目标匹配已取消');
        if(generation!==this._generation||!valid())return;
        const live=this.asset();
        live.identityCandidates=state.autoCandidates||[];
        if(defaultModel&&state.fullSurvey&&revision===CutEditor.revisionToken()&&this.primaryModel()===defaultModel){
          const [first,second]=live.identityCandidates;
          if(first?.faces.some(face=>Array.isArray(face.embedding)&&face.embedding.length)&&(!second||first.count>second.count)){
            if(CutEditor.bindCandidate(first,defaultModel)){
              this.message='已将模型分配给出镜帧数最多的人，可撤销';
              App.setStatus(this.message,'live');
              return;
            }
          }
        }
        CutEditor.persistIdentity?.();
        const count=live.identityCandidates.length;
        this.message=count?'找到 '+count+' 个候选人物，可在人物面板选取。':'未找到稳定的人脸，可以在当前画面手动选人。';
        App.setStatus(this.message,'live');
        App.renderFaceSection?.();
      }catch(error){if(generation!==this._generation)return;this.message=error.message;App.setStatus('换脸目标匹配失败：'+error.message,'error');}
      finally{if(generation===this._generation){this.busy=false;this.job=null;this.changed();}}
    },
    changed(){window.IdentityReview?.changed();window.CutEditor?.reviewPage?.changed(true);this.render();},
    checks(){return window.CutEditor?.reviewPage?.analysisChecks?.()||[];},
    continueChecks(checks=this.checks()){
      const ids=checks.filter(row=>!row.active).map(row=>row.id);
      if(!ids.length)return;
      void CutEditor.continueAnalysis(ids);
      CutEditor.reviewPage?.render?.();
      this.render();
    },
    startFromCard(){
      const checks=this.checks();
      if(checks.length)this.continueChecks(checks);
      if(this.busy||checks.length&&(this.asset()?.identitySummary||Array.isArray(this.asset()?.identityCandidates)))return;
      return this.eligible()?this.start():this.startSurvey();
    },
    async start(){
      if(this.busy)return;if(!this.eligible()){this.message='请先选择替换人物并绑定模型';this.render();return;}const source=App.state.videoPath;
      if(!this.workingCuts().length){this.message='当前成片的换脸处理已全部忽略';this.render();return;}
      const analysisMode=$('stage-card__analysis-mode')?.value||'full';
      this.busy=true;this._percent=null;this._survey=false;this._stage='prepare';this.message='正在准备人物参考…';this._context=null;const generation=++this._generation;this.render();
      let activeJob=null;
      const valid=()=>generation===this._generation&&source===App.state.videoPath&&(!this._context||this._context===this.key());
      try{
        const features=await API.getExportFeatures();if(!features.identity_plan)throw Error('当前后台不支持人物匹配，请更新换脸服务后重试');
        const sourceAsset=this.asset(), check=this.checks().find(row=>row.id===sourceAsset?.id);
        if(sourceAsset&&(check||!sourceAsset.originalScanVersion)&&window.CutEditor?.waitForOriginalScan){
          this._stage='wait';this.message='正在逐帧检查';this._waitingForScan=true;this.render();
          await CutEditor.waitForOriginalScan(sourceAsset,valid,!!check);
          if(!valid())return;
          this._waitingForScan=false;this._stage='prepare';this.message='正在准备人物参考…';this.render();
        }
        await MergeIdentity.prepare(this.workingCuts(),{forceSelected:true});const data=await call('/sequence/assets',{path:source});
        if(!valid())return;
        const document=SequenceModel.clone(this.doc()),asset=document.assets.find(a=>a.path===source);
        if(data.asset.totalFrames!==asset.totalFrames||asset.fingerprint&&asset.fingerprint!==data.asset.fingerprint)throw Error('源素材已改变，请先重新链接素材');
        Object.assign(asset,data.asset,{id:asset.id,analysis:asset.analysis,assignments:asset.assignments,originalRanges:asset.originalRanges||[]});
        if(document.assets.length===1)document.settings={fps:asset.fps,width:asset.width,height:asset.height};
        document.config=App.state.config;document.detector=App.state.detector;document.landmarker=App.state.landmarker;document.identityThreshold=MergeIdentity.settings().threshold;
        asset.angleSegments=App.state.angleSegments||[];asset.identityThresholdRanges=window.MergeIdentityFix?.ranges?.()||[];
        if(document.assets.length===1){document.angleSegments=asset.angleSegments;document.identityThresholdRanges=asset.identityThresholdRanges;}
        this._context=this.key();const job=await call('/sequence/analysis',{path:source,document,analysis_mode:analysisMode});activeJob=job.id;
        if(!valid()){await call('/sequence/analysis/'+job.id+'/cancel',{});return;}
        this.job=job.id;
        let state=job;
        while(state.status==='running'){
          this._stage=Object.hasOwn(stageCopy,state.phase)?state.phase:(state.total?'analysis':'preflight');
          this.message=state.phase==='tracks'?'正在按轨迹匹配人物':state.phase==='fallback'?'正在复核身份不确定的帧':state.phase==='replay'?'人物匹配 · 正在重新匹配':state.phase==='finalize'?'正在整理检查结果':state.phase==='repair'?'自动补全':state.phase==='references'?'正在选取可靠的补充参考':state.total?'人物匹配':'正在核对素材…';
          // 统一进度：后端 progress 是跨阶段尺度（analysis 0-70 / references 72 / repair 78-100），
          // 保证进度条跑满时任务真的结束（此前用 done/total 会在检测阶段就报 100%）。
          this._percent=Number.isFinite(state.progress)?Math.min(99,Math.round(state.progress))
            :(state.total&&!state.phase?Math.round(100*state.done/state.total):null);
          this.render();
          this._streamReview(true);
          await new Promise(resolve=>setTimeout(resolve,700));
          if(!valid()){await call('/sequence/analysis/'+job.id+'/cancel',{});if(generation===this._generation)this.message='人物或素材已变化，本次结果未应用';return;}
          state=await call('/sequence/analysis/'+job.id+'?summary=true');
        }
        if(state.status!=='complete')throw Error(state.error||'自动处理已取消');
        if(!valid())return;
        if(!CutEditor.attachIdentityPlan({...state.plan,clientContext:this._context},state,asset,document.settings))throw Error('分析结果保存失败');
        this._invalidJob='';this.message='已自动补全 '+state.recoveredEvents+' 处 · '+this.reviewRanges().length+' 处需要检查';
        await App.remergeFrame(App.state.currentFrame);
      }catch(error){if(activeJob)call('/sequence/analysis/'+activeJob+'/cancel',{}).catch(()=>{});if(generation!==this._generation)return;
        this.message=error.message;App.setStatus(error.message,'error');}
      finally{if(generation===this._generation){this._waitingForScan=false;this.busy=false;this.job=null;this._context=null;this.changed();}}
    },
    async cancel(silent=false){++this._generation;const job=this.job,wasBusy=this.busy;this._waitingForScan=false;this.busy=false;this.job=null;this.message=silent||!wasBusy?'':'本次自动处理已取消，未应用新结果';this.changed();if(job)try{await call('/sequence/analysis/'+job+'/cancel',{});}catch(error){App.setStatus(error.message,'error');}},
    disable(){if(this.busy)this.cancel();CutEditor.setAutomaticIdentity(false);this.message='已关闭闪脸修复。导出时仍按已绑定人物匹配；可撤销。';App.setStatus(this.message,'live');this.render();},
    reviewRanges(){const a=this.asset();return (window.IdentityReview?.pendingEvents()||[]).filter(e=>e.assetId===a?.id);},
    summary(state){
      /* 卡片只报结论：换上/保留原画的秒数来自导出口径，处数来自本次分析。 */
      let counts={frames:0,originals:0};try{counts=CutEditor.exportCounts();}catch(_){}
      const fps=Math.max(1,Number(App.state.fps)||30),original=Math.round(counts.originals/fps),swap=Math.max(0,Math.round((counts.frames-counts.originals)/fps));
      const stats=[[swap+' 秒','换脸片段'],[original+' 秒','已忽略'],[(state?.recoveredEvents||0)+' 处','已修复'],['0 处','待检查']];
      const hinted=(state?.referenceHints||[]).reduce((sum,row)=>sum+(row.count||0),0);
      // 有成簇的「像主角但认不出」的脸：去人物页补几张参考，机器逐帧重判（不整组认可）。
      if(hinted)stats.push([hinted+' 帧','像主角但认不出']);
      return {title:'分析完成',stats};
    },
    issueCount(personId){return window.IdentityReview?.count(personId)??null;},
    async preview(frame,progressId,compare=false){
      if(!this.ready())throw Error('人物匹配或自动补全尚未完成');
      const document=SequenceModel.clone(this.doc());document.config=App.state.config;document.detector=App.state.detector;document.landmarker=App.state.landmarker;
      document.identityThreshold=MergeIdentity.settings().threshold;document.angleSegments=App.state.angleSegments||[];document.identityThresholdRanges=window.MergeIdentityFix?.ranges?.()||[];
      for(const a of document.assets){if(a.path!==App.state.videoPath)delete a.identityPlan;else{a.angleSegments=document.angleSegments;a.identityThresholdRanges=document.identityThresholdRanges;}}
      const point=SequenceModel.at?.(document,frame);if(point){document.clips=document.clips.filter(c=>c.id===point.clip.id);document.assets=document.assets.filter(a=>a.id===point.asset.id);frame-=point.clip.sequenceIn;}
      try{if(!(await API.getExportFeatures()).identity_plan)throw Error('当前后台不支持人物匹配，请更新换脸服务后重试');
        return await call('/sequence/preview',{document,frame,sourceGeometry:!!progressId||compare,...(progressId?{progressId}:{})});}catch(error){this._invalidJob=this.asset().identityPlan.jobId;this.message=error.message;this.render();throw error;}
    },
    // 边跑边出：分析进行中定期拉一次复核数据，让已完成区间尽早出现在问题轨上。
    // 分析期节流到每 3 秒一次；完成后立刻刷新一次（force）拿到全集。
    _streamReview(force){
      const now=Date.now();
      if(!force&&this._lastStream&&now-this._lastStream<3000)return;
      this._lastStream=now;
      try{ window.IdentityReview?.refresh?.(); }catch(_){}
    },

    render(){
      const card=$('stage-card');
      const pending=this.reviewRanges().length;
      const asset=this.asset(), saved=asset?.identitySummary;
      const surveyed=Array.isArray(asset?.identityCandidates);
      const done=saved?this.summary(saved):surveyed?{stats:[[asset.identityCandidates.length+' 人','候选人物']]}:null;
      const checks=this.checks(), activeChecks=checks.some(row=>row.active);
      const check=checks.find(row=>row.active)||checks[0];
      const running=this.busy||activeChecks;
      const showResult=!!done&&!running&&!check;
      const showCheck=check&&(!this.busy||this._waitingForScan);
      const percent=this.busy&&!showCheck?this._percent:null;
      if(card){
        let title=App.state.videoPath?'查找视频中的人物和待检查画面':'请先打开视频';
        let detail='';
        if(showCheck){
          title=check.text;
          detail=checks.length>1?check.name+' · 共 '+checks.length+' 个素材待检查':check.name;
        }else if(this.busy){
          const [task, stage]=(stageCopy[this._stage]||stageCopy.prepare);
          title=stage;
          detail=task;
        }else if(showResult){
          title=saved&&!this.ready(asset)?'上次分析结果':'分析完成';
          detail=surveyed&&!saved?'候选人物已分析':asset?.identityPlan?.analysisMode==='light'?'轻量分析（实验）':'全量分析';
        }
        $('stage-card__name').textContent=asset?.name||'';
        $('stage-card__title').textContent=title;
        const eta=$('stage-card__eta');
        eta.textContent=detail;
        eta.hidden=!detail;
        const percentLabel=$('stage-card__percent');
        percentLabel.textContent=percent==null?'':percent+'%';
        percentLabel.hidden=percent==null;
        const progress=$('stage-card__progress');
        progress.hidden=!running;
        if(percent==null)progress.removeAttribute('aria-valuenow');
        else progress.setAttribute('aria-valuenow',String(percent));
        $('stage-card__fill').style.width=percent==null?'':percent+'%';
        card.classList.toggle('is-indeterminate',running&&percent==null);
        $('stage-card__cancel').hidden=!running;
        const start=$('stage-card__start');
        start.hidden=running||showResult||!App.state.videoPath;
        start.textContent=check?'继续分析':'开始分析';
        const analysisMode=$('stage-card__analysis-mode');
        if(analysisMode)analysisMode.hidden=running||!this.eligible();
        $('stage-card__rerun').hidden=!showResult;
        $('stage-card__review').hidden=!showResult;
        $('stage-card__body').hidden=!showResult;
        if(showResult){
          if(saved)done.stats[3]=[pending+' 处','待检查'];
          const stats=$('stage-card__stats');stats.replaceChildren();
          for(const [value,label] of done.stats){
            const item=document.createElement('div');item.className='stage-card__stat';
            const big=document.createElement('b');big.textContent=value;
            const small=document.createElement('span');small.textContent=label;
            item.append(big,small);stats.append(item);
          }
        }
      }
      // 问题轴跟随分析状态：进行中先收起，完成且有位置才出现。
      window.CutEditor?.renderIssueLane?.();
      const chip=$('auto-chip');
      if(chip){
        const percent=this.busy?this._percent:null;
        const label=this.busy?(this._waitingForScan?'人物分析排队中':'人物分析中')+(percent==null?'':' '+percent+'%')
          :activeChecks?'分析中 · 逐帧检查':checks.length?'分析待继续':pending?'分析 · '+pending+' 处待检查':done?'查看分析结果':'分析';
        chip.hidden=false;
        chip.classList.toggle('is-busy',this.busy||activeChecks);
        chip.classList.toggle('is-indeterminate',(this.busy||activeChecks)&&percent==null);
        chip.setAttribute('aria-label',label);
        chip.title=label;
        const meter=$('auto-chip-fill');if(meter)meter.style.width=percent==null?'':percent+'%';
      }
      window.App.guide?.schedule();
      window.CutEditor?.refreshOriginalScanStatus?.();
    }
  };
  window.AutoIdentity=auto;
  document.addEventListener('DOMContentLoaded',()=>{
    const chip=$('auto-chip'), card=$('stage-card');
    if(chip&&card){
      function positionCard(){
        const rect=chip.getBoundingClientRect(), width=Math.min(340,window.innerWidth-16);
        const center=rect.left+rect.width/2, left=Math.max(8,Math.min(center-width/2,window.innerWidth-width-8));
        card.style.setProperty('--analysis-popover-left',left+'px');
        card.style.setProperty('--analysis-popover-top',(rect.bottom+8)+'px');
        card.style.setProperty('--analysis-popover-arrow',(center-left)+'px');
      }
      card.addEventListener('beforetoggle',event=>{if(event.newState==='open'){auto.render();positionCard();}});
      card.addEventListener('toggle',()=>chip.setAttribute('aria-expanded',String(card.matches(':popover-open'))));
      window.addEventListener('resize',()=>{if(card.matches(':popover-open'))positionCard();});
    }
    const cancel=$('stage-card__cancel');if(cancel)cancel.onclick=()=>{
      if(auto.checks().some(row=>row.active)||CutEditor.scanning?.())CutEditor.cancelAnalysisChecks();
      void auto.cancel();
    };
    const start=$('stage-card__start');
    if(start)start.onclick=()=>void auto.startFromCard();
    const rerun=$('stage-card__rerun');if(rerun)rerun.onclick=()=>void auto.startFromCard();
    const review=$('stage-card__review');
    if(review)review.onclick=()=>{card?.hidePopover();window.CutEditor?.reviewPage?.open();};
  });
})();
