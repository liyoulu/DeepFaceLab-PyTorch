/* The review page: everything a person must decide before export, one stretch at a time.
   It only reads. Decisions go through the editor model, so they save and undo with the
   project. The timeline shows them in its issue lane; the edit mode shows none of them. */
(function(root,factory){
  const api=factory(typeof module==='object'&&module.exports?require('./sequence-model.js'):root.SequenceModel);
  if(typeof module==='object'&&module.exports)module.exports=api;else api.install(root);
})(typeof window==='object'?window:globalThis,function(S){
  'use strict';
  const OPEN={pending:1,stale:1,deferred:1,queued:1,failed:1};
  const STATE={pending:'待确认',deferred:'稍后',queued:'等补全',applied:'已处理',failed:'补全失败',stale:'需再看'};
  const SUGGEST={original:'无脸',complete:'漏判'};
  const CATEGORIES={flash:'闪脸',unsure:'待定',noface:'无脸',motion:'运动模糊'};
  function category(item){
    if(item.reason==='motion_blur')return 'motion';
    if(item.kind==='manual'||item.suggestion==='complete'||item.reason==='auto_completed')return 'flash';
    if(item.kind==='noface'&&item.suggestion==='original')return 'noface';
    return 'unsure';
  }
  const IDENTITY={identity_unmatched:'身份暂未确认',identity_ambiguous:'人物归属有歧义',alignment_failed:'对齐不可靠',not_detected:'未检出可靠人脸',processing_failed:'处理未完成',manual_unresolved:'人工决定尚未生效'};
  function checkStatus(scan, local){
    if(!scan?.needed)return null;
    if(local?.state==='running'){
      const {done,total}=local;
      return {active:true,text:total&&done>=total?'正在复核片段与运动模糊':
        '逐帧检查中'+(total?' · '+done+' / '+total+' 帧':'')};
    }
    if(local?.state==='queued')return {active:true,text:'逐帧检查排队中'};
    if(local?.state==='failed')return {text:'逐帧检查失败'};
    if(local?.state==='stopped')return {text:'逐帧检查已暂停'};
    if(scan.state==='complete')return scan.motionBlurChecked===false?{text:'待复核运动模糊'}:null;
    if(scan.state==='partial')return {text:scan.done===scan.total?'待复核片段与运动模糊':
      '逐帧检查待继续 · '+scan.done+' / '+scan.total+' 帧'};
    return {text:'待完成逐帧检查'};
  }
  const timeAt=(frame,fps)=>{const seconds=Math.floor(frame/Math.max(1,Number(fps)||30));return String(Math.floor(seconds/60)).padStart(2,'0')+':'+String(seconds%60).padStart(2,'0');};
  function timeRange(place,fps){
    const stamp=frame=>{
      const ticks=Math.round(frame*100/Math.max(1,Number(fps)||30));
      return String(Math.floor(ticks/6000)).padStart(2,'0')+':'+
        String(Math.floor(ticks/100)%60).padStart(2,'0')+'.'+String(ticks%100).padStart(2,'0');
    };
    return stamp(place.start)+' – '+stamp(place.end+1);
  }
  function dotTone(item){
    if(item.state==='applied')return 'done';
    if(category(item)==='flash'&&(item.state==='queued'||item.state==='failed'))return 'repair';
    return 'pending';
  }
  function verdict(item){
    if(item.reason==='motion_blur')return '运动模糊';
    if(item.reason==='legacy')return '无脸 · 旧扫描候选';
    if(item.reason==='auto_completed')return '已自动补全';
    if(item.kind==='identity')return IDENTITY[item.reason]||'人物待确认';
    if(item.kind==='unknown')return '无法判定';
    if(item.kind==='manual')return '手动标记为闪脸';
    return {complete:'闪脸',original:'无脸',confirm:'待定'}[item.suggestion]||'待定';
  }
  function install(w){
    const $=id=>document.getElementById(id);
    const request=async body=>{
      const r=await fetch('/api/sequence/review/items',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
      const data=await r.json();
      if(!r.ok||!Array.isArray(data.items))throw Error((data&&typeof data.detail==='string'&&data.detail)||'审阅清单读取失败，请更新服务后重试');
      return data;
    };
    const node=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;};
    function statusDot(item){
      const dot=node('span','review-dot');
      dot.dataset.tone=dotTone(item);
      dot.setAttribute('aria-hidden','true');
      return dot;
    }
    const firstFrames=new Map();
    let prefetchQueue=[], prefetching=false;
    function sourceFrame(start){
      const location=w.CutEditor.frameLocation(start);
      const asset=location&&w.CutEditor.document()?.assets.find(row=>row.id===location.assetId);
      return asset?.fingerprint?{...location,key:JSON.stringify([asset.path,asset.fingerprint,location.frame])}:null;
    }
    function loadFirstFrame(source){
      let pending=firstFrames.get(source.key);
      firstFrames.delete(source.key);
      if(!pending){
        pending=w.API.getFrame(source.frame,85,source.path,true).then(response=>{
          if(response.ok===false)throw Error('原片帧读取失败');
          return response.blob();
        }).catch(error=>{
          if(firstFrames.get(source.key)===pending)firstFrames.delete(source.key);
          throw error;
        });
      }
      firstFrames.set(source.key,pending);
      if(firstFrames.size>32)firstFrames.delete(firstFrames.keys().next().value);
      return pending;
    }
    async function prefetch(items){
      prefetchQueue=items.map(item=>item.occurrences[0]).filter(Boolean)
        .map(place=>sourceFrame(place.start)).filter(Boolean);
      if(prefetching)return;
      prefetching=true;
      try{
        while(prefetchQueue.length){
          const source=prefetchQueue.shift();
          try{await loadFirstFrame(source);}catch(_){/* The next selection can retry. */}
        }
      }finally{prefetching=false;}
    }
    const page={
      mode:'edit',data:{items:[],summary:{},scans:{},gate:{ok:true,blockers:[]},notices:[]},activeId:null,pending:false,error:'',key:'',epoch:0,loop:null,pane:null,fromExport:false,
      filter:'flash', chooseInitial:true,
      snapshot(){
        const d=w.IdentityReview?.snapshot?.()||w.CutEditor?.document();
        return d?.assets.length?S.clone(d):null;
      },
      /* The document changed: the list and the number on the entry follow it. */
      changed(force=false){clearTimeout(this.timer);if(force)this.key='';this.render();this.timer=setTimeout(()=>void this.refresh(),120);},
      async refresh(force=false){
        const d=this.snapshot();if(!d)return;
        const key=JSON.stringify(d);if(!force&&key===this.key)return;
        const epoch=++this.epoch;this.key=key;this.pending=true;this.render();
        try{const data=await request({document:d});if(epoch!==this.epoch)return;this.data=data;this.scanProject=d.id;this.error='';}
        catch(error){if(epoch===this.epoch)this.error=error.message;this.key='';}
        if(epoch!==this.epoch)return;
        this.pending=false;
        if(!this.current()){
          if(this.loop)w.App.stopPlayback?.();
          this.activeId=null;this.activeClipId=null;this.loop=null;
        }
        if(this.mode==='review'&&!this.activeId){
          const first=this.first();
          if(first)void this.select(first.id);
        }
        this.render();w.CutEditor?.renderTrack();w.AutoIdentity?.render?.();
      },
      items(){return this.data.items;},
      firstFrame(start){
        const source=sourceFrame(start);
        return source?loadFirstFrame(source):null;
      },
      analysisChecks(){
        const doc=w.CutEditor?.document();
        if(!doc||this.scanProject!==doc.id)return [];
        return Object.entries(this.data.scans||{}).flatMap(([id,scan])=>{
          if(!doc.clips.some(c=>c.assetId===id&&c.mode!=='original'))return [];
          const status=checkStatus(scan,w.CutEditor.analysisCheck?.(id));
          return status?[{id,name:scan.name,...status}]:[];
        });
      },
      current(){return this.items().find(item=>item.id===this.activeId)||null;},
      listed(){return this.items().filter(item=>(item.places||item.id===this.activeId&&item.occurrences.length)&&category(item)===this.filter);},
      first(){
        const listed=this.listed();
        if(!this.chooseInitial)return listed.find(item=>OPEN[item.state])||listed[0];
        return listed.find(item=>OPEN[item.state])||this.undecided()[0]||listed[0]||
          this.items().find(item=>item.places&&item.decision?.source!=='motion_blur');
      },
      /* 待办 = 有要换的位置、还没给结论的（"稍后"仍算待办，但不挡导出检查以外的事）。 */
      undecided(){return this.items().filter(item=>item.places&&OPEN[item.state]);},
      /* The next stretch that still needs an answer, after the current one, wrapping around. */
      next(){
        const list=this.listed().filter(item=>OPEN[item.state]),at=list.findIndex(item=>item.id===this.activeId);
        return (at>=0?list[at+1]:null)||list.find(item=>item.id!==this.activeId)||null;
      },
      async gate(){const document=this.snapshot();return document?(await request({document})).gate:this.data.gate;},
      blockText(){return (this.data.gate.blockers||[]).map(b=>b.message).join(' · ');},
      at(frame){return this.items().find(item=>item.occurrences.some(place=>place.start<=frame&&frame<=place.end))||null;},
      async open(fromExport=false,focus=null,clipId=null){
        if(this.mode!=='review'){
          this.pane=document.querySelector('#insp-tabs [aria-selected="true"]')?.dataset.pane||'insp-face';
          this.mode='review';$('app').classList.add('review-mode');
          this.filter='flash';this.chooseInitial=true;
        }
        $('app').classList.add('inspector-open');
        $('inspector-toggle')?.setAttribute('aria-expanded','true');
        this.fromExport=!!fromExport;
        this.activeId=focus||this.activeId||this.first()?.id||null;
        this.render();void this.refresh(true);
        const item=this.current();
        if(item&&item.occurrences.length)await this.select(item.id,clipId);
      },
      close(){
        if(this.mode!=='review')return;
        w.App.stopPlayback?.();
        prefetchQueue=[];
        this.mode='edit';this.activeId=null;this.activeClipId=null;this.loop=null;this.fromExport=false;
        $('app').classList.remove('review-mode');
        w.CutEditor?.renderTrack();this.render();
        if(this.pane)document.querySelector('#insp-tabs [data-pane="'+this.pane+'"]')?.click();
      },
      /* Show one stretch on the same preview and timeline the edit mode uses. */
      async select(id,clipId=null){
        const item=this.items().find(item=>item.id===id);if(!item)return;
        w.App.stopPlayback?.();
        this.filter=category(item);this.chooseInitial=false;
        this.activeId=id;
        const where=item.occurrences.find(place=>place.clipId===clipId)||item.occurrences[0];
        this.activeClipId=where?.clipId??null;
        this.loop=where?[where.start,where.end]:null;
        if(where)w.CutEditor.selectReviewClip(where.clipId);
        this.render();w.CutEditor.renderTrack?.();
        if(!where)return;
        const ready=w.App.seekFrame(where.start,false,{reviewFirstFrame:true});
        const remaining=this.listed().filter(row=>row.id!==id&&OPEN[row.state]);
        const next=this.next();
        const offset=Math.max(0,remaining.indexOf(next));
        void prefetch([...remaining.slice(offset),...remaining.slice(0,offset)].slice(0,6));
        await ready;
      },
      decide(decision){
        const item=this.current();if(!item||this.pending||item.kind==='identity'||!OPEN[item.state])return;
        const follow=this.next();                       // chosen before the answer changes the list
        if(!w.CutEditor.decideReviewItem(item,decision))return;
        this.activeId=follow&&follow.id!==item.id?follow.id:null;
        if(!this.activeId){this.activeClipId=null;this.loop=null;w.App.stopPlayback?.();}
        if(this.activeId)void this.select(this.activeId);
        this.changed();
      },
      retry(){
        const item=this.current();if(item)this.error=w.CutEditor.retryScan(item)?'':'无法重新扫描';
        this.render();
      },
      openIdentity(item){
        if(!w.IdentityReview)return;
        const fromExport=this.fromExport,clipId=this.activeClipId;
        this.close();
        w.IdentityReview.returnToReview=()=>{
          const current=this.items().find(row=>row.id===item.id&&OPEN[row.state]);
          void this.open(fromExport,current?.id,clipId);
          this.changed(true);
        };
        void w.IdentityReview.open(item.id,undefined,true);
      },
      render(){
        if(!$('insp-review-page'))return;
        const card=$('review-page-card'),list=$('review-page-list');
        document.querySelectorAll('#workspace-mode [data-mode]').forEach(b=>b.setAttribute('aria-selected',String(b.dataset.mode===this.mode)));
        card.replaceChildren();list.replaceChildren();
        const notice=$('review-page-notice');
        if(notice)notice.textContent=this.error;
        if(this.mode!=='review')return;
        const tabs=node('div','seg review-status-switch');
        tabs.setAttribute('role','group');
        tabs.setAttribute('aria-label','问题类型');
        for(const [key,label] of Object.entries(CATEGORIES)){
          const selected=key===this.filter;
          const toggle=node('button',selected?'seg__item is-on':'seg__item',label);
          toggle.type='button';toggle.setAttribute('aria-pressed',String(selected));
          toggle.onclick=()=>{
            if(selected)return;
            this.filter=key;this.chooseInitial=false;this.activeId=null;this.activeClipId=null;this.loop=null;
            w.App.stopPlayback?.();
            const first=this.first();
            if(first)void this.select(first.id);else this.render();
          };
          tabs.append(toggle);
        }
        list.append(tabs);
        const listed=this.listed(),item=this.current();
        if(this.filter==='unsure'){
          const open=listed.filter(row=>OPEN[row.state]);
          if(open.length){
            const bulk=node('div','review-bulk'),all=node('button','btn btn--quiet','全部保留原画');
            all.type='button';
            all.setAttribute('aria-label','全部保留原画，共 '+open.length+' 处待定');
            all.onclick=()=>{
              if(w.CutEditor.keepIdentityEventsOriginal(open)){
                this.activeId=null;this.activeClipId=null;this.loop=null;w.App.stopPlayback?.();
                this.changed(true);
              }
            };
            bulk.append(all,node('div','review-hint','这些短空档两侧都见过人脸但证据不足。一次保留原画，之后可在「编辑」撤销。'));
            list.append(bulk);
          }
        }
        const table=node('table','review-table');
        table.setAttribute('aria-label',CATEGORIES[this.filter]+'条目');
        const body=node('tbody');
        for(const other of listed){
          const row=node('tr','review-item');
          const label=node('td');
          const button=node('button','review-item__label');
          button.type='button';
          const place=other.occurrences.find(place=>other.id===this.activeId&&place.clipId===this.activeClipId)||other.occurrences[0];
          const range=timeRange(place,w.App.state.fps);
          button.setAttribute('aria-label',verdict(other)+'，'+STATE[other.state]+'，'+range);
          button.append(statusDot(other),node('span','',verdict(other)));
          label.append(button);
          row.append(label,node('td','review-when',range));
          if(other.id===this.activeId)row.setAttribute('aria-current','true');
          row.title='成片 '+timeAt(other.occurrences[0].start,w.App.state.fps)+' · '+(other.reason==='marked'?'你标记的':verdict(other));
          row.onclick=()=>{void this.select(other.id);};
          body.append(row);
        }
        table.append(body);
        if(listed.length)list.append(table);
        if(!item){
          if(!listed.length&&!this.pending&&!this.error)card.append(node('div','review-verdict','暂无「'+CATEGORIES[this.filter]+'」条目'));
          else if(this.pending)card.append(node('div','review-hint','正在读取审阅清单…'));
          else if(!listed.length)card.append(node('div','review-hint','审阅条目加载失败'));
          else{
            card.append(node('div','review-verdict','这一轮审阅完了'));
            const done={};for(const other of this.items())if(other.places&&other.state!=='pending')done[other.state]=(done[other.state]||0)+1;
            card.append(node('div','review-step',Object.entries(done).map(([state,count])=>STATE[state]+' '+count+' 段').join(' · ')||''));
          }
          return;
        }
        card.append(node('div','review-step',''));
        card.lastChild.append('第 ',Object.assign(node('b','',String(listed.findIndex(x=>x.id===item.id)+1))),' / '+listed.length+' 段');
        const where=item.occurrences.find(place=>place.clipId===this.activeClipId)||item.occurrences[0];
        const head=node('div','review-verdict review-verdict--detail');
        const label=node('span','review-item__label');
        label.append(statusDot(item),node('span','',verdict(item)));
        head.append(label);
        head.append(node('small','',item.seconds.toFixed(2)+' 秒 · 成片 '+timeAt(where.start,w.App.state.fps)));
        card.append(head);
        if(item.kind==='identity'&&item.state!=='applied'){
          const geometry=item.reason==='alignment_failed'||item.reason==='not_detected';
          const open=node('button','btn',geometry?'修复':'选择人物');open.type='button';
          open.onclick=geometry?()=>void w.MergeAnalysis?.openRepair({
            start:item.start,end:item.end,assetId:item.assetId,clipId:where.clipId,sequenceStart:where.start
          }):()=>this.openIdentity(item);
          const original=node('button','btn btn--quiet','忽略');
          original.type='button';
          original.onclick=()=>{
            if(w.CutEditor.keepIdentityEventsOriginal([item])){
              const follow=this.next();
              this.activeId=null;this.activeClipId=null;this.loop=null;
              w.App.stopPlayback?.();
              if(follow)void this.select(follow.id);
              this.changed(true);
            }
          };
          const choices=node('div','review-choices');
          choices.append(open,original);
          card.append(choices);
          return;
        }
        if(item.decision?.source==='verified_scan'||item.decision?.source==='motion_blur'){
          const inspect=node('button','btn btn--quiet','重新审阅');
          inspect.type='button';inspect.onclick=()=>{
            if(w.CutEditor.decideReviewItem(item,'deferred')){
              this.changed(true);
            }
          };
          card.append(inspect);
        }
        if(!OPEN[item.state]){
          const description=item.decision?.source==='motion_blur'?'自动跳过审阅':
            STATE[item.state]+(item.decision&&item.decision.decision?'：'+(item.decision.decision==='original'?'忽略':SUGGEST[item.decision.decision]||STATE[item.decision.decision]):'')+' · 可在「编辑」里撤销';
          card.append(node('div','review-hint',description));
          return;
        }
        const actions=node('div','review-actions');
        if(category(item)==='noface'){
          const confirm=node('button','btn','确认');
          confirm.type='button';confirm.onclick=()=>this.decide('original');
          actions.append(confirm);
        }else if(item.state==='queued'||item.state==='failed'){
          const repair=node('button','btn','修复');
          repair.type='button';repair.onclick=()=>void w.MergeAnalysis?.openRepair({
            start:item.start,end:item.end,assetId:item.assetId,clipId:where.clipId,sequenceStart:where.start
          });
          const original=node('button','btn btn--quiet','忽略');
          original.type='button';original.onclick=()=>this.decide('original');
          const choices=node('div','review-choices');
          choices.append(repair,original);
          actions.append(choices);
        }else if(item.kind==='unknown'){
          const again=node('button','btn','重试这一段');again.type='button';again.onclick=()=>this.retry();
          const keep=node('button','btn','忽略');keep.type='button';keep.onclick=()=>this.decide('original');
          actions.append(again,keep,node('div','review-hint','这些帧无法解码或检测失败。可以重试，或忽略这段。'));
        }else{
          const choices=node('div','review-choices');
          const add=(label,decision,cls)=>{const b=node('button',cls,label);b.type='button';b.onclick=()=>this.decide(decision);choices.append(b);return b;};
          if(item.kind==='manual')add('确认漏判','complete','btn'),add('改成无脸','original','btn btn--quiet'),add('取消标记','deferred','btn btn--quiet');
          else{
            if(SUGGEST[item.suggestion])add('确认',item.suggestion,'btn');
            add('无脸','original',SUGGEST[item.suggestion]?'btn btn--quiet':'btn');
            add('漏判','complete',SUGGEST[item.suggestion]?'btn btn--quiet':'btn');
            add('稍后','deferred','btn btn--quiet');
          }
          actions.append(choices);
        }
        if(item.places>1)actions.append(node('div','review-hint','这段素材在成片里用了 '+item.places+' 处，你的决定会一起生效。'));
        card.append(actions);
      },
    };
    w.CutEditor.reviewPage=page;  // on the editor object: the lint allows no new global
    document.addEventListener('DOMContentLoaded',()=>{
      const click=(id,fn)=>{const n=$(id);if(n)n.onclick=fn;};
      document.querySelectorAll('#workspace-mode [data-mode]').forEach(b=>b.onclick=()=>{if(b.dataset.mode==='review')void page.open();else page.close();});
      click('btn-export-review',()=>{w.ExportFlow?.close?.();void page.open(true);});
      document.addEventListener('keydown',e=>{
        if(e.key!=='Escape'||page.mode!=='review'||document.querySelector('dialog[open],.sm__menu,.timeline-ctx-menu'))return;
        if(e.target.closest('input,textarea,select'))return;
        e.preventDefault();page.close();
      });
      page.changed(true);
    });
  }
  return {install,verdict};
});
