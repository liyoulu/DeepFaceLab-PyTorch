/* Contextual onboarding. Floating UI anchors each tip; Motion supplies the spring. */
(function(){
  'use strict';
  const lessons = {
    import: {title:'从剪切板导入视频', text:'复制视频路径并单击按钮导入；也可以选择从目录导入，使用远程服务器时，可将文件上传至服务器。',
      trigger:'打开空白编辑器。', done:'成功导入视频。'},
    person: {title:'指定要换的人', text:'暂停在人物清楚露面的画面，点预览里的人物框，选模型或「忽略」，再应用。',
      trigger:'已选模型，尚未确认人物处理方式，且暂停时出现人物框。', done:'确认人物的处理方式。'},
    references: {title:'补充同一人物的参考脸', text:'参考脸用来在不同帧识别同一个人。侧脸或换角度时漏认，可暂停在该人物清楚露面的画面，点击人物卡片里对应的原片候选脸。拖到另一张人物卡片可更改归属，点 × 可移除参考脸。',
      trigger:'已有确认的人物，且「多人物」侧栏中的参考脸列表可见。', done:'点击候选脸，或关闭提示。'},
    analysis: {title:'检查人物分析结果', text:'顶栏的「人物分析」会显示进度。出现待检查项时，打开详情并进入审阅，点一项即可跳转到对应画面。',
      trigger:'顶栏显示人物分析入口。', done:'打开人物分析详情。'},
    export: {title:'检查设置并导出', text:'核对保留片段、人物处理和输出路径。若有待处理项，先按导出检查的提示去审阅。检查通过后点「开始导出」，完成后可查看或下载结果。',
      trigger:'打开「导出设置」。', done:'进入导出进度。'}
  };
  function step({ seen = {}, path, exportStep, available = {} }) {
    if (!path) return seen.import || !available.import ? null : 'import';
    if (exportStep) return exportStep === 2 && !seen.export && available.export ? 'export' : null;
    return ['person', 'references', 'analysis'].find(id => !seen[id] && available[id]) || null;
  }
  if(typeof module==='object'&&module.exports)module.exports={step,lessons};
  if(typeof window==='undefined')return;
  const $=id=>document.getElementById(id),key='ms-first-use-guide-v1',lessonKey='ms-guide-lessons-v3';
  function visible(el){return !!el?.isConnected&&el.getBoundingClientRect().width>0&&el.getBoundingClientRect().height>0&&!el.closest('[hidden],[inert]')&&getComputedStyle(el).visibility==='visible';}
  const guide={active:false,seen:{},_serial:0,
    start(){this.active=true;this.seen={};try{localStorage.setItem(key,'active');localStorage.setItem(lessonKey,'{}');}catch(_){}this.refresh();},
    stop(){this.active=false;this.current=null;try{localStorage.setItem(key,'dismissed');}catch(_){}this.dismiss();},
    remember(lesson){if(!lesson||this.seen[lesson])return;this.seen[lesson]=true;try{localStorage.setItem(lessonKey,JSON.stringify(this.seen));}catch(_){}},
    dismiss(){
      ++this._serial;this._cleanup?.();this._cleanup=null;this._animation?.stop();this._animation=null;
      if(this._target){this._target.removeAttribute('data-guide-target');const ids=(this._target.getAttribute('aria-describedby')||'').split(/\s+/).filter(id=>id&&id!=='guide-detail');if(ids.length)this._target.setAttribute('aria-describedby',ids.join(' '));else this._target.removeAttribute('aria-describedby');}
      this._target=null;this._shown=null;
      const host=$('new-user-guide');if(host){if(host.matches(':popover-open'))host.hidePopover();host.hidden=true;}
    },
    schedule(){if(this._queued)return;this._queued=requestAnimationFrame(()=>{this._queued=null;this.refresh();});},
    descriptor(){
      const query = selector => document.querySelector(selector);
      const {videoPath, modelKey} = App.state;
      const people = window.MergeIdentity?.people() || [];
      const candidates = window.WorkspaceProject?.active?.() && window.CutEditor?.document?.()?.candidateModelIds;
      const model = modelKey || candidates?.length || people.some(person => person.model);
      const bound = people.some(person => !person.needsBinding);
      const exportStep = window.ExportFlow?.state.currentStep;
      const paused = !App._playInterval && !App._buffering && !window.Heat?.playing;
      const reviewing = window.IdentityReview?.opened || $('app')?.classList.contains('review-mode');
      const menu = window.Timeline?._ctxMenu;
      const importMenu = visible(menu) && menu.dataset.guide === 'video-import' ? menu : null;
      const personBox = query('#preview-person-boxes .preview-person-box');
      const targets = {
        import: [importMenu || $('empty-import-more'), importMenu ? 'right-start' : 'top'],
        person: [model && paused && !reviewing && !bound && personBox, 'left'],
        references: [bound && paused && !reviewing && query('.person-card__refs'), 'left'],
        analysis: [paused && !reviewing && $('auto-chip'), 'bottom'],
        export: [$('btn-start-export'), 'top']
      };
      if (videoPath) this.remember('import');
      if (bound) this.remember('person');
      if (exportStep === 3) this.remember('export');
      const available = Object.fromEntries(Object.entries(targets).map(([id, [target]]) => [id, visible(target)]));
      const current = step({path:videoPath, exportStep, available, seen:this.seen});
      return current ? {current, ...lessons[current], target:targets[current][0], placement:targets[current][1]} : {current:null};
    },
    refresh(){
      const host=$('new-user-guide');if(!host||!this.runtime)return;
      if(!this.active||App._clipboardImporting||App._clipboardLoadError){this.current=null;this.dismiss();return;}
      const tip=this.descriptor();this.current=tip.current;
      if(document.querySelector('dialog[open], .preview-person-menu, .model-menu, .sm__menu, #stage-card:popover-open')){this.dismiss();return;}
      if(!tip.current){this.dismiss();return;}
      if(!visible(tip.target)){this.dismiss();return;}
      const changed=this._shown!==tip.current;
      const update=(id,text)=>{if($(id).textContent!==text)$(id).textContent=text;};
      update('guide-title',tip.title);update('guide-detail',tip.text);
      if(!changed&&this._target===tip.target){this._position?.();return;}
      this.dismiss();this._shown=tip.current;this._target=tip.target;const serial=++this._serial;
      tip.target.setAttribute('data-guide-target','true');const ids=new Set((tip.target.getAttribute('aria-describedby')||'').split(/\s+/).filter(Boolean));ids.add('guide-detail');tip.target.setAttribute('aria-describedby',[...ids].join(' '));
      const parent=document.body;
      if(parent&&host.parentElement!==parent)parent.appendChild(host);
      host.hidden=false;host.style.visibility='hidden';if(host.showPopover)host.showPopover();
      const F=this.runtime,arrow=$('guide-arrow');
      this._position=()=>{
        if(!this.active||serial!==this._serial)return;
        if(!visible(tip.target)){this.schedule();return;}
        F.computePosition(tip.target,host,{strategy:'fixed',placement:tip.placement,middleware:[F.offset(14),F.flip({padding:12,fallbackAxisSideDirection:'end'}),F.shift({padding:12}),F.arrow({element:arrow,padding:18}),F.hide({strategy:'referenceHidden'})]}).then(({x,y,placement,middlewareData})=>{
          if(serial!==this._serial)return;
          host.style.left=x+'px';host.style.top=y+'px';host.style.visibility=middlewareData.hide?.referenceHidden?'hidden':'visible';
          const side=placement.split('-')[0],opposite={top:'bottom',right:'left',bottom:'top',left:'right'}[side];
          Object.assign(arrow.style,{left:middlewareData.arrow?.x==null?'':middlewareData.arrow.x+'px',top:middlewareData.arrow?.y==null?'':middlewareData.arrow.y+'px',right:'',bottom:''});arrow.style[opposite]='-6px';
          const surface=$('guide-surface');surface.style.transformOrigin={top:'bottom center',bottom:'top center',left:'right center',right:'left center'}[side];
          if(changed&&!this._entered&&host.style.visibility==='visible'){
            this._entered=true;
            if(!matchMedia('(prefers-reduced-motion: reduce)').matches)this._animation=F.animate(surface,{opacity:[0,1],transform:['scale(0.96)','scale(1)']},{type:F.spring,stiffness:380,damping:28,mass:.8});
          }
        }).catch(error=>{if(serial!==this._serial)return;this.dismiss();App.setStatus('引导定位失败：'+error.message,'error');});
      };
      this._entered=!changed;
      this._cleanup=F.autoUpdate(tip.target,host,this._position,{ancestorScroll:true,ancestorResize:true,elementResize:true,layoutShift:true});
    },
    act(){
      const target=this._target;
      if($('new-user-guide')?.contains(document.activeElement))target?.focus({preventScroll:true});
      this.remember(this._shown);
      this.refresh();
    },
    async init(runtime){
      if(this._initialized)return;
      try{this.runtime=runtime||await import('./vendor/guide-runtime.js?v=20261101-1');}
      catch(error){App.setStatus('新手引导未能加载，请刷新后从设置中重试。','error');return;}
      this._initialized=true;
      const host=document.createElement('aside');host.id='new-user-guide';host.className='guide-tip';host.setAttribute('popover','manual');host.setAttribute('role','dialog');host.setAttribute('aria-modal','false');host.setAttribute('aria-labelledby','guide-title');host.hidden=true;
      host.innerHTML='<div id="guide-arrow" aria-hidden="true"></div><div id="guide-surface"><button id="guide-skip" type="button" aria-label="关闭此提示"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:x" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg></button><strong id="guide-title"></strong><p id="guide-detail" role="status" aria-live="polite" aria-atomic="true"></p></div>';
      document.body.appendChild(host);
      $('guide-skip').onclick=()=>this.act();
      const reopen=$('guide-restart');if(reopen)reopen.onclick=()=>{$('global-settings-dialog')?.close();if($('app-shell')?.classList.contains('as-open'))$('app-shell-btn')?.click();this.start();};
      const doneOnClick = {references:'.person-card__candidates .ref-candidate', analysis:'#auto-chip'};
      document.addEventListener('click',event=>{
        if(!this.active)return;
        const selector=doneOnClick[this._shown];
        if(selector&&event.target.closest(selector))this.remember(this._shown);
        this.schedule();
      },true);
      document.addEventListener('pointerdown',()=>{
        if(this.active&&document.querySelector('.preview-person-menu, .model-menu, .sm__menu'))this.schedule();
      },true);
      document.addEventListener('keydown',event=>{
        if(!this.active)return;
        if(event.key==='Escape'&&!event.defaultPrevented&&host.contains(event.target)){
          event.preventDefault();
          this.act();
        } else this.schedule();
      });
      for(const id of ['stage-card','global-settings-dialog']){
        $(id)?.addEventListener('toggle',()=>{if(this.active)this.schedule();});
      }
      try{this.active=localStorage.getItem(key)!=='dismissed';this.seen=JSON.parse(localStorage.getItem(lessonKey)||'{}')||{};}catch(_){this.active=true;this.seen={};}
      this.refresh();
    }
  };
  window.App.guide=guide;
  document.addEventListener('DOMContentLoaded',()=>guide.init());
})();
