/* A single review context: timeline occurrence -> full-size frame -> decision. */
(function(root,factory){
  const api=factory(typeof module==='object'&&module.exports?require('./sequence-model.js'):root.SequenceModel);
  if(typeof module==='object'&&module.exports)module.exports=api;else api.install(root);
})(typeof window==='object'?window:globalThis,function(S){
  'use strict';
  const labels={identity_unmatched:'身份暂未确认',identity_ambiguous:'人物归属有歧义',alignment_failed:'对齐不可靠',not_detected:'未检出可靠人脸',processing_failed:'处理未完成',manual_unresolved:'人工决定尚未生效'};
  const boxKey=box=>[box.assetId,box.frame,...box.rect].join(':');
  const timeAt=(frame,fps)=>{const seconds=Math.floor(frame/Math.max(1,Number(fps)||30));return String(Math.floor(seconds/60)).padStart(2,'0')+':'+String(seconds%60).padStart(2,'0');};
  function mapEvent(doc,event){
    const clip=S.layout(doc).find(c=>c.id===event.clipId&&c.assetId===event.assetId);if(!clip)return null;
    const lower=source=>{let lo=clip.sequenceIn,hi=clip.sequenceOut;while(lo<hi){const mid=Math.floor((lo+hi)/2);if(S.at(doc,mid).sourceFrame<source)lo=mid+1;else hi=mid;}return lo;};
    const start=lower(event.start),end=lower(event.end+1)-1;
    return start<=end&&start<clip.sequenceOut?{...event,sequenceStart:start,sequenceEnd:end}:null;
  }
  function locate(doc,event,source){
    const mapped=mapEvent(doc,event);if(!mapped)return null;
    let lo=mapped.sequenceStart,hi=mapped.sequenceEnd;
    while(lo<hi){const mid=Math.floor((lo+hi)/2);if(S.at(doc,mid).sourceFrame<source)lo=mid+1;else hi=mid;}
    return lo;
  }
  function install(w){
    const $=id=>document.getElementById(id);
    const request=async body=>{const r=await fetch('/api/sequence/review',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const data=await r.json();if(!r.ok||!Array.isArray(data.events)||body.frame!==undefined&&!data.facesByClip)throw Error(data.detail||'检查状态读取失败，请更新服务后重试');return data;};
    const review={opened:false,data:new Map(),activeId:null,selected:new Map(),batch:new Set(),filter:'',feedback:'',error:'',pending:false,frameFaces:[],frameReady:false,
      tally:{confirmed:0,ignored:0,original:0,noticed:false},
      snapshot(){const d=w.CutEditor?.document();if(!d?.assets.length)return null;const copy=S.clone(d);
        copy.config=S.clone(w.App.state.config);copy.detector=w.App.state.detector;copy.landmarker=w.App.state.landmarker;copy.identityThreshold=w.MergeIdentity.settings().threshold;
        const a=copy.assets.find(a=>a.path===w.App.state.videoPath);if(a){a.angleSegments=S.clone(w.App.state.angleSegments||[]);a.identityThresholdRanges=w.MergeIdentityFix?.ranges?.()||[];}return copy;},
      changed(force=false){const d=this.snapshot(),key=d?JSON.stringify(d):'';if(!force&&key===this.key)return;
        if(this.project!==d?.id){this.leave();this.data.clear();this.batch.clear();this.activeId=null;this.project=d?.id;this.tally={confirmed:0,ignored:0,original:0,noticed:false};}
        this.key=key;this.pending=!!d;this.error='';this.framePending(false);clearTimeout(this.timer);
        if(d)this.timer=setTimeout(()=>this.refresh(d,key),100);else this.pending=false;this.render();},
      async refresh(d=this.snapshot(),key=this.key){
        if(!d)return;this.pending=true;this.render();
        const assets=d.assets.filter(a=>w.AutoIdentity?.ready(a)&&d.clips.some(c=>c.assetId===a.id));
        const results=await Promise.all(assets.map(async a=>{try{return {id:a.id,result:await request({document:d,assetId:a.id})};}catch(e){return {id:a.id,error:e.message};}}));
        if(key!==this.key)return;this.data.clear();this.error=results.filter(r=>r.error).map(r=>r.error).join('；');this.notices=[...new Set(results.flatMap(r=>r.result?.notices||[]))].join('；');
        for(const r of results)if(r.result)this.data.set(r.id,r.result.events);
        this.pending=false;const ids=new Set(this.events().map(e=>e.id));this.batch=new Set([...this.batch].filter(id=>ids.has(id)));
        this.render();w.CutEditor?.renderTrack();w.App?.renderFaceSection();w.AutoIdentity?.render?.();
        // 从完成卡进来时列表可能还没到：数据一到就补选第一处，别停在空复核。
        if(this.opened&&!this.activeId){const first=this.visible()[0];if(first){await this.selectEvent(first.id);return;}}
        if(this.opened)await this.frameCommitted();
      },
      events(){const d=w.CutEditor?.document();if(!d)return [];return [...this.data.values()].flat().map(e=>mapEvent(d,e)).filter(Boolean).sort((a,b)=>a.sequenceStart-b.sequenceStart||a.id.localeCompare(b.id));},
      pendingEvents(){return this.events().filter(e=>e.state!=='resolved');},
      visible(){const resolved=$('review-show-resolved')?.checked;return this.events().filter(e=>(resolved||e.state!=='resolved')&&(!this.filter||(this.filter==='unknown'?!e.personIds.length:e.personIds.includes(this.filter))));},
      neighbour(delta){const list=this.visible(),at=list.findIndex(e=>e.id===this.activeId),current=this.current();if(at>=0)return list[at+delta];if(!current)return delta>0?list[0]:undefined;return delta>0?list.find(e=>e.sequenceStart>current.sequenceStart):list.findLast(e=>e.sequenceStart<current.sequenceStart);},
      current(){return this.events().find(e=>e.id===this.activeId);},
      count(person){const d=w.CutEditor?.document();if(this.pending||this.error||d?.assets.some(a=>d.clips.some(c=>c.assetId===a.id&&c.mode!=='original')&&!w.AutoIdentity?.ready(a)))return null;const events=this.pendingEvents().filter(e=>!person||e.personIds.includes(person));return new Set(events.map(e=>e.assetId+':'+e.sourceEventId)).size;},
      async open(id,filter,panel=false){
        this.changed();
        this.panelMode=!!panel;this.tally={confirmed:0,ignored:0,original:0,noticed:false};
        if(!this.opened){this.previousPane=document.querySelector('#insp-tabs [aria-selected="true"]')?.dataset.pane||'insp-face';this.previousScroll=$(this.previousPane)?.scrollTop||0;this.returnFocus=document.activeElement;}
        this.opened=true;if(filter!==undefined)this.filter=filter;else if(id)this.filter='';const label=$('preview-detection').querySelector('.preview-panel__label');if(this.previousLabel===undefined)this.previousLabel=label.textContent;label.textContent='原画 · 选择人脸';
        if(panel){w.App.showInspector?.('insp-review');$('app').classList.add('inspector-open');}
        else this.showPop(true);
        $('preview-area').classList.add('review-mode');
        const event=this.events().find(e=>e.id===id)||this.visible()[0];
        if(event)await this.selectEvent(event.id);else{this.activeId=null;this.render();}
      },
      leave(){const wasOpen=this.opened;this.opened=false;this.displayed=null;this.frameReady=false;this.frameFaces=[];this.selected.clear();this.frameEpoch=(this.frameEpoch||0)+1;this.drawBoxes();
        $('preview-area')?.classList.remove('review-mode');
        if(wasOpen&&w.Preview?._lastDetection?.img)w.Preview._drawImage(w.Preview.canvasDetection,w.Preview._lastDetection.img,w.Preview._lastDetection.faces);
        const label=$('preview-detection')?.querySelector('.preview-panel__label');if(label&&this.previousLabel!==undefined){label.textContent=this.previousLabel;delete this.previousLabel;}},
      close(){
        const pane=this.previousPane,scroll=this.previousScroll,focus=this.returnFocus;
        const returnToReview=this.returnToReview;
        this.returnToReview=null;
        this.leave();this.showPop(false);
        if(this.panelMode){w.App.showInspector?.(pane||'insp-face');if($(pane))$(pane).scrollTop=scroll||0;}
        if(focus?.isConnected)focus.focus({preventScroll:true});
        this.panelMode=false;
        returnToReview?.();
      },
      // 时间轴决策条：锚在事件上方，确认/忽略/保留原画就地完成，不再整栏接管检查器。
      showPop(show){
        let pop=$('review-pop');
        if(!pop&&show){
          pop=document.createElement('div');pop.id='review-pop';pop.hidden=true;
          const head=document.createElement('div');head.className='rp-head';
          const prev=document.createElement('button');prev.id='rp-prev';prev.type='button';prev.className='btn btn--quiet';prev.title='上一处';prev.textContent='‹';
          const title=document.createElement('span');title.id='rp-title';
          const next=document.createElement('button');next.id='rp-next';next.type='button';next.className='btn btn--quiet';next.title='下一处';next.textContent='›';
          const close=document.createElement('button');close.id='rp-close';close.type='button';close.className='btn btn--quiet';close.title='结束复核 · Esc';close.textContent='×';
          head.append(prev,title,next,close);
          const faces=document.createElement('div');faces.id='rp-faces';faces.hidden=true;
          const actions=document.createElement('div');actions.className='rp-actions';
          const person=document.createElement('select');person.id='rp-person';person.className='select';person.setAttribute('aria-label','将所选人脸确认为');
          const confirm=document.createElement('button');confirm.id='rp-confirm';confirm.type='button';confirm.className='btn';confirm.textContent='确认';
          const ignore=document.createElement('button');ignore.id='rp-ignore';ignore.type='button';ignore.className='btn btn--quiet';ignore.textContent='忽略误检';
          const original=document.createElement('button');original.id='rp-original';original.type='button';original.className='btn btn--quiet';original.textContent='忽略';
          actions.append(person,confirm,ignore,original);
          const batch=document.createElement('button');batch.id='rp-batch';batch.type='button';batch.className='btn btn--quiet rp-batch';batch.textContent='全部位置…';
          pop.append(head,faces,actions,batch);
          document.getElementById('timeline')?.append(pop);
          $('rp-prev').onclick=()=>{const e=this.neighbour(-1);if(e)this.selectEvent(e.id);};
          $('rp-next').onclick=()=>{const e=this.neighbour(1);if(e)this.selectEvent(e.id);};
          $('rp-close').onclick=()=>this.close();
          $('rp-confirm').onclick=()=>this.decide($('rp-person').value);
          $('rp-ignore').onclick=()=>this.decide();
          $('rp-original').onclick=()=>{const e=this.current();if(e)this.original([e]);};
          $('rp-batch').onclick=()=>{this.close();this.open(this.activeId,undefined,true);};
        }
        if(!pop)return;
        pop.hidden=!show;
        if(show)this.renderPop();
      },
      renderPop(){
        const pop=$('review-pop');if(!pop||pop.hidden)return;
        const d=w.CutEditor?.document(),e=this.current(),vis=this.visible(),at=vis.findIndex(x=>x.id===e?.id);
        $('rp-title').textContent=e?((at>=0?((at+1)+'/'+vis.length+' · '):'')+(labels[e.reason]||'需要检查')+' · '+timeAt(e.sequenceStart,d.settings.fps))
          :this.pending?'正在读取检查列表'
          :(this.tally.confirmed+this.tally.ignored+this.tally.original)>0?'全部处理完成 · 确认 '+this.tally.confirmed+' / 忽略 '+this.tally.ignored+' / 原画 '+this.tally.original
          :'全部处理完成';
        $('rp-prev').disabled=!this.neighbour(-1);$('rp-next').disabled=!this.neighbour(1);
        const select=$('rp-person'),old=select.value;select.replaceChildren();select.add(new Option('选择人物',''));for(const p of d.people)select.add(new Option(p.name+(p.model?'':' · 不换脸'),p.id));if([...select.options].some(o=>o.value===old))select.value=old;
        const actionable=!!e&&e.state!=='resolved'&&!this.pending;
        $('rp-confirm').disabled=!actionable;$('rp-ignore').disabled=!actionable;$('rp-original').disabled=!e||this.pending||e.state==='resolved';
        const faces=$('rp-faces');faces.replaceChildren();
        if(actionable){
          for(const face of this.frameFaces){
            const b=document.createElement('button');b.type='button';b.className='btn btn--quiet rp-face';
            b.textContent='人脸 '+(face.faceIdx+1)+' · '+(labels[face.status]||({matched:'已确认',manual_ignored:'已忽略',original_person:'已忽略人物'}[face.status])||face.status);
            b.setAttribute('aria-pressed',String(this.selected.has(boxKey(face))));
            b.onclick=()=>{this.toggle(face);};
            faces.append(b);
          }
          faces.hidden=!this.frameFaces.length;
        }else faces.hidden=true;
        // 锚到事件在时间轴上的位置（跟随播放头所在事件，水平夹在轨道内）。
        const timeline=$('timeline'),sb=$('track-scrollbar');
        if(timeline&&sb&&e){const ppf=(w.Timeline&&w.Timeline._pxPerFrame)||1;
          const x=e.sequenceStart*ppf-sb.scrollLeft;
          pop.style.left=Math.max(8,Math.min(x-30,timeline.clientWidth-pop.offsetWidth-8))+'px';
          pop.style.bottom=Math.round(timeline.clientHeight*.58)+'px';
        }
      },
      async selectEvent(id){const e=this.events().find(e=>e.id===id);if(!e)return;this.activeId=id;this.feedback='';this.selected.clear();this.framePending();
        w.CutEditor.selectReviewClip(e.clipId);this.render();await w.App.seekFrame(e.sequenceStart);},
      async seek(source){const e=this.current(),d=w.CutEditor.document();if(e){const target=locate(d,e,source);if(target!==null)await w.App.seekFrame(target);}},
      framePending(clearImage=true){if(clearImage)this.displayed=null;this.frameReady=false;this.frameEpoch=(this.frameEpoch||0)+1;this.frameFaces=[];this.selected.clear();this.drawBoxes();},
      async frameCommitted(displayed){
        if(!this.opened)return;const e=this.current(),point=S.at(w.CutEditor.document(),w.App.state.currentFrame);
        if(displayed)this.displayed=displayed;
        this.framePending(false);this.render();if(!e||point?.clip.id!==e.clipId||point.sourceFrame<e.start||point.sourceFrame>e.end||
          this.displayed?.sequenceFrame!==w.App.state.currentFrame||this.displayed.path!==point.asset.path||this.displayed.sourceFrame!==point.sourceFrame||this.displayed.fingerprint!==point.asset.fingerprint)return;
        const epoch=this.frameEpoch,key=this.key,d=this.snapshot();
        try{const result=await request({document:d,assetId:e.assetId,frame:point.sourceFrame,includeEvents:false});
          if(epoch!==this.frameEpoch||key!==this.key||!this.opened)return;
          this.frameFaces=(result.facesByClip[e.clipId]||[]).map(face=>({...face,assetId:e.assetId}));this.frameReady=true;
          if(result.warningsByClip?.[e.clipId]?.length)this.feedback='这次选择未能对应到画面中的一张脸。请重新选脸，或忽略这段画面。';
        }catch(error){if(epoch===this.frameEpoch)this.feedback=error.message;}
        if(epoch===this.frameEpoch)this.render();
      },
      toggle(box){if(!this.frameReady)return;const key=boxKey(box);if(this.selected.has(key))this.selected.delete(key);else this.selected.set(key,box);this.renderActions();this.drawBoxes();},
      decide(person,{addReference=false}={}){if(!this.frameReady||!this.selected.size||this.pending)return;const boxes=[...this.selected.values()];
        if(person&&boxes.some(b=>!b.canConfirm)){this.feedback='此人脸对齐不可靠，请校正或忽略这段';this.render();return;}
        if(addReference&&!boxes.some(b=>Array.isArray(b.embedding)&&b.embedding.length)){this.feedback='所选人脸缺少有效特征，请直接确认或改选更清晰的帧';this.render();return;}
        const tracks=this.current()?.trackBoxes||{};
        const expanded=person?boxes.flatMap(box=>(tracks[box.trackId]||[box]).map(face=>({...face,assetId:box.assetId}))):boxes;
        const confirmed=[...new Map(expanded.map(box=>[boxKey(box),box])).values()];
        const ok=person?w.CutEditor.confirmIdentityBoxes(confirmed,person,{addReference}):w.CutEditor.ignoreIdentityBoxes(boxes);
        if(ok){
          this.feedback=addReference
            ?'已确认 '+confirmed.length+' 个人脸并加入参考，正在快速重算全片同角度画面；可撤销'
            :'已保存 '+confirmed.length+' 个人脸的'+(person?'确认':'忽略')+'决定，正在核对是否生效；可撤销';
          if(person)this.tally.confirmed+=confirmed.length;else this.tally.ignored+=boxes.length;
          this.changed(true);
          if(addReference&&w.AutoIdentity?.eligible?.()&&!w.AutoIdentity.busy)void w.AutoIdentity.start();
        }this.render();},
      original(events){if(!events.length||this.pending)return;const ok=w.CutEditor.keepIdentityEventsOriginal(events);
        if(ok){this.tally.original+=new Set(events.map(e=>e.assetId+':'+e.start+':'+e.end)).size;
          this.feedback='已将 '+new Set(events.map(e=>e.assetId+':'+e.start+':'+e.end)).size+' 段已选画面设为忽略，可一次撤销';this.batch.clear();this.changed(true);}this.render();},
      renderActions(){
        const selected=[...this.selected.values()],count=selected.length,person=$('auto-review-person').value;
        const canConfirm=this.frameReady&&!!count&&!this.pending&&!selected.some(b=>!b.canConfirm)&&!!person;
        $('auto-review-confirm').disabled=!canConfirm;
        const confirmRef=$('auto-review-confirm-ref');
        if(confirmRef)confirmRef.disabled=!canConfirm||!selected.some(b=>Array.isArray(b.embedding)&&b.embedding.length);
        $('auto-review-ignore').disabled=!this.frameReady||!count||this.pending;
        const trackSelected=selected.some(box=>(this.current()?.trackBoxes?.[box.trackId]?.length||0)>1);
        $('auto-review-confirm').textContent=trackSelected?'确认所选轨迹':count?'确认所选 '+count+' 个人脸':'确认此人脸';$('auto-review-ignore').textContent=count?'忽略所选 '+count+' 个误检':'忽略此误检';
        document.querySelectorAll('#auto-review-candidates button').forEach(b=>b.setAttribute('aria-pressed',String(this.selected.has(b.dataset.box))));
      },
      render(){
        w.App?.guide?.schedule();
        if(!$('insp-review'))return;
        const events=this.visible(),e=this.current(),count=this.count(),summary=$('identity-review-open');
        // 全部处理完：明确播报本轮结果（徽标消失太隐晦，用户需要知道“检查完了、结果如何”）。
        const left=this.pendingEvents().length;
        if(this.opened&&!this.pending&&!left&&(this.tally.confirmed+this.tally.ignored+this.tally.original)>0&&!this.tally.noticed){
          this.tally.noticed=true;
          w.App.setStatus?.('复核完成：确认 '+this.tally.confirmed+' 张人脸 · 忽略 '+this.tally.ignored+' 处误检 · 不换脸 '+this.tally.original+' 段 · 时间轴与预览已按决定生效，可直接导出','ok');
        }
        if(summary){summary.textContent=this.pending?'正在更新检查状态':this.error?'检查状态需重试':count===null?'尚未完成分析':'待检查 '+count+' 处';
        summary.title='项目成片范围的源事件数；重复使用的位置在检查列表中分别显示';}
        $('review-feedback').textContent=this.error||this.feedback||this.notices||(this.pending?'正在核对人工决定…':'');$('review-retry').hidden=!this.error;
        if(!this.opened)return;
        const visibles=this.visible(),at=visibles.findIndex(x=>x.id===e?.id);
        $('auto-review-title').textContent=e?((at>=0?(at+1)+'/'+visibles.length+' · ':'')+(labels[e.reason]||'需要检查')):this.pending?'正在读取检查列表':'请选择一个需要检查的位置';
        const d=w.CutEditor.document(),a=e&&d.assets.find(a=>a.id===e.assetId);
        $('review-scope').textContent=e?a.name+' · 成片 '+timeAt(e.sequenceStart,d.settings.fps)+'–'+timeAt(e.sequenceEnd,d.settings.fps):'';
        $('auto-review-previous').disabled=!this.neighbour(-1);$('auto-review-next').disabled=!this.neighbour(1);
        $('auto-review-original').disabled=!e||this.pending||e.state==='resolved';
        $('auto-review-original').title='如果这段画面在片中重复使用，重复位置也会跳过换脸';
        const select=$('auto-review-person'),old=select.value;select.replaceChildren();select.add(new Option('选择人物',''));for(const p of d.people)select.add(new Option(p.name+(p.model?'':' · 不换脸'),p.id));if([...select.options].some(o=>o.value===old))select.value=old;
        const filter=$('review-filter'),value=this.filter;filter.replaceChildren();filter.add(new Option('全部待检查',''));filter.add(new Option('人物待定','unknown'));for(const p of d.people)filter.add(new Option(p.name,p.id));filter.value=value;
        const images=$('auto-review-images');if(images.dataset.event!==e?.id){images.dataset.event=e?.id||'';images.replaceChildren();for(const frame of e?.previewFrames||[]){const b=document.createElement('button');b.type='button';b.className='review-context-frame';b.setAttribute('aria-label','定位源帧 '+frame);const img=document.createElement('img');img.alt='源帧 '+frame;img.src='/api/preview/frame/'+frame+'?src=original&path='+encodeURIComponent(a.path);const caption=document.createElement('span');caption.textContent='源帧 '+frame;b.append(img,caption);b.onclick=()=>this.seek(frame);images.append(b);}}
        const point=S.at(d,w.App.state.currentFrame);
        // 建议修法：身份问题就是面板里的确认/保留原画/忽略误检，不再单独指路；
        // 对齐/检出/处理失败需要诊断流程才能修，给一个直达按钮。
        const suggest=$('review-suggest');if(suggest){suggest.replaceChildren();
          if(e&&e.state!=='resolved'&&!this.pending&&['alignment_failed','not_detected','processing_failed'].includes(e.reason)){
            const diagnose=()=>w.MergeAnalysis?.diagnoseRange({start:e.start,end:e.end,clipId:e.clipId});
            const fixes={
              alignment_failed:'建议修法：诊断此片段（重标五官）',
              not_detected:'建议修法：诊断此片段（重新检测）',
              processing_failed:'建议修法：诊断此片段'
            };
            const b=document.createElement('button');b.type='button';b.className='btn btn--quiet';b.textContent=fixes[e.reason];b.onclick=()=>diagnose();
            suggest.append(b);suggest.hidden=false;
          } else suggest.hidden=true;
        }
        const candidates=$('auto-review-candidates');candidates.replaceChildren();for(const face of this.frameFaces){const b=document.createElement('button');b.type='button';b.className='btn btn--quiet';b.dataset.box=boxKey(face);b.textContent='人脸 '+(face.faceIdx+1)+' · '+(labels[face.status]||({matched:'已确认',manual_ignored:'已忽略',original_person:'已忽略人物'}[face.status])||face.status);b.setAttribute('aria-label','源帧 '+face.frame+'，'+b.textContent);b.onclick=()=>this.toggle(face);candidates.append(b);}
        const list=$('review-event-list');list.replaceChildren();for(const event of events){const row=document.createElement('div');row.className='review-index-row';const checkbox=document.createElement('input');checkbox.type='checkbox';checkbox.checked=this.batch.has(event.id);checkbox.disabled=event.state==='resolved'||this.pending;checkbox.setAttribute('aria-label','选择成片 '+timeAt(event.sequenceStart,d.settings.fps)+' 的问题');checkbox.onchange=()=>{if(checkbox.checked)this.batch.add(event.id);else this.batch.delete(event.id);this.renderBatch();};const b=document.createElement('button');b.type='button';b.className='btn btn--quiet';b.textContent=timeAt(event.sequenceStart,d.settings.fps)+' · '+(labels[event.reason]||'待检查')+' · '+({pending:'待处理',partial:'部分处理',resolved:'已处理'}[event.state]);b.setAttribute('aria-pressed',String(event.id===this.activeId));b.onclick=()=>this.selectEvent(event.id);row.append(checkbox,b);list.append(row);}
        $('review-index-summary').textContent='检查列表 · '+this.pendingEvents().length+' 个出现位置';this.renderBatch();this.renderActions();this.drawBoxes();
        this.renderPop();
        // 完成后卡片上的"待检查 N 处"要跟着复核结论走，不等下一次分析。
        w.AutoIdentity?.render?.();
      },
      renderBatch(){const chosen=this.events().filter(e=>this.batch.has(e.id));$('review-batch-scope').textContent='已选择 '+chosen.length+' 处，涉及 '+new Set(chosen.map(e=>e.assetId+':'+e.start+':'+e.end)).size+' 段画面。重复使用的位置会一起跳过换脸，可一次撤销。';$('auto-review-batch-original').disabled=!chosen.length||this.pending;},
      drawBoxes(){
        let layer=$('review-preview-boxes');if(!layer)return;layer.replaceChildren();layer.hidden=!this.opened||!this.frameReady;if(layer.hidden)return;
        const canvas=w.Preview.canvasDetection,fit=canvas?._fit,img=canvas?._lastImg;if(!fit||!img)return;
        layer.style.transform=canvas.style.transform;layer.style.transformOrigin=canvas.style.transformOrigin;
        for(const box of this.frameFaces){const [l,t,r,b]=box.rect,button=document.createElement('button');button.type='button';button.className='review-preview-box';
          button.style.left=(canvas.offsetLeft+fit.x+fit.w*l/(img.naturalWidth||img.width))+'px';button.style.top=(canvas.offsetTop+fit.y+fit.h*t/(img.naturalHeight||img.height))+'px';button.style.width=(fit.w*(r-l)/(img.naturalWidth||img.width))+'px';button.style.height=(fit.h*(b-t)/(img.naturalHeight||img.height))+'px';
          button.setAttribute('aria-label','当前源帧 '+box.frame+'，选择人脸 '+(box.faceIdx+1));button.setAttribute('aria-pressed',String(this.selected.has(boxKey(box))));button.onpointerdown=e=>e.stopPropagation();button.onclick=()=>this.toggle(box);layer.append(button);}
      }
    };
    w.IdentityReview=review;
    document.addEventListener('DOMContentLoaded',()=>{
      const layer=document.createElement('div');layer.id='review-preview-boxes';layer.hidden=true;$('preview-detection').append(layer);
      const openBtn=$('identity-review-open');if(openBtn)openBtn.onclick=()=>{review.filter='';$('review-index').open=true;review.open(undefined,undefined,true);};$('review-close').onclick=()=>review.close();$('review-retry').onclick=()=>review.changed(true);
      for(const [id,delta] of [['auto-review-previous',-1],['auto-review-next',1]])$(id).onclick=()=>{const event=review.neighbour(delta);if(event)return review.selectEvent(event.id);};
      $('auto-review-confirm').onclick=()=>review.decide($('auto-review-person').value);
      const confirmRefBtn=$('auto-review-confirm-ref');if(confirmRefBtn)confirmRefBtn.onclick=()=>review.decide($('auto-review-person').value,{addReference:true});
      $('auto-review-ignore').onclick=()=>review.decide();$('auto-review-person').onchange=()=>review.renderActions();
      $('auto-review-original').onclick=()=>{const e=review.current();if(e)review.original([e]);};$('auto-review-batch-original').onclick=()=>review.original(review.events().filter(e=>review.batch.has(e.id)));
      $('review-filter').onchange=()=>{review.filter=$('review-filter').value;review.batch.clear();review.render();};$('review-show-resolved').onchange=()=>{review.batch.clear();review.render();};
      new ResizeObserver(()=>review.drawBoxes()).observe($('preview-detection'));
      document.addEventListener('keydown',e=>{if(e.key==='Escape'&&review.opened&&!document.querySelector('dialog[open],.sm__menu')){e.preventDefault();review.close();}});
      review.changed();
    });
  }
  return {mapEvent,locate,boxKey,install};
});
