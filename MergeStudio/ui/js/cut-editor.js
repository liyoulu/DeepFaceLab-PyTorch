/* Current workspace backed by the shared sequence kernel. */
(function(){
  'use strict';
  let model=null,key='',dragging=false,enabled=false,scan=null,pending=null,cancelDrag=null,editSerial=0;
  const scanQueue = new Map();
  const scanErrors = new Map();
  const scanSkipped = new Set();
  const completedScans = new Set();
  let scanNotice = null, scanNoticeTimer;
  let backgroundAnalysis, backgroundTimer, backgroundEpoch=0;
  const returnAnimations=new WeakMap();
  const $=id=>document.getElementById(id);
  /* 问题块只分两种语义：需要你决定（caution）/ 系统做不到（error）。 */
  const REVIEW_HARD=new Set(['alignment_failed','not_detected','processing_failed']);
  function stamp(frame){const ms=Math.round(frame/Math.max(1,App.state.fps||30)*1000);return [Math.floor(ms/3600000),Math.floor(ms/60000)%60,Math.floor(ms/1000)%60].map(n=>String(n).padStart(2,'0')).join(':')+'.'+String(ms%1000).padStart(3,'0');}
  function notice(text){App.setStatus(text,'error');}
  function sync(){
    window.MergeIdentity?.useDocument?.(model.doc,model.fromSaved);
    window.AutoIdentity?.changed();
    App.state.sourceTotalFrames=model.sourceTotal;App.state.totalFrames=model.total;
    App.state.currentFrame=Math.max(0,Math.min(Math.max(0,model.total-1),App.state.currentFrame||0));
    App.state.cutSegments=model.total?model.exportRanges():[];
    $('frame-total').textContent=model.total;$('frame-input').value=App.state.currentFrame;App.updateTimecode(App.state.currentFrame);
  }
  function save(){sync();window.CandidateModels?.refresh();if(key)try{localStorage.setItem(key,model.snapshot());window.WorkspaceProject?.changed();}catch(e){notice('剪辑仅保留在当前窗口，保存失败：'+e.message);}}
  function run(fn,background=false,previewOptions){
    if(!model)return false;
    try{
      if(!background)cancelDrag?.();
      const wasOriginal=model.isOriginal(App.state.currentFrame);
      if(!background){App.stopPlayback();App._frameGen=(App._frameGen||0)+1;}
      const before=model.snapshot();fn();if(before!==model.snapshot())editSerial++;model.selectValid();save();render();Timeline.updateZoom(App.state.zoom,model.total,App.state.currentFrame);window.MergeIdentity?.sync();window.IdentityReview?.changed();window.CutEditor.reviewPage?.changed();App.renderFaceSection?.();
      Timeline.renderFaceDensityLine?.(App.state.faceDensityData);
      if(model.total&&(!background||wasOriginal!==model.isOriginal(App.state.currentFrame)&&!App._playInterval&&!window.Heat?.playing))App.loadFrame(App.state.currentFrame,previewOptions);
      if(!model.total){Preview.clearAll();Timeline.updatePlayhead(0,0);}return true;
    }catch(e){notice(e.message);return false;}
  }
  let cart=false;   // 拖拽按下时置位，拦住同一手势里的 click
  let trimHint = '', trimMarker = null;
  function paintTrimHint(frame = App.state.currentFrame) {
    trimMarker?.remove();
    trimMarker = null;
    if (!trimHint || dragging || App._playInterval || window.Heat?.playing || $('app').classList.contains('review-mode')) return;
    const row = model?.current(), point = row && model.at(frame);
    if (!point || point.clip.id !== row.id) return;
    const isIn = trimHint === 'in';
    const sourceIn = isIn ? point.sourceFrame : row.sourceIn;
    const sourceOut = isIn ? row.sourceOut : point.sourceFrame + 1;
    if (sourceIn === row.sourceIn && sourceOut === row.sourceOut) return;
    const duration = SequenceModel.duration(point.asset, sourceIn, sourceOut, model.doc.settings, isIn ? '0' : row.sourcePhase);
    const removed = row.durationFrames - duration;
    if (removed <= 0) return;
    const node = Array.from($('cut-overlay').querySelectorAll('.cut-segment')).find(el => el.dataset.cutId === row.id);
    if (!node) return;
    trimMarker = document.createElement('span');
    trimMarker.className = 'trim-hint trim-hint--' + trimHint;
    trimMarker.style.width = (removed / row.durationFrames * 100) + '%';
    trimMarker.setAttribute('aria-hidden', 'true');
    node.append(trimMarker);
  }
  function select(id){model.selected=id;Timeline._selectedAngleIdx=null;paintSelection();paintTrimHint();}
  function action(name){if(name==='add'&&(!model.sourceTotal||model.total&&!model.selected))return;run(()=>{const frame=App.state.currentFrame;
    if(name==='in'||name==='out')model.boundary(name==='in'?'start':'end',frame);
    else if(name==='split')model.split(frame);else if(name==='delete')model.remove();
    else if(name==='earlier'||name==='later')model.moveBy(name==='earlier'?-1:1);else model[name]();
  });}
  function scanKey(asset){return JSON.stringify([asset.id,asset.path,asset.fingerprint]);}
  function liveAsset(key){return model?.doc.assets.find(asset=>scanKey(asset)===key);}
  function cancelScan(user=false){
    if(user){
      for(const key of scanQueue.keys())scanSkipped.add(key);
      if(scan)scanSkipped.add(scan.key);
    }else{
      scanSkipped.clear();scanErrors.clear();
      ++backgroundEpoch;clearTimeout(backgroundTimer);backgroundAnalysis=null;
    }
    scanQueue.clear();scanNotice=null;clearTimeout(scanNoticeTimer);
    if(scan){
      scan.cancelled=true;
      if(scan.jobId)API.noFaceScan('',scan.jobId,true).catch(()=>{});
    }
    paintScan();
  }
  function paintScan(){
    const bar=$('no-face-scan-bar'), status=$('no-face-scan-status'), action=$('no-face-scan-action');
    if(!bar||!status||!action)return;
    const active=scan&&!scan.cancelled;
    const localAnalysis=!!window.AutoIdentity?.busy;
    const analyzing=localAnalysis||!!backgroundAnalysis?.analysis;
    const failed=[...scanErrors].find(([key])=>liveAsset(key));
    const skipped=[...scanSkipped].some(key=>liveAsset(key));
    const paused=active&&window.ExportFlow?._progressMode==='running';
    const message=active?(paused?'导出中 · 逐帧检查已暂停':scan.waiting?'分析排队中':'分析中 · 逐帧检查'):
      failed?'分析待继续':skipped?'分析已暂停':scanNotice||'';
    bar.hidden=!message||analyzing&&!active&&!!failed;
    // 进度用转圈表达，不报百分比：细粒度百分比只会让人盯着数字等。
    const ring=$('no-face-scan-ring');
    if(ring)ring.hidden=!active||paused||!!scan.waiting;
    if(status.textContent!==message)status.textContent=message;
    bar.title=active?'':failed?.[1]||'';
    action.hidden=!(active||failed||skipped);
    action.textContent=active?'取消':'继续分析';
    action.classList.toggle('is-cancel',!!active);
    action.setAttribute('aria-label',active?'取消逐帧检查':'继续分析');
    action.onclick=active?()=>cancelScan(true):()=>{
      const keys=new Set([...scanErrors.keys(),...scanSkipped]);
      scanErrors.clear();scanSkipped.clear();
      void queueScans([...keys].map(liveAsset),true);
    };
    const slot=$('timeline-task-status'), other=$('timeline-background-analysis');
    if(other){
      const progress=backgroundAnalysis?.analysis;
      other.hidden=localAnalysis||!progress;
      if(!other.hidden){
        const percent=Number.isFinite(progress.progress)?progress.progress:
          progress.total?progress.done/progress.total*100:null;
        other.textContent=progress.label+(percent==null?'中':' '+Math.min(99,Math.round(percent))+'%')+
          (backgroundAnalysis.waitingForNoFace?' · 等待逐帧检查':'');
      }
    }
    if(slot)slot.hidden=bar.hidden&&(!other||other.hidden);
  }
  async function watchBackground(epoch){
    try{
      const state=await API.backgroundAnalysisProgress();
      if(epoch!==backgroundEpoch)return;
      backgroundAnalysis=state;
      paintScan();
      if(state?.analysis)backgroundTimer=setTimeout(()=>void watchBackground(epoch),1200);
    }catch(_){
      if(epoch===backgroundEpoch&&backgroundAnalysis?.analysis)backgroundTimer=setTimeout(()=>void watchBackground(epoch),2400);
    }
  }
  function queueScans(assets, retry=false){
    for(const asset of assets){
      if(!asset?.path||!asset.totalFrames||!retry&&asset.originalScanVersion)continue;
      const key=scanKey(asset);
      if((scan?.key===key&&!scan.cancelled)||(!retry&&(scanErrors.has(key)||scanSkipped.has(key))))continue;
      scanErrors.delete(key);scanSkipped.delete(key);
      scanQueue.set(key,asset);
    }
    return runNextScan();
  }
  async function runNextScan(){
    if(scan||!scanQueue.size)return;
    const [key,asset]=scanQueue.entries().next().value;
    scanQueue.delete(key);
    if(!liveAsset(key))return runNextScan();
    const current={key,percent:0,cancelled:false};
    completedScans.delete(key);
    scan=current;paintScan();
    try{
      let job, reconnects=0;
      while(!current.cancelled){
        try{
          job=await (current.jobId?API.noFaceScan('',current.jobId):API.noFaceScan(asset.path,null,false,asset.fingerprint));
        }catch(error){
          if(current.cancelled)return;
          if(!current.jobId&&error.status===409&&(error.retryAfter||error.message==='已有扫描正在运行，请先取消')){
            current.waiting=true;paintScan();
            window.AutoIdentity?.render?.();
            await new Promise(resolve=>setTimeout(resolve,(error.retryAfter||1)*1000));
            continue;
          }
          if((current.jobId&&error.status===404||error.status>=500||error instanceof TypeError)&&reconnects++<3){
            current.jobId=null;
            await new Promise(resolve=>setTimeout(resolve,750));
            continue;
          }
          throw error;
        }
        current.jobId=job.id;
        if(current.cancelled){
          if(job.status==='running')await API.noFaceScan('',job.id,true);
          return;
        }
        if(job.status!=='running')break;
        current.waiting=false;
        current.done=job.done;
        current.total=job.total;
        current.percent=job.total?Math.min(99,Math.floor(job.done/job.total*100)):0;
        paintScan();
        window.AutoIdentity?.render?.();
        const review=window.CutEditor.reviewPage;
        const now=Date.now();
        if(review?.mode==='review'&&now-(current.reviewRefreshed||0)>=1500){
          current.reviewRefreshed=now;
          void review.refresh(true);
        }
        await new Promise(resolve=>setTimeout(resolve,500));
      }
      if(current.cancelled||!liveAsset(key))return;
      if(job.status!=='complete')throw Error(job.error||'无脸扫描未完成');
      if(job.result.total!==liveAsset(key).totalFrames)throw Error('素材帧数已改变');
      // A late result must not invalidate the edit snapshot during export preparation.
      while(window.ExportFlow?._starting&&!current.cancelled)await new Promise(resolve=>setTimeout(resolve,250));
      if(!current.cancelled&&liveAsset(key)){
        completedScans.add(key);
        run(()=>model.clearReviewSuggestions(asset.id),true);
        scanErrors.delete(key);
        const count=(job.result.candidates||[]).length;
        scanNotice=count?'逐帧检查完成 · 在审阅页查看结果':'逐帧检查完成 · 未发现无脸画面';
        clearTimeout(scanNoticeTimer);
        scanNoticeTimer=setTimeout(()=>{scanNotice=null;paintScan();},5000);
        window.CutEditor.reviewPage?.changed(true);
      }
    }catch(error){
      if(!current.cancelled&&liveAsset(key))scanErrors.set(key,error.message);
    }finally{
      scan=null;paintScan();void runNextScan();
      window.AutoIdentity?.render?.();
      window.CutEditor.reviewPage?.changed(true);
    }
  }
  function paintSelection(){if(!model)return;document.querySelectorAll('.cut-segment').forEach(n=>{const on=n.dataset.cutId===model.selected;n.classList.toggle('is-selected',on);n.setAttribute('aria-pressed',String(on));});
    window.SelectMenu?.syncAll();}
  function sourceRange(row){return row?{start:row.sourceIn,end:row.sourceOut-1,mode:row.mode,person_mode:row.person_mode,assetId:row.assetId,clipId:row.id,sequenceStart:row.sequenceIn,sequenceEnd:row.end}:null;}
/* A stretch marked by hand: split the clip on the timeline, then mark it. It becomes a
   review item like any other and waits for completion. */
function manualMark(row){const a=model.assetFor(row);return (a.reviewDecisions||[]).find(d=>d.kind==='manual'&&d.start===row.sourceIn&&d.end===row.sourceOut-1&&d.decision==='complete');}
function markClip(){const row=model.current();if(!row)return false;return run(()=>model.decideReviewItem({kind:'manual',start:row.sourceIn,end:row.sourceOut-1,label:'flash'},'complete'));}
function unmark(row){const mark=manualMark(row);return mark?run(()=>model.removeReviewDecision(mark.id)):false;}
async function reviewAt(clipId){
  const page=window.CutEditor.reviewPage;if(!page)return;
  await page.open();await page.refresh();
  const item=page.items().find(item=>item.occurrences.some(place=>place.clipId===clipId));
  if(item)await page.select(item.id,clipId);else App.setStatus('这个片段里没有待审阅的事项','live');
}
  function menu(event,id){
    event.preventDefault();event.stopPropagation();select(id);const row=model.current(),range=sourceRange(row),index=model.rows.findIndex(r=>r.id===id);
    Timeline._showContextMenu(event.clientX,event.clientY,[
      ...(window.ProjectSidebar?[
        {label:'从此片段新建项目',action:()=>ProjectSidebar.newProjectFromClip()}
      ]:[]),
      {label:'修复此片段',action:()=>window.MergeAnalysis?.openRepair(range)},
      {label:'在审阅页查看此片段',action:()=>void reviewAt(row.id)},
      ...(range.mode!=='original'?[{label:'标记为闪脸（需要补全）',action:()=>markClip()}]:[]),
      ...(manualMark(row)?[{label:'取消闪脸标记',action:()=>unmark(row)}]:[]),
      ...(scan&&!scan.cancelled&&window.AutoIdentity?.busy?[{label:'取消无脸扫描',action:()=>cancelScan(true)}]:[]),
      {label:'重复片段',action:()=>action('add')},
      {label:'前移一段',disabled:index===0,action:()=>action('earlier')},
      {label:'后移一段',disabled:index===model.rows.length-1,action:()=>action('later')},
      {label:'继承项目设置',checked:row.mode==='inherit',action:()=>run(()=>model.setCombo('auto'))},
      {label:'忽略此段换脸',checked:row.mode==='original',action:()=>run(()=>model.setMode('original'))},
      {label:'明确合成（覆盖自动原画）',checked:row.mode==='swap',action:()=>run(()=>model.setMode('swap'))},
      {label:'反转保留范围',action:()=>action('invert')},
      {label:'删除片段',danger:true,action:()=>action('delete')}
    ]);
  }
  function render(){
    if(!model)return;
    for(const name of ['in','out','split','delete'])$('cut-'+name).disabled=!model.total;
    $('cut-add').hidden=!model.sourceTotal||!!model.total;$('cut-undo').disabled=!model.past.length;$('cut-redo').disabled=!model.future.length;
    paintSelection();renderTrack();paintScan();
  }
  /* 待处理标记贴在主轨上沿（不另开一条轨，也不改变剪辑高度）：
     黄 = 待处理的闪脸/身份问题，灰 = 疑似无脸，红 = 无法判定。
     悬停只说"成片时间 · 类型"，不请求合成；点一下 = 选中那段剪辑 + 跳到问题帧 + 定位预览。
     已处理的事项不再出现在编辑模式的标记里（它们的去处是审阅页的「已处理」）。 */
  function renderIssueLane(){
    const host=$('issue-ticks'),row=$('track-issues-row'),page=window.CutEditor.reviewPage;
    if(!host)return;
    if(row)row.hidden=true;
    /* 编辑模式不画标记：待审数量只在顶部「审阅」入口上，标记是审阅模式的导航。 */
    const items=page&&page.mode==='review'&&page.items?page.items():[];
    const ppf=Timeline._pxPerFrame||1,active=page?.activeId;
    host.replaceChildren();
    for(const item of items){
      if(item.state==='applied')continue;   // 结论已生效：标记撤掉，交给片段底色（绿=原画/蓝=会换）
      const kind=item.kind==='unknown'||item.kind==='identity'&&REVIEW_HARD.has(item.reason)?'error':item.kind==='identity'||item.suggestion!=='original'?'check':'noface';
      for(const place of item.occurrences||[]){
        const tick=document.createElement('button');
        tick.type='button';tick.className='issue-tick';tick.dataset.kind=kind;tick.dataset.state=item.state;
        tick.style.left=place.start*ppf+'px';
        tick.style.width=Math.max(8,(place.end-place.start+1)*ppf)+'px';
        const text='成片 '+stamp(place.start)+' · '+(page.verdict?.(item)||'需要审阅');
        tick.title=text;tick.setAttribute('aria-label',text+'，点击定位并处理');
        if(item.id===active&&place.clipId===page.activeClipId)tick.setAttribute('aria-current','true');
        tick.onclick=()=>{void page.select(item.id,place.clipId);};
        host.append(tick);
      }
    }
    host.hidden=!host.children.length;
  }

  // Keep thumbnail requests bounded even when a whole clip is very wide.
  function paintStrip(node,row){
    const track=$('track-video');
    if(!track?.clientWidth)return;
    const asset=model.assetFor(row),ppf=Timeline._pxPerFrame||1;
    const start=row.start*ppf,width=Math.max(2,row.durationFrames*ppf-1);
    const samples=Math.max(1,Math.min(row.sourceOut-row.sourceIn,Math.round(width/27)));
    const cell=width/samples,tileSize=8;
    const left=track.scrollLeft-start,right=left+track.clientWidth;
    if(left>=width||right<=0){
      if(node.dataset.strip){node.style.setProperty('--clip-strip','none');delete node.dataset.strip;}
      return;
    }
    const tileWidth=cell*tileSize;
    const first=Math.floor(Math.max(0,left)/tileWidth)*tileSize;
    const last=Math.min(samples,Math.ceil(right/tileWidth)*tileSize);
    const images=[],positions=[],sizes=[];
    const url='/api/sequence/strip?video='+encodeURIComponent(asset.path)+'&start='+row.sourceIn+
      '&end='+row.sourceOut+'&samples='+samples+'&height=54&cell_width='+Math.min(54,Math.max(24,Math.round(cell)))+
      '&fingerprint='+encodeURIComponent(asset.fingerprint||'');
    for(let offset=first;offset<last;offset+=tileSize){
      const count=Math.min(tileSize,samples-offset);
      images.push('url("'+url+'&offset='+offset+'&cells='+count+'")');
      positions.push(offset*cell+'px center');
      sizes.push(count*cell+'px 100%');
    }
    const key=images.join(',');
    if(node.dataset.strip===key&&node.dataset.stripWidth===String(width))return;
    node.dataset.strip=key;node.dataset.stripWidth=String(width);
    node.style.setProperty('--clip-strip',key||'none');
    node.style.setProperty('--clip-strip-position',positions.join(','));
    node.style.setProperty('--clip-strip-size',sizes.join(','));
  }
  function refreshStrips(){
    if(!model||dragging)return;
    const rows=new Map(model.rows.map(row=>[row.id,row]));
    document.querySelectorAll('.cut-segment').forEach(node=>{
      const row=rows.get(node.dataset.cutId);
      if(row)paintStrip(node,row);
    });
  }
  let highlightedPerson = '';
  function highlightPerson(id = '') {
    if (highlightedPerson === id) return;
    highlightedPerson = id;
    for (const mark of $('track-faces')?.querySelectorAll('.person-lane-mark') || []) {
      mark.classList.toggle('is-highlighted', mark.dataset.person === id);
    }
  }
  async function jumpToPerson(personId, frame) {
    const document = model.doc;
    await App.seekFrame(frame);
    const app = $('app');
    if (model.doc.id !== document.id || App.state.currentFrame !== frame || app.classList.contains('review-mode')) return;
    App.showInspector?.('insp-face');
    if (matchMedia('(max-width: 700px)').matches) {
      app.classList.add('inspector-open');
      $('inspector-toggle')?.setAttribute('aria-expanded', 'true');
    }
    const card = Array.from($('insp-face')?.querySelectorAll('.person-card') || []).find(node => node.dataset.person === personId);
    card?.scrollIntoView?.({ block: 'nearest' });
  }
  function renderPeopleLane(ppf){
    const track=$('track-faces'), inner=track?.querySelector('.track-inner');
    if(!inner)return;
    const lane=track.parentElement;
    lane.hidden=model.doc.people.filter(person=>person.model).length<2;
    track.scrollLeft=$('track-scrollbar')?.scrollLeft||0;
    inner.replaceChildren();
    if(lane.hidden)return;
    const spans=new Map();
    for(const asset of model.doc.assets){
      const ranges=new Map(Object.entries(asset.identityPersonRanges||{}));
      if(!asset.identityPersonRanges)for(const tracked of asset.analysis?.tracks||[]){
        const id=asset.assignments?.[tracked.id];
        if(!id)continue;
        if(!ranges.has(id))ranges.set(id,[]);
        const list=ranges.get(id);
        for(const {frame} of tracked.observations||[])list.push({start:frame,end:frame});
      }
      for(const [id,source] of ranges){
        if(!spans.has(id))spans.set(id,[]);
        spans.get(id).push(...model.projectRanges(source,asset.id));
      }
    }
    let row=0;
    (model.doc.people||[]).forEach((person,index)=>{
      const ranges=(spans.get(person.id)||[]).sort((a,b)=>a.start-b.start);
      if(!ranges.length)return;
      const merged=[];
      for(const {start,end} of ranges){
        const last=merged.at(-1);
        if(last&&start<=last.end+1)last.end=Math.max(last.end,end);
        else merged.push({start,end});
      }
      for(const {start,end} of merged){
        const mark=document.createElement('button');
        mark.type='button';
        mark.className='person-lane-mark'+(highlightedPerson===person.id?' is-highlighted':'');
        mark.dataset.person=person.id;
        mark.title=person.name||person.label||'人物 '+(index+1);
        mark.setAttribute('aria-label',mark.title+' · 定位到 '+stamp(start));
        mark.onclick=()=>jumpToPerson(person.id,start);
        mark.style.left=start*ppf+'px';
        mark.style.width=Math.max(1,(end-start+1)*ppf)+'px';
        mark.style.setProperty('--person-lane',String(row));
        mark.style.setProperty('--person-hue',String(window.PreviewPeople?.enabled ? window.PreviewPeople.colour(person.id) : (250+index*137.5)%360));
        inner.append(mark);
      }
      row++;
    });
    lane.style.setProperty('--person-lanes',String(Math.max(1,row)));
    track.scrollLeft=$('track-scrollbar')?.scrollLeft||0;
  }
  function renderTrack(){
    const host=$('cut-overlay');if(!host||!model||dragging)return;host.replaceChildren();const ppf=Timeline._pxPerFrame||1;
    const originals=model.doc.assets.flatMap(a=>model.projectRanges([...(a.originalRanges||[]),...(a.identityOriginalRanges||[])],a.id));
    for(const [index,row] of model.rows.entries()){
      const node=document.createElement('div');node.className='cut-segment'+(row.id===model.selected?' is-selected':'');node.dataset.cutId=row.id;node.dataset.mode=row.mode==='original'?'original':'swap';node.style.left=row.start*ppf+'px';node.style.width=Math.max(2,row.durationFrames*ppf-1)+'px';node.tabIndex=0;node.setAttribute('role','button');node.setAttribute('aria-pressed',String(row.id===model.selected));
      node.setAttribute('aria-label','片段 '+(index+1)+'，成片 '+stamp(row.start)+' 至 '+stamp(row.end+1));node.title=node.getAttribute('aria-label')+' · 素材帧 '+row.sourceIn+'–'+(row.sourceOut-1)+' · 涟漪修剪';
      /* 时间轴本身只画"要处理的地方"：正常段由片段底色表达（会换上=accent-soft、
         保留原画=segment-original-soft），检测覆盖细线不再叠在主轨上。 */
      for(const r of originals.filter(r=>r.clipId===row.id&&row.mode!=='original')){const marker=document.createElement('span');marker.className='clip-original-range';marker.style.left=(r.start-row.start)*ppf+'px';marker.style.width=(r.end-r.start+1)*ppf+'px';marker.title='自动忽略此段换脸';node.append(marker);}
      paintStrip(node,row);
      node.onfocus=()=>select(row.id);node.oncontextmenu=e=>menu(e,row.id);node.onpointerdown=e=>startDrag(e,row,node,'move');node.addEventListener('click',()=>{if(!cart)select(row.id);});
      for(const side of ['start','end']){
        const handle=document.createElement('span');handle.className='cut-handle'+(side==='end'?' cut-handle--right':'');handle.dataset.cutId=row.id;handle.dataset.edge=side;handle.tabIndex=0;handle.setAttribute('role','slider');handle.setAttribute('aria-label',side==='start'?'涟漪修剪入点':'涟漪修剪出点');handle.setAttribute('aria-valuemin','0');handle.setAttribute('aria-valuemax',String(model.sourceTotal));handle.setAttribute('aria-valuenow',String(side==='start'?row.sourceIn:row.sourceOut));handle.onpointerdown=e=>startDrag(e,row,node,side);handle.onfocus=()=>select(row.id);
        handle.onkeydown=e=>{if(!['ArrowLeft','ArrowRight'].includes(e.key))return;e.preventDefault();e.stopPropagation();select(row.id);const delta=(e.key==='ArrowLeft'?-1:1)*(e.shiftKey?10:1);run(()=>model.trim(row.id,side,(side==='start'?row.sourceIn:row.sourceOut)+delta));host.querySelector('[data-cut-id="'+row.id+'"][data-edge="'+side+'"]')?.focus();};node.append(handle);
      }
      host.append(node);
    }
    renderIssueLane();
    renderPeopleLane(ppf);
    paintTrimHint();
  }
  function interruptReturn(node){
    const animation=returnAnimations.get(node);if(!animation)return 0;
    const transform=window.getComputedStyle?.(node).transform;
    const offset=transform&&transform!=='none'&&window.DOMMatrixReadOnly?new DOMMatrixReadOnly(transform).m41:0;
    animation.cancel();returnAnimations.delete(node);return offset;
  }
  function returnToSlot(node,offset){
    node.style.transform='';node.classList.remove('is-dragging');
    if(!offset||!node.animate||window.matchMedia?.('(prefers-reduced-motion: reduce)').matches)return;
    // Critically damped spring: a short, monotonic return without crossing the slot.
    const decay=t=>(1+9*t)*Math.exp(-9*t),end=decay(1);
    const frames=Array.from({length:19},(_,i)=>({transform:'translateX('+(offset*(decay(i/18)-end)/(1-end))+'px)'}));
    const animation=node.animate(frames,{duration:220,easing:'linear'});returnAnimations.set(node,animation);
    const clear=()=>{if(returnAnimations.get(node)===animation)returnAnimations.delete(node);};
    animation.finished.then(clear,clear);
  }
  function startDrag(event,row,node,side){
    if(event.button!==0||dragging)return;event.preventDefault();event.stopPropagation();App.stopPlayback();cart=true;
    const target=event.currentTarget,originX=event.clientX,ppf=Timeline._pxPerFrame||1,original=SequenceModel.clone(model.doc),scroll=$('track-video'),initialScroll=scroll.scrollLeft;
    const originNext=original.clips[original.clips.findIndex(c=>c.id===row.id)+1]?.id||null,returnOffset=interruptReturn(node);
    if(side==='move'&&returnOffset)node.style.transform='translateX('+returnOffset+'px)';
    let source=side==='start'?row.sourceIn:row.sourceOut,before=originNext,moved=false,lastX=originX,lastY=event.clientY,offset=returnOffset,raf=null;dragging=true;target.setPointerCapture(event.pointerId);if(side!=='move')target.dataset.trimming='true';
    function move(e){if(e)lastX=e.clientX;const delta=lastX-originX+scroll.scrollLeft-initialScroll;moved=moved||Math.abs(delta)>3;
      if(e&&Number.isFinite(e.clientY))lastY=e.clientY;
      if(side==='move'){offset=delta+returnOffset;const frame=row.start+offset/ppf+row.durationFrames/2;before=model.rows.filter(r=>r.id!==row.id).find(r=>frame<r.start+r.durationFrames/2)?.id||null;if(moved||returnOffset){node.style.transform='translateX('+offset+'px)';node.classList.add('is-dragging');}$('cut-overlay').querySelectorAll('.cut-segment').forEach(n=>n.classList.toggle('is-insertion',moved&&before!==originNext&&n.dataset.cutId===before));}
      else{const asset=model.assetFor(row),frames=Math.round(delta/ppf*SequenceModel.fps(asset.fps)/SequenceModel.fps(model.doc.settings.fps));source=side==='start'?Math.max(0,Math.min(row.sourceOut-1,row.sourceIn+frames)):Math.max(row.sourceIn+1,Math.min(asset.totalFrames,row.sourceOut+frames));const preview=new SequenceModel.Model(original);preview.trim(row.id,side==='start'?'in':'out',source);for(const item of SequenceModel.layout(preview.doc)){const n=$('cut-overlay').querySelector('.cut-segment[data-cut-id="'+item.id+'"]');if(n){n.style.left=item.sequenceIn*ppf+'px';n.style.width=Math.max(2,item.durationFrames*ppf-1)+'px';}}}
    }
    function edgeScroll(){if(!dragging)return;const rect=scroll.getBoundingClientRect(),amount=lastX<rect.left+28?-12:lastX>rect.right-28?12:0;if(amount){$('track-scrollbar').scrollLeft+=amount;move();}raf=requestAnimationFrame(edgeScroll);}
    function keydown(e){if(e.key==='Escape'){e.preventDefault();finish({type:'pointercancel'});}}
    function finish(e){if(!dragging)return;if(e.type==='pointerup'&&Number.isFinite(e.clientX))move(e);dragging=false;cancelDrag=null;cancelAnimationFrame(raf);delete target.dataset.trimming;target.removeEventListener('pointermove',move);for(const name of ['pointerup','pointercancel','lostpointercapture'])target.removeEventListener(name,finish);document.removeEventListener('keydown',keydown);if(target.hasPointerCapture(event.pointerId))target.releasePointerCapture(event.pointerId);
      $('cut-overlay').querySelectorAll('.cut-segment').forEach(n=>n.classList.remove('is-insertion'));
      const rect=scroll.getBoundingClientRect(),inside=!Number.isFinite(lastY)||!Number.isFinite(rect.top)||lastY>=rect.top&&lastY<=rect.bottom;
      if(side==='move'){
        if(e.type==='pointerup'&&moved&&inside&&before!==originNext){node.style.transform='';node.classList.remove('is-dragging');run(()=>model.move(row.id,before));}
        else{returnToSlot(node,offset);if(e.type==='pointerup'&&!moved){const x=event.clientX-rect.left+scroll.scrollLeft;App.seekFrame(Math.min(row.end,Math.max(row.start,Math.round(x/ppf))));}}
      }else if(e.type==='pointerup'&&moved)run(()=>model.trim(row.id,side,source));
      else renderTrack();
      cart=false;   // 紧随拖拽的 click 不能改选中：单击才算选中
    }
    cancelDrag=()=>finish({type:'pointercancel'});
    target.addEventListener('pointermove',move);for(const name of ['pointerup','pointercancel','lostpointercapture'])target.addEventListener(name,finish);document.addEventListener('keydown',keydown);raf=requestAnimationFrame(edgeScroll);
  }
  window.CutEditor={
    highlightPerson, paintTrimHint,
    clearSelection(){if(!model||!model.selected)return;model.selected=null;paintSelection();paintTrimHint();},
    setEnabled(value,opts){enabled=!!value;$('app').classList.toggle('cut-mode',enabled);$('cut-toolbar').hidden=!enabled;$('cut-overlay').hidden=!enabled;
      if(!opts?.keepPane)window.IdentityReview?.leave();
      window.Heat?._render();
    },
    init(){
      document.querySelectorAll('[data-cut-action]').forEach(b=>b.onclick=()=>action(b.dataset.cutAction));
      for (const edge of ['in','out']) {
        const button=$('cut-'+edge);
        const show=()=>{trimHint=edge;paintTrimHint();};
        const hide=()=>{if(trimHint===edge){trimHint='';paintTrimHint();}};
        button.onpointerenter=button.onfocus=show;
        button.onpointerleave=button.onblur=hide;
      }
      document.addEventListener('keydown',e=>{if(e.defaultPrevented||e.isComposing||e.altKey||document.querySelector('dialog[open],.sm__menu,.timeline-ctx-menu')||window.ExportFlow?.state.currentStep>0||e.target.closest('input:not(#frame-input),textarea,select,[contenteditable=true],[role=slider],#track-scrollbar'))return;
        const k=e.key.toLowerCase();
        if(model?.total&&!e.ctrlKey&&!e.metaKey&&['arrowleft','arrowright'].includes(k)){e.preventDefault();App.seekFrame(App.state.currentFrame+(k==='arrowleft'?-1:1)*(e.shiftKey?10:1));return;}if(model?.total&&k===' '&&e.target.tagName!=='BUTTON'){e.preventDefault();App.togglePlay();return;}if(!enabled)return;
        const name=(e.ctrlKey||e.metaKey)?k==='z'?(e.shiftKey?'redo':'undo'):k==='y'?'redo':null:({i:'in',o:'out',b:'split',delete:'delete',backspace:'delete'})[k];if(name&&model&&(name!=='delete'||Timeline._selectedAngleIdx==null)){e.preventDefault();action(name);}
      });
      model=new CutSequence.Model('',0,30);render();this.setEnabled(true,{keepPane:true});App.refreshEmptyChrome?.();if(pending)this.loadVideo(...pending);
    },
    loadVideo(path,total){
      if(window.WorkspaceProject?.active()&&!window.WorkspaceProject?.replacing)throw Error('项目主线已打开，请使用追加素材或新建项目');
      if(!model){pending=[path,total];return;}if(key==='ms-sequence-v3:'+path&&model.sourceTotal===total){sync();return;}
      cancelDrag?.();
      cancelScan();key=path?'ms-sequence-v3:'+path:'';let saved=null,old=null;
        try{if(key)saved=JSON.parse(localStorage.getItem(key)||'null');if(saved?.document&&!saved.document.peoplePolicyVersion){const backup='ms-sequence-stage1-backup:'+path;if(!localStorage.getItem(backup))localStorage.setItem(backup,JSON.stringify(saved));}if(path&&!saved)old=JSON.parse(localStorage.getItem('ms-cuts-v1:'+path)||'null');model=new CutSequence.Model(path,total,App.state.fps,saved,old);}
      catch(e){key='';model=new CutSequence.Model(path,total,App.state.fps);notice(e.message+'；当前为未保存的新剪辑，旧记录未覆盖');}
      editSerial++;save();render();this.setEnabled(true,{keepPane:true});Timeline.updateZoom(App.state.zoom,model.total,App.state.currentFrame);window.MergeIdentity?.sync();App.renderFaceSection?.();App.refreshEmptyChrome?.();App.showInspector?.();
    },
    reconcileTotal(total){model.reconcileTotal(total);save();render();},
    selectedRange(){return sourceRange(model?.current());},sourceFrame(frame){return model?.sourceFrame(frame)??frame;},sequenceFrame(source,preferred){return model?.sequenceFrame(source,preferred);},sourceTotal(){return model?.sourceTotal||App.state.totalFrames;},
    sequenceFrameInClip(source,clipId){return model?.sequenceFrameInClip(source,clipId)??null;},
    identityDocument(){return model?.doc.assets.some(a=>a.path===App.state.videoPath)?model.doc:null;},
    document(){return model?.doc;},selectedId(){return model?.selected;},
    selectReviewClip(id){if(model?.doc.clips.some(c=>c.id===id))select(id);},
    /* 按位置选中一段（0 起）：给"点时间轴"之外的程序入口用（如初始定位、测试）。 */
    selectClip(index){const row=model?.rows[index];if(row)select(row.id);return !!row;},
    currentAsset(){return model?.asset;},
    loadDocument(document,selected){cancelDrag?.();cancelScan();window.AutoIdentity?.cancel(true);model=CutSequence.Model.fromDocument(document,selected);key='ms-project-draft:'+model.doc.id;editSerial++;const point=model.at(0);if(point){model.activeAssetId=point.asset.id;App.state.videoPath=point.asset.path;App.state.sourceFps=SequenceModel.fps(point.asset.fps);}else App.state.videoPath=null;App.state.currentFrame=0;App.state.fps=SequenceModel.fps(model.doc.settings.fps);save();render();this.setEnabled(true,{keepPane:true});App.refreshEmptyChrome?.();Timeline.updateZoom(App.state.zoom,model.total,0);},
    appendAsset(asset,range){let row;const ok=run(()=>{row=model.append(asset,range);});if(ok&&row)App.seekFrame(row.start);return ok;},
    activateFrame(frame){const p=model?.at(frame);if(!p)return null;model.activeAssetId=p.asset.id;App.state.videoPath=p.asset.path;App.state.sourceFps=SequenceModel.fps(p.asset.fps);App.state.fps=SequenceModel.fps(model.doc.settings.fps);App.state.sourceTotalFrames=p.asset.totalFrames;window.MergeIdentity?.useDocument(model.doc,true);return p;},
    updateDocument(label,fn,previewOptions){return run(()=>model.engine.command(label,fn),false,previewOptions);},
    removeCandidateModels(ids){
      const drop=new Set(ids);
      if(!model||!(model.doc.candidateModelIds||[]).some(id=>drop.has(id)))return false;
      return run(()=>model.engine.command('移除备选模型', d=>{
        d.candidateModelIds=(d.candidateModelIds||[]).filter(id=>!drop.has(id));
      }),true);
    },
    addCandidateModels(ids){
      const added=ids.filter(id=>typeof id==='string'&&id.trim());
      if(!model||!added.some(id=>!(model.doc.candidateModelIds||[]).includes(id)))return false;
      return run(()=>model.engine.command('添加备选模型', d=>{
        d.candidateModelIds=[...new Set([...(d.candidateModelIds||[]),...added])];
      }),true);
    },
    persistIdentity(){save();},
    attachIdentityPlan(token,state,asset,settings){return run(()=>model.engine.command('应用自动身份处理',d=>{const a=d.assets.find(a=>a.id===asset.id)||d.assets.find(a=>a.path===asset.path);if(!a)throw Error('素材已改变');for(const k of ['fingerprint','width','height','fps','totalFrames'])a[k]=asset[k];if(d.assets.length===1)d.settings={...settings};a.identityPlan=token;a.identityEvents=state.events||[];a.identityPersonRanges=state.personRanges;a.identitySummary={recoveredEvents:state.recoveredEvents,recoveredFaces:state.recoveredFaces,autoReferences:state.autoReferences,referenceHints:state.referenceHints||[]};d.automaticIdentity=true;}));},
    setAutomaticIdentity(value){return run(()=>model.engine.command(value?'启用自动身份处理':'停用自动身份恢复',d=>{d.automaticIdentity=!!value;}));},
    keepIdentityEventOriginal(event){return this.keepIdentityEventsOriginal([event]);},
    keepIdentityEventsOriginal(events){return run(()=>model.keepReviewOriginal(events));},
    ignoreIdentityBoxes(boxes){return run(()=>model.decideReviewBoxes(boxes));},
    confirmIdentityBoxes(boxes,personId,options){return run(()=>model.decideReviewBoxes(boxes,personId,options));},
    setIdentityThreshold(value){return run(()=>model.engine.command('调整人物匹配阈值',d=>{d.identityThreshold=value;}));},
    candidates(){return model?.asset?.identityCandidates||[];},
    mergePersonCandidate(assetId, source, target, targetFace){
      return this.updateDocument('合并人物', doc=>{
        const asset=doc.assets.find(row=>row.id===assetId);
        if(!asset)throw Error('素材已改变，请重新选择人物');
        const reference=face=>({
          key:face.key, assetId, frame:face.frameIdx, face:face.faceIdx,
          rect:face.rect, landmarks:face.landmarks, embedding:face.embedding, thumb_url:face.thumb_url
        });
        let person=doc.people.find(row=>row.id===target.id);
        if(targetFace){
          if(person)throw Error('候选人物已改变，请重新选择');
          person={id:target.id,name:target.label,model:'',references:[reference(targetFace)]};
          doc.people.push(person);
        }
        if(!person)throw Error('目标人物已改变，请重新选择');
        if(doc.people.some(row=>row.references.some(ref=>ref.key===source.key)))
          throw Error('这张参考脸已分配，请重新选择');
        if(person.references.some(ref=>ref.assetId===assetId&&ref.frame===source.frameIdx))
          throw Error('两个人物在同一帧出现，请检查参考脸归属');
        person.references.push(reference(source));
        // Keep the project's current processing policy when combining references.
      });
    },
    removePersonCandidate(assetId, index){
      return this.updateDocument('删除候选人物', doc=>{
        const candidates=doc.assets.find(asset=>asset.id===assetId)?.identityCandidates;
        if(!candidates?.[index])throw Error('候选人物已改变，请重新选择');
        candidates.splice(index,1);
      });
    },
    bindPreviewFace(location,row,targetId,modelId,recognizedId){
      const point=this.frameLocation(App.state.currentFrame);
      if(!point||point.clipId!==location.clipId||point.assetId!==location.assetId||point.frame!==location.frame||point.path!==location.path||row.frameIdx!==point.frame)return false;
      const face=row.face, faceIndex=row.faceIdx;
      if(face.alignment_quality?.ok===false||face.identity?.status==='manual_ignored')return false;
      const label=modelId?'分配人物模型':'忽略此人物';
      return this.updateDocument(label,doc=>{
        const existing=doc.people.find(p=>p.references.some(ref=>ref.key===row.key||
          ref.assetId===point.assetId&&ref.frame===point.frame&&ref.face===faceIndex));
        const personId=existing?.id||recognizedId||targetId;
        let person=doc.people.find(p=>p.id===personId);
        if(personId&&!person)throw Error('人物已改变，请重新选择');
        if(!existing&&!recognizedId){
          if(!Array.isArray(face.embedding)||!face.embedding.length||!face.embedding.every(Number.isFinite))throw Error('此人脸缺少有效参考，请选择更清楚的画面');
          if(!person){person={id:SequenceModel.id(),name:'人物 '+(doc.people.length+1),model:'',references:[]};doc.people.push(person);}
          person.references.push({key:row.key,assetId:point.assetId,frame:point.frame,face:faceIndex,
            rect:face.rect,landmarks:face.landmarks,embedding:face.embedding,thumb_url:face.thumb_url});
        }
        person.model=modelId;
        delete person.bindingUnresolved;
        doc.identityScope='selected';doc.peoplePolicyVersion=1;
      },{showMergeLoadingImmediately:true});
    },
    bindCandidate(candidate,modelName){
      /* 将用户选中的候选人物与模型绑定，可撤销。
         参考 embedding 直接来自已保存的人脸特征，不需要再解码视频。 */
      if(!modelName)throw Error('请先选择模型');
      const ok=run(()=>model.engine.command('绑定主要人物与模型',d=>{
        const a=d.assets.find(x=>x.id===model.asset.id);
        if(!a)throw Error('素材已改变，请重新运行「换脸目标匹配」');
        if(d.people.some(p=>p.model))throw Error('已有绑定模型的人物，请在人物卡上调整');
        const face=(candidate&&candidate.faces||[]).find(f=>f&&f.embedding)||null;
        if(!face||!Number.isInteger(face.frame)||!Array.isArray(face.rect))throw Error('候选人物数据无效，请重新运行「换脸目标匹配」');
        const rect=face.rect.map(v=>Math.round(v));
        d.people=[{id:SequenceModel.id(),name:'人物 1',model:modelName,references:[{
          key:a.id+':cand:'+SequenceModel.id(),embedding:face.embedding,frame:face.frame,rect,assetId:a.id,
          thumb_url:'/api/sequence/face?path='+encodeURIComponent(a.path)+'&frame='+face.frame+'&rect='+rect.join(',')}]}];
        d.identityScope='selected';d.peoplePolicyVersion=1;
      }));
      return ok;
    },
    mergePeople(from,to){return run(()=>{const a=model.doc.people.find(p=>p.id===from),b=model.doc.people.find(p=>p.id===to);if(!a||!b)throw Error('人物已改变，请重新选择');if(a.model!==b.model)throw Error('两个人物的处理方式不同，请先统一模型或原画设置');
      if(a.references.some(r=>b.references.some(other=>r.key&&other.key&&r.key!==other.key&&r.key.split('_')[0]===other.key.split('_')[0])))throw Error('两个人物的参考出现在同一画面，请先检查归属');model.engine.mergePeople(from,to);});},
    editIdentity(label,people,activatePolicy=false){return run(()=>model.engine.command(label,d=>{d.people=people;if(activatePolicy)d.identityScope='selected';d.peoplePolicyVersion=1;
      const ids=new Set(people.map(p=>p.id));for(const c of d.clips)if((c.targetPersonIds||[]).some(id=>!ids.has(id)))throw Error('此人物仍用于片段局部设置，请先恢复该片段的项目设置');
      for(const a of d.assets)if(a.singlePerson&&a.singlePersonId&&!ids.has(a.singlePersonId))throw Error('此人物仍用于素材声明，请先更改素材检查器');}));},
    selectTargets(ids){return run(()=>model.setTargets(ids));},
    setSinglePerson(id){return run(()=>model.engine.command('更改素材人物声明',d=>{if(id&&!d.people.some(p=>p.id===id))throw Error('请先确认素材人物');const a=d.assets.find(a=>a.id===model.asset.id);a.singlePerson=!!id;a.singlePersonId=id||null;}));},
    targetsAt(frame){return model?model.targets(model.at(frame)?.clip):[];},
    frameLocation(frame){const p=model?.at(frame);return p?{frame:p.sourceFrame,end:p.clip.sourceOut-1,clipId:p.clip.id,assetId:p.asset.id,path:p.asset.path,fps:SequenceModel.fps(p.asset.fps),sourcePhase:p.sourcePhase}:null;},
    playbackFrame(source,current){const p=model?.at(current);if(!p)return null;const c=p.clip;if(source>=c.sourceOut)return c.sequenceOut<model.total?{frame:c.sequenceOut,seek:true}:{frame:model.total-1,ended:true};return {frame:Math.max(c.sequenceIn,Math.min(c.sequenceOut-1,c.sequenceIn+Math.round((source-c.sourceIn)*SequenceModel.fps(model.doc.settings.fps)/SequenceModel.fps(p.asset.fps))))};},
    projectRanges(ranges){return model?.projectRanges(ranges)||ranges||[];},peopleAt(frame){return model?.peopleAt(frame);},scanOriginal(){return queueScans([model?.asset],true);},
    queueOriginalScans(excluded=new Set()){
      if(typeof window.API?.backgroundAnalysisProgress==='function'){
        clearTimeout(backgroundTimer);void watchBackground(++backgroundEpoch);
      }
      if(!excluded.has(model?.asset?.id))void window.AutoIdentity?.maybeBindPrimary?.();
      return queueScans(model?.doc.assets.filter(a=>!excluded.has(a.id)&&model.doc.clips.some(c=>c.assetId===a.id&&c.mode!=='original'))||[]);
    },
    async waitForOriginalScan(asset, isCurrent, retry=false){
      if(typeof window.API?.noFaceScan!=='function')return;
      const key=scanKey(asset);
      void queueScans([asset],retry);
      while(isCurrent()&&(scanQueue.has(key)||scan?.key===key&&!scan.cancelled)){
        await new Promise(resolve=>setTimeout(resolve,250));
      }
      if(isCurrent()&&retry&&!completedScans.has(key))throw Error(scanErrors.get(key)||'逐帧检查尚未完成');
    },
    decideReviewItem(item,decision){return run(()=>model.decideReviewItem(item,decision));},
    removeReviewDecision(id){return run(()=>model.removeReviewDecision(id));},
    reviewItemAt(frame){return window.CutEditor.reviewPage?.at(frame)||null;},
    retryScan(item){
      const asset=model.doc.assets.find(a=>a.id===item.assetId);if(!asset)return false;
      API.forgetScan(asset.path,asset.fingerprint).then(()=>{
        completedScans.delete(scanKey(asset));
        window.CutEditor.reviewPage?.changed(true);
        return queueScans([asset],true);
      }).catch(error=>notice(error.message));
      return true;
    },
    continueAnalysis(assetIds){
      return queueScans((model?.doc.assets||[]).filter(asset=>assetIds.includes(asset.id)),true);
    },
    analysisCheck(assetId){
      const asset=model?.doc.assets.find(a=>a.id===assetId);
      if(!asset)return null;
      const key=scanKey(asset);
      if(scan?.key===key&&!scan.cancelled)return {state:scan.waiting?'queued':'running',done:scan.done,total:scan.total};
      if(scanQueue.has(key))return {state:'queued'};
      if(scanErrors.has(key))return {state:'failed'};
      if(scanSkipped.has(key))return {state:'stopped'};
      return null;
    },
    cancelAnalysisChecks(){cancelScan(true);},
    originalScanIncomplete(cuts){
      return !!model&&cuts.some(c=>{
        const asset=c.assetId?model.doc.assets.find(a=>a.id===c.assetId):model.asset;
        return c.mode!=='original'&&(!asset||!completedScans.has(scanKey(asset)));
      });
    },
    scanning(){return !!scan&&!scan.cancelled;},
    refreshOriginalScanStatus: paintScan,
    revisionToken(){return editSerial;},
    sourceRanges(range){if(!model)return [range];return model.rows.filter(c=>c.start<=range.end&&c.end>=range.start).map(c=>({start:model.sourceFrame(Math.max(c.start,range.start)),end:model.sourceFrame(Math.min(c.end,range.end))}));},
    reportError:notice,renderTrack,renderIssueLane,refreshStrips,isOriginal(frame){return model?.isOriginal(frame)||false;},exportRanges(){if(!model)throw Error('请先载入视频');return model.exportRanges();},
    exportCounts(){let original=0;for(const r of model.exportRanges().filter(r=>r.mode==='original'))for(const p of model.projectRanges([r],r.assetId||model.asset.id))if(p.clipId===r.clipId)original+=p.end-p.start+1;return {frames:model.total,originals:original};},
    async exportDocument(identity){
      const current=model,snapshot=current.snapshot();
      const doc=await current.exportDocument(identity,async path=>{
        const asset=current.doc.assets.find(a=>a.path===path);
        const verify=!!asset?.fingerprint;
        const response=await fetch(verify?'/api/sequence/assets/verify':'/api/sequence/assets',{
          method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({path})
        });
        const data=await response.json();
        if(!response.ok)throw Error(data.detail||'素材核对失败');
        return verify?{...asset,fingerprint:data.fingerprint}:data.asset;
      });
      if(current!==model||snapshot!==current.snapshot())throw Error('剪辑在准备期间已改变，请重新开始导出');
      return doc;
    }
  };
})();
