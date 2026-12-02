(function(root){
  'use strict';
  // Each async operation owns its indicator. Completing an older request must
  // never clear the feedback for a newer import or source selection.
  function create(render){
    const pending=new Map();let serial=0;
    function paint(){const states=[...pending.values()],latest=states.at(-1),clipboard=states.findLast(state=>state.clipboard);render(latest&&clipboard?{...latest,clipboard:true,clipboardPath:clipboard.clipboardPath,message:latest.message||clipboard.message}:latest||null);}
    return {
      begin(state){const token=++serial;pending.set(token,{...state});paint();return token;},
      update(token,state){if(pending.has(token)){Object.assign(pending.get(token),state);paint();}},
      end(token){if(pending.delete(token))paint();}
    };
  }
  function mount(host,actions){
    actions=actions||{};
    const box=document.createElement('div');box.className='media-loading';box.hidden=true;box.setAttribute('role','status');box.setAttribute('aria-live','polite');
    const spinner=document.createElement('span');spinner.className='media-loading-spinner';spinner.setAttribute('aria-hidden','true');
    const label=document.createElement('strong'),detail=document.createElement('span'),message=document.createElement('p'),progress=document.createElement('progress');progress.max=1;progress.setAttribute('aria-label','视频上传进度');
    const controls=document.createElement('div');controls.className='media-loading-actions';
    const retry=document.createElement('button');retry.type='button';retry.className='btn btn--primary';retry.textContent='重新读取';retry.onclick=()=>actions.retry?.();
    const close=document.createElement('button');close.type='button';close.className='btn btn--quiet';close.textContent='关闭';close.onclick=()=>actions.close?.();controls.append(retry,close);
    box.append(spinner,label,detail,message,progress,controls);host.append(box);
    return create(state=>{
      box.hidden=!state;host.setAttribute('aria-busy',String(!!state&&!state.error));if(!state)return;
      box.classList.toggle('media-loading--clipboard',!!state.clipboard);
      box.classList.toggle('media-loading--model',!!state.model&&!state.clipboard);
      box.setAttribute('aria-busy',String(!state.error));box.dataset.state=state.error?'error':'loading';
      retry.textContent=state.retryLabel||'重新读取';label.textContent=state.label;detail.textContent=state.clipboard?state.clipboardPath||'':state.detail||'';detail.hidden=!detail.textContent;
      message.textContent=state.message||'';message.hidden=!state.message;controls.hidden=!state.clipboard||!state.error;spinner.hidden=!!state.error;
      progress.hidden=state.progress===undefined;if(!progress.hidden)progress.value=state.progress;
    });
  }
  function upload(file,onProgress,projectId){
    return new Promise((resolve,reject)=>{
      const query=new URLSearchParams({name:file.name});
      if(projectId)query.set('project_id',projectId);
      const xhr=new XMLHttpRequest();xhr.open('POST','/api/videos/import?'+query);xhr.responseType='json';
      xhr.upload.onprogress=event=>{if(event.lengthComputable)onProgress(event.loaded/event.total);};
      xhr.onload=()=>{const data=xhr.response;if(xhr.status>=200&&xhr.status<300&&data?.path)resolve(data);else reject(Error(typeof data?.detail==='string'?data.detail:'导入失败（'+xhr.status+'），请重新选择文件'));};
      xhr.onerror=()=>reject(Error('视频上传中断，请检查本机服务后重试'));xhr.onabort=()=>reject(Error('视频上传已取消'));xhr.send(file);
    });
  }
  function readyFrame(video,time,signal){
    return new Promise((resolve,reject)=>{
      let positioned=false,timer;
      const events=['loadedmetadata','loadeddata','seeked','canplay'];
      function clean(){clearTimeout(timer);for(const event of events)video.removeEventListener(event,check);video.removeEventListener('error',fail);signal?.removeEventListener('abort',abort);}
      function fail(){clean();reject(Error('浏览器无法播放此编码，可切换到原画逐帧检查'));}
      function abort(){clean();const error=Error('已切换视频');error.name='AbortError';reject(error);}
      function check(){if(signal?.aborted){abort();return;}if(video.readyState<1)return;if(!positioned){positioned=true;if(Math.abs(video.currentTime-time)>.001)video.currentTime=time;}if(video.readyState>=2&&!video.seeking){clean();resolve();}}
      for(const event of events)video.addEventListener(event,check);video.addEventListener('error',fail);signal?.addEventListener('abort',abort,{once:true});
      timer=setTimeout(()=>{clean();reject(Error('视频首帧载入超时，请检查素材后重试'));},30000);if(video.error)fail();else check();
    });
  }
  const api={create,mount,upload,readyFrame};if(typeof module==='object'&&module.exports)module.exports=api;else root.MediaLoading=api;
})(typeof window==='object'?window:globalThis);
