(function(){
  'use strict';
  var initialized=false,opener=null;
  window.MergeSettings={
    init(){
      if(initialized)return;
      var dialog=document.getElementById('global-settings-dialog'),button=document.getElementById('merge-settings-open');
      if(!dialog||!button)return;
      initialized=true;
      try{var rate=Number(localStorage.getItem('ms_merge_play_rate'));if([2,4,8].includes(rate))App.state.mergePlayRate=rate;}catch(_){}
      var resolution=document.getElementById('settings-resolution'),mergeRate=document.getElementById('settings-merge-rate');
      button.onclick=()=>{this.sync();opener=document.activeElement;dialog.showModal();window.LibrarySettings?.open();};
      document.getElementById('merge-settings-close').onclick=()=>dialog.close();
      dialog.addEventListener('keydown',e=>{if(e.key==='Escape')e.stopPropagation();});
      dialog.addEventListener('close',()=>{if(opener?.isConnected)opener.focus();});
      dialog.addEventListener('click',e=>{if(e.target!==dialog)return;var r=dialog.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)dialog.close();});
      dialog.addEventListener('change',e=>{
        var input=e.target,value=Number(input.value);
        if(input.id==='settings-resolution'&&resolution&&[1,.5,.25,.125].includes(value)){
          App.state.resScale=value;App._saveState();
          if(App.state.videoPath)App.loadFrame(App.state.currentFrame);
        }else if(input.id==='settings-merge-rate'&&mergeRate&&[2,4,8].includes(value)){
          App.state.mergePlayRate=value;try{localStorage.setItem('ms_merge_play_rate',String(value));}catch(_){}
        }
        this.sync();
      });
      this.sync();
    },
    sync(){
      var resolution=document.getElementById('settings-resolution'),mergeRate=document.getElementById('settings-merge-rate');
      if(resolution)resolution.value=String(App.state.resScale);
      if(mergeRate)mergeRate.value=String(App.state.mergePlayRate);
      window.SelectMenu?.syncAll();
    }
  };
})();
