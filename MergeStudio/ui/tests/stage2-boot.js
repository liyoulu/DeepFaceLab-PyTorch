(function(){
  const $=id=>document.getElementById(id);
  const frame=document.createElement('canvas');frame.width=960;frame.height=540;
  function paint(){
    const c=frame.getContext('2d'),theme=getComputedStyle(document.documentElement);
    c.fillStyle=theme.getPropertyValue('--inset').trim();c.fillRect(0,0,960,540);
    c.fillStyle=theme.getPropertyValue('--ink-2').trim();c.font='24px sans-serif';c.fillText('合成测试画面 · 不读取真实视频',240,260);c.font='18px sans-serif';c.fillText('当前源帧 '+App.state.currentFrame,370,300);
  }
  App._saveState=()=>{};App.stopPlayback=()=>{};App.refreshSidebarModel=()=>{};
  App.init=function(){
    this.initTransportSVG();this.initEventListeners();Preview.init();Params.init();Timeline.init();this.initSliders();
    Object.assign(this.state,{videoPath:'synthetic://stage2.mp4',totalFrames:420,fps:30,currentFrame:0,zoom:1,loadedModel:'演示模型',models:[{id:'synthetic-model',name:'演示模型',format:'dfm'}]});
    MergeIdentity._models=this.state.models;MergeIdentity._modelsLoaded=true;
    const d=SequenceModel.empty();Object.assign(d,{id:'stage2-fixture',name:'第二批合成验证',peoplePolicyVersion:1,identityScope:'selected',automaticIdentity:true});
    d.settings={fps:'30',width:960,height:540};
    d.people=[{id:'A',name:'人物 A',model:'synthetic-model',references:[{key:'0_0',assetId:'asset',frame:0,face:0,embedding:[1,0]}]}];
    d.assets=[{id:'asset',path:'synthetic://stage2.mp4',name:'合成测试素材',fps:'30',width:960,height:540,totalFrames:360,fingerprint:'synthetic-fixture',identityPlan:{jobId:'synthetic-plan'},assignments:{trackA:'A'},analysis:{ranges:[{start:0,end:119,person_mode:'single'},{start:120,end:169,person_mode:'unknown'},{start:170,end:359,person_mode:'single'}],tracks:[{id:'trackA',observations:[{frame:0},{frame:140},{frame:240}]}]}}];
    d.clips=[{id:'clip1',assetId:'asset',name:'片段 1',sourceIn:0,sourceOut:180,durationFrames:180,mode:'inherit',targetPersonIds:[],config:{}},{id:'clip2',assetId:'asset',name:'片段 2',sourceIn:180,sourceOut:360,durationFrames:180,mode:'inherit',targetPersonIds:[],config:{}},{id:'repeat',assetId:'asset',name:'重复片段',sourceIn:120,sourceOut:180,durationFrames:60,mode:'inherit',targetPersonIds:[],config:{}}];
    $('app').classList.add('has-workspace','inspector-open');CutEditor.loadDocument(d);this.renderFaceSection();
    $('auto-identity').hidden=false;$('auto-identity-status').textContent='人物分析完成';$('auto-identity-cancel').hidden=true;
    $('auto-identity-run').disabled=true;MergeSettings.init();App.showInspector('insp-face');
    App.loadFrame=async function(index){
      this.state.currentFrame=index;const p=CutEditor.activateFrame(index);if(!p)return false;paint();
      for(const id of ['canvas-original','canvas-detection','canvas-swapped'])Preview._drawImage($(id),frame,[]);
      Preview._lastDetection={img:frame,faces:[]};Preview._lastSwapped=frame;Preview._lastOriginal=frame;
      $('frame-input').value=index;this.updateTimecode(index);Timeline.updatePlayhead(index,this.state.totalFrames);
      await IdentityReview.frameCommitted({sequenceFrame:index,sourceFrame:p.sourceFrame,path:p.asset.path,fingerprint:p.asset.fingerprint});
      if(document.body.classList.contains('stage2-proposal'))proposalDetails();return true;
    };
    App.remergeFrame=index=>App.loadFrame(index);App.loadFrame(140);IdentityReview.changed(true);
    $('fixture-proposal').onclick=()=>{document.body.classList.add('stage2-proposal');proposalDetails();};
    $('fixture-current').onclick=()=>{document.body.classList.remove('stage2-proposal');CutEditor.renderTrack();IdentityReview.render();};
  };
  function proposalDetails(){
    const occurrences=IdentityReview.pendingEvents();$('identity-review-open').textContent='待检查 '+occurrences.length+' 个位置';
    if(IdentityReview.opened){
      $('review-index-summary').textContent='全部待检查 · '+occurrences.length+' 个位置';
      const e=IdentityReview.current();if(e){
        const timestamp=n=>'00:'+String(Math.floor(n/30)).padStart(2,'0')+'.'+String(Math.round(n%30/30*100)).padStart(2,'0');
        $('review-scope').textContent='成片时间 '+timestamp(e.sequenceStart)+'–'+timestamp(e.sequenceEnd+1);
        let note=$('fixture-impact');if(!note){note=document.createElement('p');note.id='fixture-impact';$('auto-review-original').after(note);}
        note.textContent=e.sourceEventId==='identity'?'影响范围：这段素材在成片中使用了 2 次。点击后，这 2 处都会跳过换脸。':'影响范围：仅这段画面跳过换脸。';
      }
    }
  }
})();
