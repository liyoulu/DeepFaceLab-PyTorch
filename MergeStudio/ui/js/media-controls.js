/* Model/video child menus reuse SelectMenu; dropped videos use the same load path. */
(function(){
  'use strict';
  var library=[],libraryState='loading',libraryRequest=null;
  var mediaLoading=null;
  function recent(kind){try{const rows=JSON.parse(localStorage.getItem('ms-recent-'+kind)||'[]');return Array.isArray(rows)?rows:[];}catch(_){return [];}}
  function markRecent(kind,key){if(!key)return;try{localStorage.setItem('ms-recent-'+kind,JSON.stringify([key,...recent(kind).filter(x=>x!==key)].slice(0,30)));}catch(_){}}
  function ordered(rows,kind,key){var order=recent(kind);return rows.slice().sort((a,b)=>{var ai=order.indexOf(key(a)),bi=order.indexOf(key(b));return (ai<0?Infinity:ai)-(bi<0?Infinity:bi);});}
  App.rememberVideo=function(path){markRecent('videos',String(path||'').replace(/\\/g,'/').toLowerCase());this.renderVideoList(this.state.videos);};
  App.recentModels=function(){return recent('models');};
  App.rememberModel=function(key){markRecent('models',key);window.CandidateModels?.refresh();};
  App.beginMediaLoad=function(label,detail,options){
    if(!mediaLoading)mediaLoading=MediaLoading.mount(document.getElementById('preview-area'),{retry:()=>App._clipboardRecovery ? App.reloadClipboardImport() : App.openFromClipboard(App._clipboardRecoveryPath||undefined),close:()=>App.closeClipboardStatus()});
    return mediaLoading.begin({label:label,detail:detail,...options});
  };
  App.updateMediaLoad=function(token,state){mediaLoading?.update(token,state);};
  App.endMediaLoad=function(token){mediaLoading?.end(token);};
  App.beginModelLoad=function(name,label='正在加载模型…'){
    const previous=this._modelLoadingToken;
    const token=this.beginMediaLoad(label,name,{model:true});
    this._modelLoadingToken=token;
    this.endMediaLoad(previous);
    return token;
  };
  App.endModelLoad=function(token){
    if(this._modelLoadingToken===token)this._modelLoadingToken=null;
    this.endMediaLoad(token);
  };
  function menu(host,id,label,options,value,onchange){
    host.replaceChildren();
    var select=document.createElement('select');select.id=id;select.className='select--quiet';select.setAttribute('aria-label',label);
    options.forEach(function(row){var option=document.createElement('option');option.value=row.value;option.textContent=row.label;option.disabled=!!row.disabled;select.appendChild(option);});
    select.value=value;select.onchange=function(){onchange(select.value);};host.appendChild(select);SelectMenu.enhance(select);
  }
  App.renderModelList=function(models){
    var host=document.getElementById('model-list');if(!host)return;
    var rows=libraryState==='ready'||library.length?library:(models||[]).filter(m=>m.format==='dfm');
    this.state.models=rows;
    if(window.CandidateModels){window.CandidateModels.render(rows,libraryState);return;}
    var selected=rows.find(m=>(m.id||m.name)===this.state.modelKey)||rows.find(m=>m.name===String(this.state.loadedModel||'').replace(/\.dfm$/i,''));
    var label=rows.length?'选择模型':libraryState==='loading'?'正在读取 DFM…':libraryState==='error'?'DFM 列表读取失败':'未找到 DFM';
    var options=[{value:'',label:label,disabled:true}].concat(ordered(rows,'models',m=>m.id||m.name).map(m=>({value:m.id||m.name,label:m.format==='dfl'?m.name+'（.pth 未转换）':(m.label||m.name)})));
    if(libraryState!=='loading')options.push({value:'__refresh_models__',label:libraryState==='error'?'重新读取模型列表…':'重新扫描模型…'});
    host.setAttribute('aria-busy',String(libraryState==='loading'));
    menu(host,'library-model','模型',options,selected?(selected.id||selected.name):'',
      key=>{if(key==='__refresh_models__')App.refreshModelLibrary();else App.selectModel(key);});
  };
  App.refreshModelLibrary=function(rescan=false){
    if(libraryRequest)return libraryRequest;
    libraryState='loading';this.renderModelList(this.state.models);
    libraryRequest=(async function(){
      try{
        var response=await fetch('/api/library/models'+(rescan?'?rescan=true':''));
        if(!response.ok)throw Error('模型列表未能加载（HTTP '+response.status+'）');
        var data=await response.json();if(!Array.isArray(data.models))throw Error('模型列表响应无效，请重试');
        library=data.models;libraryState='ready';
        if(window.MergeIdentity)window.MergeIdentity._models=library;
        App.renderModelList(library);App.renderFaceSection();void window.AutoIdentity?.maybeBindPrimary?.();
      }catch(error){libraryState='error';App.renderModelList(App.state.models);App.setStatus(error.message+'；请检查全局设置中的模型目录','error');}
      finally{libraryRequest=null;}
    })();
    return libraryRequest;
  };
  App.renderVideoList=function(videos){
    var host=document.getElementById('video-list');if(!host)return;
    const project=window.ProjectSidebar && window.WorkspaceProject?.current();
    if(project){
      const assets=project.assets;
      menu(host,'library-video','项目视频',[{value:'',label:assets.length?'选择素材':'导入视频',disabled:true},
        ...assets.map(asset=>({value:asset.id,label:asset.name}))],window.CutEditor.currentAsset()?.id||'',id=>{
        const clip=SequenceModel.layout(project).find(row=>row.assetId===id);
        if(clip)void App.seekFrame(clip.sequenceIn);
      });
      return;
    }
    var paths=this.state.videoPaths||{},names=Array.from(new Set((videos||[]).concat(Object.keys(paths))));
    this.state.videos=names;
    var active=this.state.videoPath||window.WorkspaceProject?.active?.()&&window.CutEditor?.currentAsset?.()?.path||'';
    if(active&&!names.some(name=>String(paths[name]||'').replace(/\\/g,'/').toLowerCase()===String(active).replace(/\\/g,'/').toLowerCase())){
      var name=String(active).split(/[\\/]/).pop(),base=name,index=2;
      while(paths[name]&&paths[name]!==active)name=base+' ('+(index++)+')';
      paths[name]=active;names.push(name);this.state.videos=names;
    }
    var selected=names.find(name=>String(paths[name]||'').replace(/\\/g,'/').toLowerCase()===String(active).replace(/\\/g,'/').toLowerCase())||'';
    // 导入入口已收拢到预览空态主按钮（剪贴板/上传/浏览），视频下拉只负责切换已有素材。
    menu(host,'library-video','视频',[{value:'',label:'',disabled:true}].concat(ordered(names,'videos',name=>String(paths[name]||'').replace(/\\/g,'/').toLowerCase()).map(name=>({value:name,label:name}))),selected,
      value=>{App.selectVideo(value);});
  };
  App.selectModel=async function(key){
    var row=this.state.models.find(m=>(m.id||m.name)===key);if(!row)return;
    const project=window.WorkspaceProject,session=project?._modelSession;
    const people=project?.active()?window.MergeIdentity?.people()||[]:[];
    if(people.length>1){
      this.renderModelList(this.state.models);
      this.setStatus('此项目有多个人物，请在人物卡片上更换对应的模型','live');
      return;
    }
    // .pth 未转换：先转换成 DFM，完成后刷新列表并自动加载新模型。
    if(row.format==='dfl'){await App.convertPthModel(row);return;}
    const request=this._modelLoadRequest=(this._modelLoadRequest||0)+1;
    const current=()=>request===this._modelLoadRequest&&session===project?._modelSession;
    // 换模型是隐式加载：不盖遮罩、不弹文案，只在切完第一帧时替换画面。
    this.hideSwappedError?.();
    var button=document.querySelector('#model-list .sm__btn');if(button)button.disabled=true;
    try{
      if(this.state.videoPath)this.stopPlayback();
      var result=await API.loadModel(row.id||row.name);
      if(!current())return;
      if(!['loading','loaded'].includes(result.status)||result.predictor_ready===false)throw Error(result.detail||'模型未能加载');
      const model=row.id||row.name;
      if(people.length===1){
        const [person]=window.MergeIdentity.people();
        if(person?.id!==people[0].id||window.MergeIdentity.people().length!==1||!person.refs[0])throw Error('人物设置已改变，请重新选择模型');
        if(!MergeIdentity.assignModel(person.refs[0],model))return;
      }
      this.state.selectedModels={[model]:true};this.state.loadedModel=row.name;this.state.modelKey=model;
      this.rememberModel(model);
      if(project?.active()){
        this.refreshSidebarModel();this.renderFaceSection();
      }else{
        this._saveState();this.renderFaceSection();
        this.refreshSidebarModel();this.setStatus(row.name,'live');
      }
      if(this.state.videoPath&&this.state.totalFrames>0){
        await this.loadFrame(this.state.currentFrame,{modelLoading:true});
      }
    }catch(error){
      if(current()){
        this.showSwappedError(error.message,()=>this.selectModel(row.id||row.name));
        this.setStatus(error.message,'error');
      }
    }
    finally{
      if(current()){this.renderModelList(this.state.models);void window.AutoIdentity?.maybeBindPrimary?.();}
      if(button)button.disabled=false;
    }
  };
  App.convertPthModel=async function(row){
    var name=row.name;
    const loading=this.beginModelLoad(name,'正在转换为 DFM…');
    try{
      var response=await fetch('/api/models/export-to-dfm',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:row.path})});
      var data=await response.json();
      if(!response.ok||!data.job)throw Error(data.detail||'转换任务未能启动');
      for(var first=true;;first=false){
        await new Promise(resolve=>setTimeout(resolve,first?500:2000));
        var poll=await (await fetch('/api/models/export-to-dfm/'+data.job)).json();
        if(poll.status==='complete')break;
        if(poll.status!=='converting')throw Error(poll.error||'转换失败');
        var labels={load:'正在加载模型权重…',export:'正在组装并导出 DFM…',write:'正在写入转换结果…'};
        var label=labels[poll.stage]||'正在转换为 DFM…';
        this.updateMediaLoad(loading,{label:label,detail:name});
        this.setStatus(label+'（模型越大越慢，请勿关闭页面）','busy');
      }
      this.setStatus(name+' 已转换为 DFM，正在加载…','busy');
      library=[];
      await this.refreshModelLibrary(true);
      var fresh=(this.state.models||[]).find(m=>m.format==='dfm'&&m.name===name);
      if(fresh)await this.selectModel(fresh.id||fresh.name);
      else this.setStatus(name+' 转换完成，但在模型列表里没有找到结果，请重新扫描','error');
    }catch(error){this.setStatus('转换失败：'+error.message,'error');this.renderModelList(this.state.models);}
    finally{this.endModelLoad(loading);}
  };
  App.importVideoFiles=async function(files){
    if(this._importingVideos){this.setStatus('正在导入视频，请等待本次导入完成','busy');return;}
    this._importingVideos=true;
    this.state.videoPaths=this.state.videoPaths||{};
    try{
    if(window.ProjectSidebar){
      const valid=Array.from(files).filter(file=>/\.(mp4|avi|mov|mkv|webm|m4v)$/i.test(file.name));
      if(!valid.length){this.setStatus('没有可导入的视频文件','error');return;}
      for(const file of valid){
        const token=this.beginMediaLoad('正在上传视频…',file.name);
        try{
          const data=await MediaLoading.upload(file,progress=>{
            this.updateMediaLoad(token,{label:progress<1?'正在上传视频…':'上传完成，正在核对视频…',detail:file.name,progress});
          });
          await ProjectSidebar.importLibraryVideo(data.path,file.name);
        }catch(error){this.setStatus(error.message,'error');}
        finally{this.endMediaLoad(token);}
      }
      return;
    }
    for(var file of files){
      if(!/\.(mp4|avi|mov|mkv|webm|m4v)$/i.test(file.name)){this.setStatus('不支持的视频格式：'+file.name,'error');continue;}
      this.setStatus('正在导入 '+file.name+'…','busy');
      var token=this.beginMediaLoad('正在导入视频…',file.name);
      try{
        var data=await MediaLoading.upload(file,progress=>this.updateMediaLoad(token,{label:progress<1?'正在上传视频…':'上传完成，正在核对视频…',detail:file.name,progress:progress}));
        var name=data.name,index=2;while(this.state.videoPaths[name]&&this.state.videoPaths[name]!==data.path)name=data.name+' ('+(index++)+')';
        this.state.videoPaths[name]=data.path;if(!this.state.videos.includes(name))this.state.videos.push(name);
        this.renderVideoList(this.state.videos);await this.selectVideo(name,data.path);
      }catch(error){this.setStatus(error.message+'；请重新选择文件导入','error');}
      finally{this.endMediaLoad(token);}
    }
    }finally{this._importingVideos=false;}
  };
  App.initDragDrop=function(){
    var input=document.getElementById('video-import-input'),hint=document.getElementById('video-drop-hint');
    input.onchange=function(){App.importVideoFiles(Array.from(input.files));input.value='';};
    document.addEventListener('dragover',function(event){if(Array.from(event.dataTransfer.types).includes('Files')){event.preventDefault();hint.hidden=false;}});
    document.addEventListener('dragleave',function(event){if(!event.relatedTarget)hint.hidden=true;});
    document.addEventListener('drop',function(event){if(!event.dataTransfer.files.length)return;event.preventDefault();hint.hidden=true;App.importVideoFiles(Array.from(event.dataTransfer.files));});
    this.renderModelList(this.state.models);this.renderVideoList(this.state.videos);
    this.refreshModelLibrary();
    if(window.CandidateModels)fetch('/api/status').then(response=>response.ok?response.json():null).then(data=>{
      if(data?.model?.loaded)window.CandidateModels.setBackendModel(data.model.path||data.model.name);
    }).catch(()=>{});
    fetch('/api/library/videos').then(r=>r.json()).then(data=>{
      App.state.videoPaths=App.state.videoPaths||{};
      (data.videos||[]).forEach(video=>{
        var name=video.name,index=2;while(App.state.videoPaths[name]&&App.state.videoPaths[name]!==video.path)name=video.name+' ('+(index++)+')';
        App.state.videoPaths[name]=video.path;
      });App.renderVideoList(App.state.videos);
    }).catch(()=>{});
  };

  // ── 浏览服务端可读的本机视频路径 ──
  var browsePath='', browseProject=false;
  function browseList(){return document.getElementById('video-browse-list');}
  function renderBrowse(data,setInput){
    browsePath=data.path||'';
    var input=document.getElementById('video-browse-path');
    // 手动点目录/上一级时把路径栏同步过去；只是打开面板时保留剪贴板预填的那条
    if(input&&(setInput||!input.value.trim()))input.value=browsePath;
    var host=browseList();if(!host)return;
    host.replaceChildren();
    function row(label,detail,onclick,kind){
      var button=document.createElement('button');button.type='button';button.className='vbrowse__row';
      var name=document.createElement('span');name.className='vbrowse__name';name.textContent=label;
      button.appendChild(name);
      if(detail){var meta=document.createElement('span');meta.className='vbrowse__meta';meta.textContent=detail;button.appendChild(meta);}
      button.addEventListener('click',onclick);
      if(kind)button.classList.add('vbrowse__row--'+kind);
      host.appendChild(button);
    }
    if(data.path)row('上一级',data.parent||'所有磁盘',function(){App.openVideoBrowser(data.parent,true);},'up');
    (data.dirs||[]).forEach(function(dir){row(dir.name,'',function(){App.openVideoBrowser(dir.path);},'dir');});
    (data.videos||[]).forEach(function(video){row(video.name,video.size_mb+' MB',function(){App.openVideoPath(video.path,{project:browseProject});},'video');});
    if(!(data.dirs||[]).length&&!(data.videos||[]).length)
      row('这个位置没有子文件夹或视频','',function(){},'empty');
  }
  // Read the clipboard once from a user gesture.
  App.closeClipboardStatus=function(){
    if(this._clipboardStatusToken!=null)this.endMediaLoad(this._clipboardStatusToken);
    this._clipboardStatusToken=null;this._clipboardLoadError=false;this._clipboardRecovery=false;window.App.guide?.refresh();
  };
  App.reloadClipboardImport=function(){
    try{sessionStorage.setItem('ms-clipboard-recovery',this._clipboardRecoveryPath||'');}catch(_){}
    window.location.reload();
  };
  App.openFromClipboard=async function(savedPath){
    if(this._clipboardImporting||this._openingVideoPath||this._importingVideos)return 'busy';
    this.closeClipboardStatus();this._clipboardRecoveryPath='';this._clipboardImporting=true;
    const button=document.getElementById('empty-import-video'),more=document.getElementById('empty-import-more');
    for(const el of [button,more])if(el){el.disabled=true;el.setAttribute('aria-busy','true');}
    const token=this.beginMediaLoad('正在读取剪贴板…','');this._clipboardStatusToken=token;
    this.updateMediaLoad(token,{clipboard:true,clipboardPath:'',message:'读取视频路径后会加入资源库。'});
    window.App.guide?.refresh();
    let path='';
    try{
      const text=typeof savedPath==='string'?savedPath:await this.readClipboardText({strict:true});
      path=String(text||'').trim().replace(/^["'“”]+|["'“”]+$/g,'').trim();
      this.updateMediaLoad(token,{clipboardPath:path});
      if(!path)throw Error('剪贴板为空。请先复制视频文件的完整路径，再点“重新读取”。');
      if(/[\r\n]/.test(path))throw Error('请一次只复制一个视频文件的完整路径。');
      if(/^file:\/\//i.test(path)){const uri=new URL(path);path=decodeURIComponent(uri.pathname);if(uri.hostname)path='\\\\'+uri.hostname+path.replace(/\//g,'\\');else path=path.replace(/^\/([A-Za-z]:)/,'$1');this.updateMediaLoad(token,{clipboardPath:path});}
      if(!this.looksLikePath(path))throw Error('剪贴板里不是文件路径。请在文件管理器中复制视频文件的完整路径后重试。');
      if(this._initError||!window.Preview){this._clipboardRecovery=true;this._clipboardRecoveryPath=path;throw Error('页面组件未能加载，请重新加载页面后继续导入。');}
      this.updateMediaLoad(token,{label:'正在读取视频信息…',message:'正在检查原文件路径。'});
      const outcome=await this.openVideoPath(path,{askLibraryMode:true});
      if(outcome==='cancelled'){this.closeClipboardStatus();return outcome;}
      if(outcome==='dir')throw Error('复制的是文件夹。请复制文件夹里某个视频文件的完整路径。');
      if(outcome!=='video')throw Error(this._lastVideoPathError||'视频未能载入，请检查路径和文件后重新读取。');
      this.endMediaLoad(token);this._clipboardStatusToken=null;return 'video';
    }catch(error){
      this._clipboardLoadError=true;
      this.updateMediaLoad(token,{label:'视频导入未完成',clipboard:true,clipboardPath:path,error:true,message:error.message,retryLabel:this._clipboardRecovery?'重新加载页面':'重新读取'});
      this.setStatus(error.message,'error');return 'error';
    }finally{
      this._clipboardImporting=false;
      for(const el of [button,more])if(el){el.disabled=false;el.setAttribute('aria-busy','false');}
      window.App.guide?.refresh();
    }
  };
  document.addEventListener('DOMContentLoaded',function(){
    let path='';try{path=sessionStorage.getItem('ms-clipboard-recovery')||'';sessionStorage.removeItem('ms-clipboard-recovery');}catch(_){}
    if(!path)return;
    const token=App.beginMediaLoad('页面已重新加载', '');App._clipboardStatusToken=token;App._clipboardLoadError=true;
    App.updateMediaLoad(token,{clipboard:true,clipboardPath:path,error:true,retryLabel:'继续导入',message:'路径已保留，点击继续导入。'});
    App._clipboardRecovery=false;App._clipboardRecoveryPath=path;
  });
  App.openVideoBrowser=async function(path,nav,options){
    var dialog=document.getElementById('video-browse-dialog');if(!dialog)return;
    var opening=!dialog.open;
    if(options||opening)browseProject=!!options?.project;
    if(opening)dialog.showModal();
    var host=browseList();if(host)host.setAttribute('aria-busy','true');
    try{
      var target=path||browsePath||'';
      var r=await fetch('/api/browse?path='+encodeURIComponent(target));
      var data=await r.json();
      if(!r.ok)throw Error(data.detail||'打不开这个位置');
      renderBrowse(data,nav||!!path||!browsePath);
    }catch(error){App.setStatus(error.message,'error');}
    finally{var el=browseList();if(el)el.removeAttribute('aria-busy');}
  };
  App.looksLikePath=function(text){
    return /^["'“”]?([A-Za-z]:[\\/]|\\\\|\/)/.test(String(text||'').trim());
  };
  App.openVideoPath=async function(path,options){
    options=options||{};
    if(options.onlyEmpty&&!App.clipboardImportEmpty())return 'cancelled';
    if(this._openingVideoPath)return 'busy';
    this._openingVideoPath=true;this._lastVideoPathError='';
    var dialog=document.getElementById('video-browse-dialog');if(dialog&&dialog.open)dialog.close();
    this.setStatus('正在读取 '+String(path).split(/[\\/]/).pop()+'…','busy');
    var token=this.beginMediaLoad('正在读取视频信息…',String(path).split(/[\\/]/).pop());
    try{
      var response=await fetch('/api/videos/open',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({path:path})});
      var data=await response.json();if(!response.ok)throw Error(data.detail||'打不开这个视频');
      if(options.onlyEmpty&&!App.clipboardImportEmpty(true))return 'cancelled';
      if(data.status==='dir')return 'dir';        // 交给调用方决定要不要浏览它
      if(window.ProjectSidebar){
        if(!options.project){
          let mode='reference';
          if(options.askLibraryMode&&window.ProjectSidebar.chooseClipboardMedia){
            mode=await ProjectSidebar.chooseClipboardMedia(data.name);
            if(!mode)return 'cancelled';
            if(mode==='move')this.updateMediaLoad(token,{label:'正在后台通过 FastCopy 移动到工作区…',detail:data.name});
          }
          await ProjectSidebar.importLibraryVideo(data.path,data.name,mode);
          return 'video';
        }
        const mode=await ProjectSidebar.chooseMedia(data.name,false);
        if(!mode)return 'cancelled';
        const labels={reference:'正在引用视频…',copy:'正在复制视频到项目…',move:'正在移动视频到项目…'};
        this.updateMediaLoad(token,{label:labels[mode],detail:data.name});
        if(await WorkspaceProject.importVideo(data.name,data.path,mode)===false)throw Error('首帧未能载入，请检查素材后重试');
        return 'video';
      }
      this.state.videoPaths=this.state.videoPaths||{};
      // 同一个文件可能已经以别的名字在列表里（导入过的会去掉哈希前缀）：按归一化后的路径去重
      var canonical=String(data.path).toLowerCase();
      var same=Object.keys(this.state.videoPaths).find(name=>String(this.state.videoPaths[name]).toLowerCase()===canonical);
      if(same){this.renderVideoList(this.state.videos);if(await this.selectVideo(same,data.path)===false)throw Error('首帧未能载入，请检查素材后重试');return 'video';}
      var name=data.name,index=2;while(this.state.videoPaths[name]&&this.state.videoPaths[name]!==data.path)name=data.name+' ('+(index++)+')';
      this.state.videoPaths[name]=data.path;if(!this.state.videos.includes(name))this.state.videos.push(name);
      this.renderVideoList(this.state.videos);if(await this.selectVideo(name,data.path)===false)throw Error('首帧未能载入，请检查素材后重试');
      return 'video';
    }catch(error){this._lastVideoPathError=error.message;this.setStatus(error.message+'；请检查文件后重试','error');return 'error';}
    finally{this.endMediaLoad(token);this._openingVideoPath=false;}
  };
  // Kept for older callers. Reading now starts only from the explicit button.
  App.clipboardImportEmpty=function(ignoreOpening){return !window.WorkspaceProject?.restoring&&!window.WorkspaceProject?.active?.()&&!this._importingVideos&&!this._clipboardImporting&&(ignoreOpening||!this._openingVideoPath);};
  App.checkClipboardVideo=async function(){};
  App.readClipboardText=async function(options){
    try{
      if(!navigator.clipboard?.readText)throw Error('当前浏览器不支持读取剪贴板，请使用本机浏览器或 HTTPS 连接。');
      return String(await navigator.clipboard.readText()||'');
    }catch(error){
      if(options?.strict)throw Error(error.name==='NotAllowedError'?'浏览器未允许读取剪贴板。请允许读取后点“重新读取”。':error.message);
      return '';
    }
  };
  (function(){
    var dialog=document.getElementById('video-browse-dialog');if(!dialog)return;
    var close=document.getElementById('video-browse-close');if(close)close.addEventListener('click',function(){dialog.close();});
    var form=document.getElementById('video-browse-form');
    if(form)form.addEventListener('submit',function(event){
      event.preventDefault();
      // 目录还是视频交给后端判断（它会回 status=dir），前端不再猜后缀
      App.openVideoPath(document.getElementById('video-browse-path').value.trim(),{project:browseProject});
    });
    dialog.addEventListener('click',function(event){if(event.target===dialog)dialog.close();});
  })();
})();
