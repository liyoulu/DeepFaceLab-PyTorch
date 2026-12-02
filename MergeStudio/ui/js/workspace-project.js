/* Project ownership and source activation inside the supported main workspace. */
(function(){
  'use strict';
  const S=window.SequenceModel,$=id=>document.getElementById(id);
  const request=async(path,body,method=body===undefined?'GET':'POST',signal)=>{
    const options=body===undefined?{method}:{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)};
    if(signal)options.signal=signal;
    const response=await fetch('/api'+path,options);
    let data;
    try{data=await response.json();}catch(_){const error=Error('请求失败（'+response.status+'）');error.status=response.status;throw error;}
    if(!response.ok){
      const error=Error(typeof data.detail==='string'?data.detail:'请求失败（'+response.status+'）');
      error.status=response.status;
      throw error;
    }
    return data;
  };
  let owned=false,serialized='',saved='',saving=null,selection=Promise.resolve(),previewEpoch=0,navigationEpoch=0,nativeRun=0,playing=false,loading=false,nativeAbort=null,previewAbort=null;
  let audioContext=null,gain=null,saveTimer=null;
  const documentNow=()=>CutEditor.document(),copy=()=>S.clone(documentNow());
  const pathKey=path=>String(path||'').replace(/\\/g,'/').toLowerCase();
  const recentMs=7*24*60*60*1000;
  function remember(d){if(d.assets.length!==1)return;localStorage.setItem('ms-video-project:'+pathKey(d.assets[0].path),JSON.stringify({id:d.id,updated:Date.now()}));}
  function matches(d,path){return d?.assets?.length===1&&pathKey(d.assets[0].path)===pathKey(path);}
  async function recentDocument(path){
    let row;try{row=JSON.parse(localStorage.getItem('ms-video-project:'+pathKey(path))||'null');}catch(_){}
    if(row?.id&&Date.now()-row.updated<recentMs){
      try{const raw=localStorage.getItem('ms-project-draft:'+row.id);if(raw){const value=await request('/projects/validate',{document:JSON.parse(raw).document});if(matches(value.document,path)&&!value.changedAssets.length)return {...value,draft:true};}}catch(_){}
      try{const value=await request('/projects/'+row.id);if(matches(value.document,path)&&!value.changedAssets.length)return value;}catch(_){}
    }
    // Existing disk projects predate the per-video index. Only recent, single-video
    // projects with an unchanged source qualify for automatic recovery.
    const listing=await request('/projects');
    for(const item of listing.projects||[]){if(Date.now()-item.updated*1000>recentMs)break;try{const value=await request('/projects/'+item.id);if(matches(value.document,path)&&!value.changedAssets.length)return value;}catch(_){}}
    return null;
  }
  const safe=fn=>Promise.resolve().then(fn).catch(error=>{App.setStatus(error.message,'error');$('project-message').textContent=error.message;});
  const project={restoring:true,replacing:false,
    active(){return owned;},
    current(){return owned?documentNow():null;},
    async create(name, options={}) {
      const d=S.empty();
      Object.assign(d,{name,config:S.clone(App.state.config),peoplePolicyVersion:1,identityScope:'selected'});
      await this.switchTo(d,[],options);
      return d.id;
    },
    async createFromVideo(name, source, sourceIn=0, sourceOut=source.totalFrames) {
      const doc=S.empty(), id=S.id();
      const asset={...source,id,analysis:null,assignments:{}};
      const clip={id:S.id(),assetId:id,name:asset.name,sourceIn,sourceOut,mode:'inherit',volume:1,muted:false,targetPersonIds:[],config:{}};
      doc.settings={fps:asset.fps,width:asset.width-asset.width%2,height:asset.height-asset.height%2};
      clip.durationFrames=S.duration(asset,sourceIn,sourceOut,doc.settings);
      Object.assign(doc,{name,config:S.clone(App.state.config),peoplePolicyVersion:1,identityScope:'selected',assets:[asset],clips:[clip]});
      const result=await this.switchTo(doc,[],{draft:true});
      if (documentNow().id!==doc.id) return false;
      await this.save();
      return result!==false;
    },
    async importVideo(name, path, mode, upload, range) {
      if (this.importing) throw Error('请等待当前视频导入完成');
      this.importing=true;
      try {
        if (!owned && mode==='reference' && !upload && !range) {
          return await App.selectVideo(name,path,{importing:true});
        }
        const fresh=owned?null:S.empty();
        const id=fresh?.id||documentNow().id;
        if (upload) path=(await upload(id)).path;
        const result=await request('/sequence/assets',{path,projectId:id,mode});
        if (fresh) {
          Object.assign(fresh,{name,config:S.clone(App.state.config),peoplePolicyVersion:1,identityScope:'selected'});
          await this.switchTo(fresh,[],{importing:true});
        }
        if (documentNow().id!==id) throw Error('项目已切换，视频未加入');
        if (!CutEditor.appendAsset(result.asset,range)) throw Error('素材未能追加');
        $('app').classList.add('has-workspace');
        App.rememberVideo?.(result.asset.path);
        this.changed();
        await this.save();
        if (result.move) {
          try { await request('/projects/'+id+'/finish-media-move',result.move); }
          catch (error) { throw Error('项目已保存副本，未能移除原文件：'+error.message); }
        }
        void CutEditor.queueOriginalScans?.(this.missing);
        return true;
      } finally {
        this.importing=false;
      }
    },
    canPreviewModels(){return !!App.state.modelKey||documentNow().people.some(p=>p.model);},
    async requireBackend(){if(!(await API.getExportFeatures()).workspace_project)throw Error('当前后台尚未加载主界面项目功能，请更新换脸服务后重试；旧剪辑和草稿已保留');},
    capture(){if(!owned)return;const d=documentNow(),a=CutEditor.currentAsset();d.config=S.clone(App.state.config);d.detector=App.state.detector;d.landmarker=App.state.landmarker;d.resScale=App.state.resScale;if(a){a.angleSegments=S.clone(App.state.angleSegments||[]);a.identityThresholdRanges=window.MergeIdentityFix?.ranges?.()||[];}},
    changed(){if(!owned)return;const d=documentNow(),next=JSON.stringify(d);if(next!==serialized){serialized=next;localStorage.setItem('ms-project-draft:'+d.id,JSON.stringify({document:d,selected:CutEditor.selectedId()}));localStorage.setItem('ms-project-current',d.id);remember(d);if(!this.restoring&&this.deleting!==d.id){clearTimeout(saveTimer);saveTimer=setTimeout(()=>{if(owned&&JSON.stringify(documentNow())!==saved)this.save().catch(error=>{ $('autosave-retry').hidden=false; App.setStatus('自动保存失败：'+error.message+'。当前草稿仍保留，请重试。','error'); });},1200);}}this.render();},
    render(){const d=documentNow();$('project-save-state').textContent=owned?(JSON.stringify(d)===saved?'已保存到磁盘':'草稿 · 未保存到磁盘'):'';
      window.ProjectSidebar?.render();
      const host=$('project-dialog-assets');host.replaceChildren();if(!owned)return;
      for(const a of d.assets){const item=document.createElement('div');item.className='project-asset';const name=document.createElement('button');name.type='button';name.className='btn btn--quiet';name.textContent=a.name;name.title=a.path;name.onclick=()=>{const c=S.layout(d).find(c=>c.assetId===a.id);if(c){$('project-dialog').close();App.seekFrame(c.sequenceIn);}};
        const append=document.createElement('button');append.type='button';append.className='btn btn--quiet';append.textContent='追加';append.onclick=()=>safe(()=>this.append(a.path));
        const relink=document.createElement('button');relink.type='button';relink.className='btn btn--quiet';relink.textContent='重新链接';relink.onclick=()=>{this.relinkId=a.id;$('project-relink-path').value=a.path;$('project-relink-note').textContent='更换源文件将使该素材的分析、自动处理和参考失效；剪辑范围与其他素材保留，可撤销。';$('project-dialog').showModal();$('project-relink').hidden=false;$('project-relink-path').focus();};
        item.append(name,append,relink);host.append(item);}
    },
    async promote(){if(owned)return;await this.requireBackend();const current=CutEditor.document();if(!current?.assets[0]?.path)return;const before=JSON.stringify(current),metadata=(await request('/sequence/assets',{path:current.assets[0].path})).asset;if(JSON.stringify(CutEditor.document())!==before)throw Error('剪辑在核对期间已改变，请重试');const d=S.clone(current),a=d.assets[0];if(a.fingerprint&&a.fingerprint!==metadata.fingerprint)throw Error('素材已改变，请先重新链接');Object.assign(a,metadata,{id:a.id,analysis:a.analysis,assignments:a.assignments,originalRanges:a.originalRanges||[]});d.settings={fps:a.fps,width:a.width-a.width%2,height:a.height-a.height%2};d.config=S.clone(App.state.config);d.peoplePolicyVersion||=1;owned=true;CutEditor.loadDocument(d);this.capture();this.changed();},
    async append(path){await this.promote();if(!owned){const a=(await request('/sequence/assets',{path})).asset,d=S.empty();d.assets=[];d.peoplePolicyVersion=1;d.identityScope='selected';d.settings={fps:a.fps,width:a.width-a.width%2,height:a.height-a.height%2};owned=true;CutEditor.loadDocument(d);CutEditor.appendAsset(a);this.capture();this.changed();void CutEditor.queueOriginalScans?.(this.missing);return;}
      const id=documentNow().id,a=(await request('/sequence/assets',{path})).asset;if(id!==documentNow().id)throw Error('项目已切换，素材未追加');this.capture();if(!CutEditor.appendAsset(a))throw Error('素材未能追加');this.changed();void CutEditor.queueOriginalScans?.(this.missing);},
    async save(asCopy=false){if(asCopy&&this.importing)throw Error('请等待当前视频导入完成');await this.promote();if(!owned)throw Error('请先导入素材');if(saving){await saving;if(!asCopy&&JSON.stringify(documentNow())===saved)return;}
      this.capture();App._saveState();if(asCopy){const d=copy();d.id=S.id();d.revision=0;d.name+=' · 副本';CutEditor.loadDocument(d);}
      const snapshot=copy(),id=snapshot.id;$('project-save-state').textContent='正在保存…';
      saving=(async()=>{try{const result=await request('/projects/'+id,{document:snapshot,baseRevision:snapshot.revision},'PUT');if(documentNow().id!==id)return;documentNow().revision=result.document.revision;snapshot.revision=result.document.revision;saved=JSON.stringify(snapshot);this.changed();localStorage.setItem('ms-project-last',id);if(JSON.stringify(documentNow())===saved)localStorage.removeItem('ms-project-draft:'+id);$('project-message').textContent='项目已保存到磁盘';$('autosave-retry').hidden=true;window.ProjectSidebar?.refresh();}catch(error){$('project-message').textContent=error.message+'；当前修改和草稿保留，可另存副本。';throw error;}finally{saving=null;this.render();}})();await saving;},
    async switchTo(d,changedAssets=[],options={}){
      const navigation=options.navigation??++navigationEpoch;
      if(!options.discard){
        await this.requireBackend();
        for(let attempt=0;owned&&JSON.stringify(documentNow())!==saved&&attempt<3;attempt++){
          if(navigation!==navigationEpoch)return;
          await this.save();
        }
        if(navigation!==navigationEpoch)return;
        if(owned&&JSON.stringify(documentNow())!==saved)throw Error('保存期间仍有新修改，当前项目已保留，请稍后重新打开');
        if(owned&&d.id===documentNow().id){this.render();return;}
      }
      const keepExplicitModel=!owned&&!d.people.length&&!!App.state.modelKey;App.stopPlayback();++previewEpoch;owned=!options.discard;this._backendPath='';this.missing=new Set(changedAssets);Object.assign(App.state,{config:{...App.state.config,...S.clone(d.config||{})},detector:d.detector||'TinyMog',landmarker:d.landmarker||'insightface-2d106det',resScale:d.resScale||.5,videoPath:null,projectPath:'',angleSegments:[],faceDatabase:{},faceModelMap:{},currentFaces:[]});
      window.Params?.refreshUI?.();
      App.updateScaleUI?.();
      this._modelSession=(this._modelSession||0)+1;
      if(!keepExplicitModel)Object.assign(App.state,{loadedModel:null,modelKey:'',selectedModels:{}});
      App.refreshSidebarModel?.();App.renderModelList?.(App.state.models);
      for(const [i,a] of d.assets.entries()){a.angleSegments??=i===0?S.clone(d.angleSegments||[]):[];a.identityThresholdRanges??=i===0?S.clone(d.identityThresholdRanges||[]):[];}
      CutEditor.loadDocument(d);saved=!options.draft&&d.revision?JSON.stringify(documentNow()):'';serialized='';if(owned)this.changed();else this.render();$('app').classList.toggle('has-workspace',!!d.clips.length);$('project-dialog').close();let frameReady=true;if(d.clips.length)frameReady=await App.seekFrame(0,false,{sourceOnly:true});else Preview.clearAll();if(d.assets[0]?.path)App.rememberVideo?.(d.assets[0].path);if(owned)App.showInspector?.();
      if (owned && frameReady !== false && navigation === navigationEpoch) {
        if (d.clips.length && (this.canPreviewModels() || window.PreviewPeople?.enabled)) {
          const firstFrameEpoch = previewEpoch;
          setTimeout(() => {
            if (navigation === navigationEpoch && previewEpoch === firstFrameEpoch && App.state.currentFrame === 0 && !App._playInterval) {
              void App.loadFrame(0);
            }
          }, 0);
        }
        void CutEditor.queueOriginalScans?.(this.missing);
      }
      return frameReady!==false;},
    async open(id){if(this.importing)throw Error('请等待当前视频导入完成');const navigation=++navigationEpoch,data=await request('/projects/'+id);if(navigation!==navigationEpoch)return;await this.switchTo(data.document,data.changedAssets,{navigation});if(navigation===navigationEpoch&&data.changedAssets.length)App.setStatus('有素材缺失或已改变，请从「素材与恢复」重新链接','error');},
    async remove(id){
      if(this.importing||this.deleting)throw Error('请等待当前项目操作完成');
      this.deleting=id;
      try{
        if(this.current()?.id===id){
          clearTimeout(saveTimer);
          if(saving)await saving;
          if(this.current()?.id===id&&JSON.stringify(documentNow())!==saved)await this.save();
        }
        try{
          await request('/projects/'+encodeURIComponent(id),undefined,'DELETE');
        }catch(error){
          if(error.status===405)throw Error('当前换脸服务尚未加载项目删除功能，请通过主 WebUI 入口重新打开');
          throw error;
        }
        if(this.current()?.id===id){
          window.ProjectSidebar?.closeSource();
          CutEditor.reviewPage?.close();
          await this.switchTo(S.empty(),[],{discard:true});
          $('autosave-retry').hidden=true;
        }
        try{
          localStorage.removeItem('ms-project-draft:'+id);
          for(const key of ['ms-project-current','ms-project-last'])
            if(localStorage.getItem(key)===id)localStorage.removeItem(key);
        }catch(_){}
      }finally{
        this.deleting=null;
        if(this.current()?.id===id){serialized='';this.changed();}
      }
    },
    async list(){const data=await request('/projects'),host=$('project-list');$('project-name').value=owned?documentNow().name:'';host.replaceChildren();for(const p of data.projects){const b=document.createElement('button');b.type='button';b.className='btn btn--quiet';b.textContent=p.name+' · 版本 '+p.revision;b.onclick=()=>safe(()=>this.open(p.id));host.append(b);}const legacy=localStorage.getItem('ms-sequence-draft');$('project-recover-legacy').hidden=!legacy;$('project-dialog').showModal();},
    async recover(raw){const navigation=++navigationEpoch,stored=JSON.parse(raw),document=stored.document||stored;const data=await request('/projects/validate',{document});if(navigation!==navigationEpoch)return;data.document.id=S.id();data.document.revision=0;data.document.name+=' · 恢复副本';await this.switchTo(data.document,data.changedAssets,{navigation,draft:true});},
    async relink(id,path){const before=JSON.stringify(documentNow()),a=documentNow().assets.find(a=>a.id===id);if(!a)throw Error('素材已改变');const next=(await request('/sequence/assets',{path})).asset;if(before!==JSON.stringify(documentNow()))throw Error('项目在检查期间已改变，请重试');if(S.fps(next.fps)!==S.fps(a.fps))throw Error('重新链接需要相同帧率；请将此视频作为新素材追加');if(documentNow().clips.some(c=>c.assetId===id&&c.sourceOut>next.totalFrames))throw Error('新素材短于已有剪辑范围');
      CutEditor.updateDocument('重新链接素材',d=>{const target=d.assets.find(a=>a.id===id);for(const key of ['analysis','identityPlan','identityEvents','identitySummary','singlePerson','singlePersonId','originalScanVersion'])delete target[key];
        // 人工决定（保留原画 / 忽略误检 / 确认人物）是用户的劳动，不能静默清空：
        // 保留记录并标记失效，由界面提示"需重新确认"；等到新分析跑完再判断是否仍然适用。
        const kept={identityOriginalRanges:(target.identityOriginalRanges||[]).filter(r=>r.start<next.totalFrames),
          identityIgnored:(target.identityIgnored||[]).filter(r=>Number.isInteger(r?.frame)&&r.frame>=0&&r.frame<next.totalFrames),
          identityConfirms:(target.identityConfirms||[]).filter(r=>Number.isInteger(r?.frame)&&r.frame>=0&&r.frame<next.totalFrames)};
        Object.assign(target,next,{id,analysis:null,assignments:{},originalRanges:[],angleSegments:[],identityThresholdRanges:[]},kept,{identityDecisionsStale:true});for(const p of d.people)for(const r of p.references)if(r.assetId===id){delete r.embedding;delete r.thumb_url;r.invalid=true;r.key=id+':invalid:'+S.id();}});this.missing?.delete(id);$('project-relink').hidden=true;this.changed();await App.seekFrame(App.state.currentFrame);void CutEditor.queueOriginalScans?.(this.missing);},
    async activate(frame){const previous=CutEditor.currentAsset(),point=CutEditor.document()&&S.at(documentNow(),frame);if(!point)return null;if(previous?.id!==point.asset.id){this.capture();App.state.angleSegments=S.clone(point.asset.angleSegments||[]);window.MergeIdentityFix?.setRanges(point.asset.identityThresholdRanges||[]);App.state.currentFaces=[];}
      CutEditor.activateFrame(frame);if(this.missing?.has(point.asset.id))throw Error('素材缺失或已改变，请重新链接：'+point.asset.name);
      const path=point.asset.path;selection=selection.catch(()=>{}).then(async()=>{if(this._backendPath!==path){const response=await API.selectVideo(path);if(response.status!=='ok')throw Error(response.detail||'视频无法载入');this._backendPath=path;}});await selection;
      this.render();return point;},
    hasUnconfirmedTrial(){
      const d=documentNow();
      return owned&&!!App.state.modelKey&&!d.people.length&&d.identityScope!=='all'&&d.clips.some(c=>c.mode==='inherit'&&!c.legacyPersonMode);
    },
    trialModel(frame){
      if(!this.hasUnconfirmedTrial())return '';
      const point=S.at(documentNow(),frame);
      if(!point||point.clip.mode!=='inherit'||point.clip.legacyPersonMode||point.clip.targetPersonIds?.length||point.asset.singlePerson)return '';
      const protectedRanges=[...(point.asset.originalRanges||[]),...(point.asset.identityOriginalRanges||[])];
      return protectedRanges.some(r=>r.start<=point.sourceFrame&&point.sourceFrame<=r.end)?'':App.state.modelKey;
    },
    async preview(frame,inspect=false,progressId,repair=null,compare=false){
      const point=S.at(documentNow(),frame);if(!point)throw Error('播放头不在主线中');
      const trial=inspect?'':this.trialModel(frame);
      const identity=!inspect&&!trial?await MergeIdentity.prepare(CutEditor.exportRanges().filter(r=>r.clipId===point.clip.id),{allowEmpty:true}):null;
      const d=copy();d.config=S.clone(App.state.config);d.detector=App.state.detector;d.landmarker=App.state.landmarker;d.resScale=App.state.resScale;
      d.clips=d.clips.filter(c=>c.id===point.clip.id);d.assets=d.assets.filter(a=>a.id===point.asset.id);
      for(const a of d.assets)delete a.identityPlan;
      if(inspect)d.clips[0].mode='original';
      if(trial){d.defaultModel=trial;d.clips[0].legacyPersonMode='single';}
      else if(identity?.default_model)d.defaultModel=identity.default_model;
      if(!inspect&&!progressId&&!repair){
        previewAbort?.abort();
        previewAbort=typeof AbortController!=='undefined'?new AbortController():null;
      }
      const signal=(!inspect&&!progressId&&!repair)?previewAbort?.signal:undefined;
      return request('/sequence/preview',{document:d,frame:frame-point.clip.sequenceIn,inspectFaces:inspect,sourceGeometry:!!progressId||!!repair||compare,...(progressId?{progressId}:{}),...(repair?{repairJob:repair.job,repairPlan:repair.plan}:{})},'POST',signal);
    },
    async inspect(){this.capture();const before=CutEditor.revisionToken(),d=copy();for(const a of d.assets){// 轻量核对：只比指纹（stat），不跑 ffprobe——网络盘上 ffprobe 可能长时间无响应，
      // 会让导出预检卡在"正在核对原视频帧数与剪辑范围…"。
      const next=await request('/sequence/assets/verify',{path:a.path});if(a.fingerprint!==next.fingerprint)throw Error('素材已改变，请重新链接：'+a.name);}if(before!==CutEditor.revisionToken())throw Error('剪辑在核对期间已改变，请重试');return {total_frames:App.state.totalFrames};},
    pause(){const rendered=playing==='rendered';playing=false;loading=false;++nativeRun;nativeAbort?.abort();$('video-original').pause();if(rendered)clearTimeout(App._playInterval);else clearInterval(App._playInterval);App._playInterval=null;App._setPlayButtonIcon(false);},
    async sourceAt(frame,run){loading=true;const point=await this.activate(frame);if(!point||run!==nativeRun)return;const vid=$('video-original'),url='/api/sequence/media?path='+encodeURIComponent(point.asset.path),source=point.asset.path+'|'+point.asset.fingerprint;nativeAbort?.abort();nativeAbort=new AbortController();if(vid.dataset.projectSource!==source){Preview.setVideoSrc(url);vid.dataset.projectSource=source;}
      await MediaLoading.readyFrame(vid,(point.sourceFrame+S.fps(point.sourcePhase))/S.fps(point.asset.fps),nativeAbort.signal);if(run!==nativeRun)return;vid.muted=!!point.clip.muted;vid.volume=gain?1:Math.min(1,point.clip.volume??1);if(gain)gain.gain.value=point.clip.volume??1;Preview.showPlayback();App._setPlayButtonIcon(true);loading=false;await vid.play();},
    sourceEnded(){if(playing==='native'&&!loading)this.nextSource();},
    sourceBoundary(clip){const loop=CutEditor.reviewPage?.loop;return loop?Math.min(clip.sequenceOut,loop[1]+1):clip.sequenceOut;},
    async nextSource(){if(loading)return;const point=S.at(documentNow(),App.state.currentFrame);if(!point)return;
      const loop=CutEditor.reviewPage?.loop,boundary=this.sourceBoundary(point.clip),next=loop&&boundary>loop[1]?loop[0]:boundary;
      if(next>=App.state.totalFrames){this.pause();await App.seekFrame(App.state.totalFrames-1,false,{afterSourcePlayback:true});return;}App.state.currentFrame=next;try{await this.sourceAt(next,nativeRun);}catch(error){if(error.name!=='AbortError'){this.pause();App.setStatus(error.message,'error');}}},
    async playSource(){if(playing){App.stopPlayback();await App.loadFrame(App.state.currentFrame,{afterSourcePlayback:true});return;}const vid=$('video-original');if(!audioContext&&window.AudioContext){audioContext=new AudioContext();gain=audioContext.createGain();audioContext.createMediaElementSource(vid).connect(gain);gain.connect(audioContext.destination);}if(audioContext)await audioContext.resume();playing='native';const run=++nativeRun;App._playInterval=setInterval(()=>{},1000000);
      const loop=CutEditor.reviewPage?.loop;
      if(loop)App.state.currentFrame=Math.max(loop[0],Math.min(loop[1],App.state.currentFrame));
      ++previewEpoch;
      try{await this.sourceAt(App.state.currentFrame,run);}catch(error){if(run===nativeRun){this.pause();if(error.name!=='AbortError')App.setStatus(error.message,'error');}}
      const tick=()=>{if(!playing||run!==nativeRun)return;if(!loading&&!vid.seeking){const p=S.at(documentNow(),App.state.currentFrame);if(p){const start=(p.clip.sourceIn+S.fps(p.clip.sourcePhase||0))/S.fps(p.asset.fps),elapsed=vid.currentTime-start,boundary=this.sourceBoundary(p.clip);if(elapsed>=(boundary-p.clip.sequenceIn)/S.fps(documentNow().settings.fps)-.001||vid.ended)this.nextSource();else{App.state.currentFrame=Math.max(p.clip.sequenceIn,Math.min(boundary-1,p.clip.sequenceIn+Math.floor(elapsed*S.fps(documentNow().settings.fps)+.00001)));$('frame-input').value=App.state.currentFrame;App.updateTimecode(App.state.currentFrame);Timeline.updatePlayhead(App.state.currentFrame,App.state.totalFrames);Timeline._syncScroll?.(App.state.currentFrame);}}}requestAnimationFrame(tick);};requestAnimationFrame(tick);
    },
    playRendered(){
      if(playing){App.stopPlayback();return;}
      if(!App.state.totalFrames)return;
      playing='rendered';
      const run=++nativeRun;
      const isCurrent=()=>playing==='rendered'&&run===nativeRun;
      const loop=CutEditor.reviewPage?.loop;
      let frame=loop?Math.max(loop[0],Math.min(loop[1],App.state.currentFrame)):
        App.state.currentFrame>=App.state.totalFrames-1?0:App.state.currentFrame;
      const step=async()=>{
        if(!isCurrent())return;
        const started=Date.now();
        const ready=await App.loadFrame(frame,{playback:true,isCurrent});
        if(!isCurrent())return;
        if(!ready){this.pause();return;}
        App.state.currentFrame=frame;
        $('frame-input').value=frame;
        App.updateTimecode(frame);
        Timeline.updatePlayhead(frame,App.state.totalFrames);
        Timeline._syncScroll?.(frame);
        frame++;
        if(loop&&frame>loop[1])frame=loop[0];
        if(frame>=App.state.totalFrames){this.pause();return;}
        // 两边预览都画好再推进播放头，同时只处理一帧。
        const delay=Math.max(0,1000/(App.state.mergePlayRate||4)-(Date.now()-started));
        App._playInterval=setTimeout(step,delay);
      };
      App._setPlayButtonIcon(true);
      App._playInterval=setTimeout(step,0);
    },
    playRendered(){
      if(playing){App.stopPlayback();return;}
      if(!App.state.totalFrames)return;
      playing='rendered';
      const run=++nativeRun;
      const isCurrent=()=>playing==='rendered'&&run===nativeRun;
      const loop=CutEditor.reviewPage?.loop;
      let frame=loop?Math.max(loop[0],Math.min(loop[1],App.state.currentFrame)):
        App.state.currentFrame>=App.state.totalFrames-1?0:App.state.currentFrame;
      const step=async()=>{
        if(!isCurrent())return;
        const started=Date.now();
        const ready=await App.loadFrame(frame,{playback:true,isCurrent});
        if(!isCurrent())return;
        if(!ready){this.pause();return;}
        App.state.currentFrame=frame;
        $('frame-input').value=frame;
        App.updateTimecode(frame);
        Timeline.updatePlayhead(frame,App.state.totalFrames);
        Timeline._syncScroll?.(frame);
        frame++;
        if(loop&&frame>loop[1])frame=loop[0];
        if(frame>=App.state.totalFrames){this.pause();return;}
        // 两边预览都画好再推进播放头，同时只处理一帧。
        const delay=Math.max(0,1000/(App.state.mergePlayRate||4)-(Date.now()-started));
        App._playInterval=setTimeout(step,delay);
      };
      App._setPlayButtonIcon(true);
      App._playInterval=setTimeout(step,0);
    }
  };
  window.WorkspaceProject=project;
  const originalSelect=App.selectVideo,originalLoad=App.loadFrame,originalStop=App.stopPlayback,originalPlay=App.togglePlay,originalSave=App._saveState,originalSync=App._syncFromBackend,originalSeek=App.seekFrame;
  App.selectVideo=async function(name,path,options={}){
    if (project.importing&&!options.importing) { this.setStatus('请等待当前视频导入完成','busy');return false; }
    const target=path||this.state.videoPaths?.[name]||(this.state.projectPath?this.state.projectPath.replace(/\\/g,'/')+'/'+name:'');if(!target)return;
    const navigation=++navigationEpoch;project.restoring=true;
    try{
      await project.requireBackend();
      if(owned&&matches(documentNow(),target))return await App.seekFrame(App.state.currentFrame)!==false;
      let restored=null;try{restored=await recentDocument(target);}catch(_){}
      if(navigation!==navigationEpoch)return;
      if(restored)return await project.switchTo(restored.document,[],{navigation,draft:!!restored.draft});
      const a=(await request('/sequence/assets',{path:target})).asset;if(navigation!==navigationEpoch)return;
      const d=S.empty();d.name=a.name;d.settings={fps:a.fps,width:a.width-a.width%2,height:a.height-a.height%2};d.config=S.clone(this.state.config);d.peoplePolicyVersion=1;d.identityScope='selected';d.assets=[a];
      d.clips=[{id:S.id(),assetId:a.id,name:a.name,sourceIn:0,sourceOut:a.totalFrames,durationFrames:S.duration(a,0,a.totalFrames,d.settings),mode:'inherit',volume:1,muted:false,targetPersonIds:[],config:{}}];
      return await project.switchTo(d,[],{navigation,draft:true});
    }catch(error){this.setStatus(error.message+'；请重新选择视频','error');return false;}
    finally{if(navigation===navigationEpoch){project.restoring=false;if(owned){project.changed();if(JSON.stringify(documentNow())!==saved){clearTimeout(saveTimer);saveTimer=setTimeout(()=>project.save().catch(error=>{$('autosave-retry').hidden=false;App.setStatus('自动保存失败：'+error.message+'。当前草稿仍保留，请重试。','error');}),1200);}}}}
  };
  App.loadFrame=async function(frame,options){
    if(!owned)return originalLoad.call(this,frame,options);
    const epoch=++previewEpoch;
    const valid=()=>epoch===previewEpoch&&(!options?.isCurrent||options.isCurrent());
    try{
      await project.activate(frame);
      if(!valid())return false;
      return await originalLoad.call(this,frame,{...options,isCurrent:valid});
    }catch(error){
      if(error?.name==='AbortError')return false;
      if(valid()){
        this.setStatus(error.message,'error');
        if(options?.showMergeLoadingImmediately)this.setPanelLoading('loading-swapped',false);
        if(!options?.playback)Preview.clearAll();
      }
      return false;
    }
  };
  App.stopPlayback=function(){if(owned)project.pause();return originalStop.call(this);};
  App.seekFrame=function(frame,quick,options){window.ProjectSidebar?.closeSource?.();if(owned&&playing)project.pause();return originalSeek.call(this,frame,quick,options);};
  App.togglePlay=function(){
    if(window.ProjectSidebar?.toggleSourcePlayback?.())return;
    if(owned){
      if(playing==='rendered')return project.playRendered();
      if(playing==='native')return project.playSource();
      if(this.state.playbackMode==='source')return project.playSource();
      if(CutEditor.reviewPage?.loop||project.canPreviewModels())return project.playRendered();
    }
    return originalPlay.call(this);
  };
  App._saveState=function(){project.capture();const result=originalSave.call(this);project.changed();return result;};
  App._syncFromBackend=function(){if(!owned&&!project.restoring)return originalSync.call(this);};
  document.addEventListener('DOMContentLoaded',async()=>{
    $('autosave-retry').onclick=()=>safe(()=>project.save());$('project-save').onclick=()=>safe(()=>project.save());$('project-close').onclick=()=>$('project-dialog').close();$('project-save-copy').onclick=()=>safe(()=>project.save(true));
    $('project-new').onclick=()=>safe(()=>{const d=S.empty();d.config=S.clone(App.state.config);d.peoplePolicyVersion=1;d.identityScope='selected';return project.switchTo(d);});
    $('project-name').onchange=()=>{if(owned)CutEditor.updateDocument('更改项目名称',d=>{d.name=$('project-name').value.trim()||'未命名项目';});};
    $('project-relink-form').onsubmit=event=>{event.preventDefault();safe(()=>project.relink(project.relinkId,$('project-relink-path').value));};
    $('project-import').onchange=()=>safe(async()=>{const file=$('project-import').files[0];if(file)await project.recover(await file.text());$('project-import').value='';});
    $('project-import-open').onclick=()=>$('project-import').click();
    $('project-recover-legacy').onclick=()=>safe(()=>project.recover(localStorage.getItem('ms-sequence-draft')));
    $('project-download').onclick=()=>safe(async()=>{await project.save();const blob=new Blob([JSON.stringify(copy(),null,2)],{type:'application/json'}),url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download=documentNow().name.replace(/[\\/:*?"<>|]/g,'_')+'.merge.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);});
    document.addEventListener('keydown',event=>{if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='s'){event.preventDefault();safe(()=>project.save());}});
    // Start empty; a matching recent document is considered only after import.
    project.restoring=false;project.render();
    // Clipboard import starts only from the explicit user action.
  });
})();
