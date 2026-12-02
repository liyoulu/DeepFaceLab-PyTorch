/* The existing workspace edits SequenceModel documents, never source-range unions. */
(function(root,factory){
  const api=factory(typeof module==='object'&&module.exports?require('./sequence-model.js'):root.SequenceModel,
    typeof module==='object'&&module.exports?require('./cut-segments.js'):root.CutSegments);
  if(typeof module==='object'&&module.exports)module.exports=api;else root.CutSequence=api;
})(typeof window==='object'?window:globalThis,function(S,legacy){
  'use strict';
  const clone=S.clone;
  function fresh(path,total,fps){
    const doc=S.empty();doc.schemaVersion=3;doc.name=(path||'未命名素材').split(/[\\/]/).pop();
    doc.settings.fps=String(fps||30);
    doc.assets=[{id:S.id(),path,name:doc.name,totalFrames:total,fps:doc.settings.fps,analysis:null,assignments:{},originalRanges:[]}];
    return doc;
  }
  class Model{
    constructor(path,total,fps,saved,old){
      this.fromSaved=!!saved||!!old;
      let doc=saved?.document?clone(saved.document):fresh(path,total,fps);
      if(saved?.document&&(![2,3].includes(doc.schemaVersion)||!saved.project&&(doc.assets.length!==1||doc.assets[0].path!==path||doc.assets[0].totalFrames!==total)))throw Error('已保存剪辑与素材不一致，原记录已保留');
      if(doc.schemaVersion===2){doc.migratedFrom={id:doc.id,schemaVersion:2};doc.id=S.id();doc.revision=0;doc.schemaVersion=3;}
    // 无脸区间由旧版自动扫描直接生效过的，改为待确认的建议：扫描只出候选，由人决定。
    for(const a of doc.assets||[])if(!a.reviewMigrated&&Number(a.originalScanVersion)<5&&(a.originalRanges||[]).length){a.reviewSuggestions=[...(a.reviewSuggestions||[]),...a.originalRanges.map(r=>({start:r.start,end:r.end,source:'legacy_scan'}))];a.originalRanges=[];a.reviewMigrated=true;}
      if(!saved?.document&&total){
        const rows=old?legacy.plan(old.rows,total):[{start:0,end:total-1}];
        if(old&&old.total!==total)throw Error('旧剪辑帧数与素材不一致，未自动迁移');
        doc.clips=rows.map((r,i)=>({id:S.id(),assetId:doc.assets[0].id,name:doc.name+' · '+(i+1),sourceIn:r.start,sourceOut:r.end+1,durationFrames:r.end-r.start+1,
          mode:r.mode==='original'?'original':'inherit',legacyPersonMode:r.person_mode,volume:1,muted:false,targetPersonIds:[],config:{}}));
        if(old)doc.migratedFrom={storage:'ms-cuts-v1:'+path,unfinishedMarkers:(old.rows||[]).filter(r=>r.end===null).length};
      }
      this.engine=new S.Model(doc);this.selected=doc.clips.some(clip=>clip.id===saved?.selected)?saved.selected:null;this.activeAssetId=saved?.activeAssetId||doc.assets[0]?.id;
    }
    static fromDocument(document,selected){return new Model('',0,30,{document,selected,project:true});}
    get doc(){return this.engine.doc;}
    get asset(){return this.doc.assets.find(a=>a.id===this.activeAssetId)||this.doc.assets[0];}
    assetFor(clip){return this.doc.assets.find(a=>a.id===clip?.assetId)||this.asset;}
    get sourceTotal(){return this.asset?.totalFrames||0;}
    get total(){return S.layout(this.doc).at(-1)?.sequenceOut||0;}
    get past(){return this.engine.undoStack;}
    get future(){return this.engine.redoStack;}
    get rows(){return S.layout(this.doc).map(c=>({...c,start:c.sequenceIn,end:c.sequenceOut-1,sourceStart:c.sourceIn,sourceEnd:c.sourceOut-1,person_mode:c.legacyPersonMode}));}
    current(){return this.rows.find(r=>r.id===this.selected);}
    requireClip(){
      const clip=this.doc.clips.find(clip=>clip.id===this.selected);
      if(!clip)throw Error('请先在时间轴上点选一个片段');
      return clip;
    }
    at(frame){return S.at(this.doc,Math.round(frame));}
    sourceFrame(frame){return this.at(frame)?.sourceFrame??null;}
    sequenceFrame(source,preferred=this.selected,assetId=this.asset?.id){const rows=this.rows.filter(r=>r.assetId===assetId),owner=rows.find(r=>r.id===preferred&&source>=r.sourceIn&&source<r.sourceOut)||rows.find(r=>source>=r.sourceIn&&source<r.sourceOut);return owner?owner.start+Math.floor((source-owner.sourceIn-S.fps(owner.sourcePhase||0))*S.fps(this.doc.settings.fps)/S.fps(this.assetFor(owner).fps)):null;}
    sequenceFrameInClip(source,clipId){
      const row=this.rows.find(clip=>clip.id===clipId);
      if(!row||!Number.isInteger(source)||source<row.sourceIn||source>=row.sourceOut)return null;
      let low=row.sequenceIn,high=row.sequenceOut;
      while(low<high){
        const middle=Math.floor((low+high)/2);
        const frame=S.at(this.doc,middle).sourceFrame;
        if(frame<source)low=middle+1;
        else high=middle;
      }
      return low<row.sequenceOut&&S.at(this.doc,low).sourceFrame===source?low:null;
    }
    select(index){const row=this.rows[index];if(row)this.selected=row.id;return !!row;}
    selectValid(){if(!this.doc.clips.some(c=>c.id===this.selected))this.selected=null;}
    snapshot(){return JSON.stringify({document:this.doc,selected:this.selected,activeAssetId:this.activeAssetId});}
    append(metadata,range){
      let selected;
      this.engine.command('追加素材到主线',d=>{
        if(!d.assets.length)d.settings={fps:metadata.fps,width:metadata.width-metadata.width%2,height:metadata.height-metadata.height%2};
        let a=d.assets.find(a=>a.path.toLowerCase()===metadata.path.toLowerCase());
        if(a&&a.fingerprint&&a.fingerprint!==metadata.fingerprint)throw Error('素材已更改，请先重新链接');
        if(!a){a=clone(metadata);a.originalRanges||=[];a.angleSegments||=[];a.identityThresholdRanges||=[];d.assets.push(a);}
        const sourceIn=range?.sourceIn??0, sourceOut=range?.sourceOut??a.totalFrames;
        if(!Number.isInteger(sourceIn)||!Number.isInteger(sourceOut)||sourceIn<0||sourceOut>a.totalFrames||sourceIn>=sourceOut)
          throw Error('片段范围超出视频');
        const c={id:S.id(),assetId:a.id,name:a.name,sourceIn,sourceOut,durationFrames:S.duration(a,sourceIn,sourceOut,d.settings),mode:'inherit',volume:1,muted:false,targetPersonIds:[],config:{}};
        d.clips.push(c);selected=c.id;
      });
      this.selected=selected;
      return this.current();
    }
    undo(){const changed=this.engine.undo();this.selectValid();return changed;}
    redo(){const changed=this.engine.redo();this.selectValid();return changed;}
    split(frame){if(!this.engine.split(frame))throw Error('请将播放头移到片段内部再切分');this.selected=this.at(frame).clip.id;}
    add(){if(this.selected)this.selected=this.engine.duplicate(this.selected);else{this.selected=this.engine.add(this.asset.id);this.doc.clips.find(c=>c.id===this.selected).mode='inherit';}}
    remove(){if(!this.selected)return false;this.engine.remove(this.selected);this.selected=null;return true;}
    move(id,beforeId){return this.engine.move(id,beforeId);}
    moveBy(delta){const clip=this.requireClip(),index=this.doc.clips.indexOf(clip),target=index+delta;if(target<0||target>=this.doc.clips.length)return false;return this.move(this.selected,this.doc.clips[target+(delta>0?1:0)]?.id||null);}
    trim(id,side,source){return this.engine.trim(id,side==='start'?'in':'out',source);}
    boundary(side,frame){const c=this.current(),point=this.at(frame);if(!c||point?.clip.id!==c.id)throw Error('请在选中片段内设置入点或出点');return this.trim(c.id,side,point.sourceFrame+(side==='end'?1:0));}
    setMode(mode){const {id}=this.requireClip();if(!['swap','original','inherit'].includes(mode))throw Error('未知片段处理方式');return this.engine.command('修改片段处理',d=>{d.clips.find(c=>c.id===id).mode=mode;});}
    setPeople(mode){const {id}=this.requireClip();return this.engine.command('修改局部人物设置',d=>{d.clips.find(c=>c.id===id).legacyPersonMode=mode==='auto'?undefined:mode;});}
    setCombo(value){if(value==='original')return this.setMode('original');const {id}=this.requireClip();return this.engine.command('恢复项目人物设置',d=>{const c=d.clips.find(c=>c.id===id);c.mode='inherit';delete c.legacyPersonMode;c.targetPersonIds=[];});}
    setTargets(ids){const {id:clipId}=this.requireClip();return this.engine.command('指定片段目标人物',d=>{if(ids.some(id=>!d.people.some(p=>p.id===id)))throw Error('人物已改变，请重新选择');const c=d.clips.find(c=>c.id===clipId);c.mode='inherit';delete c.legacyPersonMode;c.targetPersonIds=[...new Set(ids)];});}
    keepReviewOriginal(events){return this.engine.command('忽略选中的审阅事项',d=>{
      for(const event of events){const a=d.assets.find(a=>a.id===(event.assetId||this.asset.id));if(!a)throw Error('素材已改变');
        if(!Number.isInteger(event.start)||!Number.isInteger(event.end)||event.start<0||event.end<event.start||event.end>=a.totalFrames)throw Error('事件范围无效');
        // 归组事项按成员区间生效：组内的正常帧不受「保留原画」影响。
        const ranges=(Array.isArray(event.members)&&event.members.length?event.members:[[event.start,event.end]]);
        for(const [start,end] of ranges){
          if(!Number.isInteger(start)||!Number.isInteger(end)||start<0||end<start||end>=a.totalFrames)throw Error('事件范围无效');
          a.identityOriginalRanges=legacy.union([...(a.identityOriginalRanges||[]),{start,end}],a.totalFrames);}
      }
    });}
    decideReviewBoxes(boxes,personId,options={}){
      const addRef=!!(personId&&options&&options.addReference);
      const label=addRef?'确认人脸并加入参考':personId?'确认选中的人脸':'忽略选中的误检框';
      return this.engine.command(label,d=>{
        const person=personId?d.people.find(p=>p.id===personId):null;if(personId&&!person)throw Error('人物已改变，请重新选择');
        let addedRef=0;
        for(const box of boxes){const a=d.assets.find(a=>a.id===(box.assetId||this.asset.id)),rect=(box.rect||[]).map(Number);
          if(!a||!Number.isInteger(box.frame)||box.frame<0||box.frame>=a.totalFrames||rect.length!==4||!rect.every(Number.isFinite)||rect[2]<=rect[0]||rect[3]<=rect[1])throw Error('人脸范围无效');
          const same=r=>r.frame===box.frame&&r.rect?.every((v,i)=>v===rect[i]);
          // The latest explicit choice replaces the opposite decision too.
          a.identityIgnored=(a.identityIgnored||[]).filter(r=>!same(r));a.identityConfirms=(a.identityConfirms||[]).filter(r=>!same(r));
          const provenance=a.fingerprint?{fingerprint:a.fingerprint}:{};
          if(person)a.identityConfirms.push({frame:box.frame,rect,personId:person.id,model:person.model||'',...provenance});
          else a.identityIgnored.push({frame:box.frame,rect,...provenance});
          if(addRef&&Array.isArray(box.embedding)&&box.embedding.length&&box.embedding.every(Number.isFinite)){
            const faceIdx=Number.isInteger(box.faceIdx)?box.faceIdx:0;
            const refKey=a.id+':rev:'+box.frame+':'+faceIdx;
            const duplicate=person.references.some(r=>r.key===refKey||(r.assetId===a.id&&r.frame===box.frame));
            if(!duplicate){
              const rounded=rect.map(Math.round);
              person.references.push({
                key:refKey,assetId:a.id,frame:box.frame,face:faceIdx,rect:rounded,embedding:box.embedding,
                thumb_url:'/api/sequence/face?path='+encodeURIComponent(a.path)+'&frame='+box.frame+'&rect='+rounded.join(',')
              });
              addedRef++;
            }
          }
        }
        if(addRef&&!addedRef&&!boxes.some(box=>person.references.some(r=>r.assetId===(box.assetId||this.asset.id)&&r.frame===box.frame)))
          throw Error('所选人脸缺少有效特征，无法加入参考');
      });
    }
    invert(){if(this.doc.assets.length>1)throw Error('多素材主线请分别修剪片段');return this.engine.command('反选源素材范围',d=>{const ranges=legacy.complement(d.clips.map(c=>({start:c.sourceIn,end:c.sourceOut-1})),this.sourceTotal);d.clips=ranges.map((r,i)=>({id:S.id(),assetId:this.asset.id,name:this.asset.name+' · '+(i+1),sourceIn:r.start,sourceOut:r.end+1,durationFrames:S.duration(this.asset,r.start,r.end+1,d.settings),mode:'inherit',volume:1,muted:false,targetPersonIds:[],config:{}}));});}
    protectRanges(ranges,version,assetId=this.asset.id){return this.engine.command('应用无脸原画区间',d=>{const a=d.assets.find(a=>a.id===assetId);a.originalRanges=legacy.union(ranges,a.totalFrames);a.originalScanVersion=version;});}
    /* 审阅决定按素材源帧记录，随项目自动保存、可撤销。保留原画立即生效（写进原画区间）；
       需要补全的排队等自动补全；稍后确认的留在待处理里。同一个区间再次决定时替换旧记录。 */
    reviewDecisions(assetId=this.asset?.id){return this.doc.assets.find(a=>a.id===assetId)?.reviewDecisions||[];}
    removeReviewDecision(id){return this.engine.command('移除审阅决定',d=>{for(const a of d.assets)a.reviewDecisions=(a.reviewDecisions||[]).filter(r=>r.id!==id);});}
    clearReviewSuggestions(assetId){return this.engine.command('更新审阅候选',d=>{const a=d.assets.find(a=>a.id===assetId);if(a&&a.reviewSuggestions&&a.reviewSuggestions.length){a.reviewSuggestions=[];delete a.reviewMigrated;}});}
    decideReviewItem(item,decision){
      const labels={original:'审阅：忽略',complete:'审阅：需要补全',deferred:'审阅：稍后确认'};
      if(!labels[decision])throw Error('未知的审阅决定');
      return this.engine.command(labels[decision],d=>{
        const a=d.assets.find(a=>a.id===(item.assetId||this.asset.id));if(!a)throw Error('素材已改变');
        if(!Number.isInteger(item.start)||!Number.isInteger(item.end)||item.start<0||item.end<item.start||item.end>=a.totalFrames)throw Error('审阅范围无效');
        if(decision==='original')a.originalRanges=legacy.union([...(a.originalRanges||[]),{start:item.start,end:item.end}],a.totalFrames);
        const row={id:item.id||S.id(),kind:item.kind||'manual',start:item.start,end:item.end,decision,state:decision==='original'?'applied':decision==='complete'?'queued':'deferred',fingerprint:a.fingerprint||'',...(item.label?{label:item.label}:{}),time:Date.now()};
        a.reviewDecisions=[...(a.reviewDecisions||[]).filter(r=>r.id!==row.id),row];
      });
    }
    peopleAt(frame){const point=this.at(frame);if(!point)return undefined;return point.clip.legacyPersonMode;}
    targets(clip){const a=this.assetFor(clip);return clip?.targetPersonIds?.length?clip.targetPersonIds:a.singlePerson&&a.singlePersonId?[a.singlePersonId]:[];}
    observations(frame){const p=this.at(frame);return (p?.asset.analysis?.ranges||[]).find(r=>r.start<=p.sourceFrame&&r.end>=p.sourceFrame);}
    isOriginal(frame){const point=this.at(frame);if(!point)return false;const c=point.clip,targets=this.targets(c);
      if((point.asset.identityOriginalRanges||[]).some(r=>r.start<=point.sourceFrame&&r.end>=point.sourceFrame))return true;
      return c.mode==='original'||c.mode==='inherit'&&((point.asset.originalRanges||[]).some(r=>r.start<=point.sourceFrame&&r.end>=point.sourceFrame)||
        !c.legacyPersonMode&&(targets.length||this.doc.identityScope==='selected')&&!this.doc.people.some(p=>(p.model||p.bindingUnresolved)&&(!targets.length||targets.includes(p.id))));}
    projectRanges(ranges,assetId=this.asset?.id){const out=[];for(const c of this.rows.filter(c=>c.assetId===assetId))for(const r of ranges||[]){const lo=Math.max(c.sourceIn,r.start),hi=Math.min(c.sourceOut,r.end+1);if(lo>=hi)continue;const rate=S.fps(this.doc.settings.fps)/S.fps(this.assetFor(c).fps),phase=S.fps(c.sourcePhase||0);const start=c.start+Math.max(0,Math.ceil((lo-c.sourceIn-phase)*rate)),end=Math.min(c.end,c.start+Math.ceil((hi-c.sourceIn-phase)*rate)-1);if(start<=end)out.push({...r,start,end,clipId:c.id,sourceStart:lo,sourceEnd:hi-1});}return out;}
    exportRanges(){
      if(!this.total)throw Error('没有可导出的片段，请添加素材');
      const out=[];
      for(const c of this.rows){
        const asset=this.assetFor(c);
        const edges=new Set([c.sourceIn,c.sourceOut]);
        const protections=[...(c.mode==='inherit'?asset.originalRanges||[]:[]),...(asset.identityOriginalRanges||[])];
        for(const r of protections){if(r.end>=c.sourceIn&&r.start<c.sourceOut){edges.add(Math.max(c.sourceIn,r.start));edges.add(Math.min(c.sourceOut,r.end+1));}}
        const sorted=[...edges].sort((a,b)=>a-b);
        for(let i=0;i<sorted.length-1;i++){const start=sorted[i],end=sorted[i+1]-1,targets=this.targets(c),original=c.mode==='original'||protections.some(r=>r.start<=start&&r.end>=end)||c.mode==='inherit'&&(
          !c.legacyPersonMode&&(targets.length||this.doc.identityScope==='selected')&&!this.doc.people.some(p=>(p.model||p.bindingUnresolved)&&(!targets.length||targets.includes(p.id))));out.push({start,end,...(original?{mode:'original'}:{}),...(c.legacyPersonMode?{person_mode:c.legacyPersonMode}:{}),...(targets.length?{targetPersonIds:targets}:{}),clipId:c.id,...(this.doc.assets.length>1?{assetId:asset.id}:{})});}
      }
      return out;
    }
    reconcileTotal(total){
      if(!Number.isInteger(total)||total<1)throw Error('无法确认视频帧数');if(total===this.sourceTotal)return;
      if(this.doc.clips.length===1&&!this.past.length&&this.doc.clips[0].sourceIn===0&&this.doc.clips[0].sourceOut===this.sourceTotal){this.doc.clips[0].sourceOut=total;this.doc.clips[0].durationFrames=S.duration(this.asset,0,total,this.doc.settings);}
      if(this.doc.clips.some(c=>c.assetId===this.asset.id&&c.sourceOut>total))throw Error('素材实际帧数小于已有剪辑范围，原剪辑已保留，请检查素材');
      this.asset.totalFrames=total;
    }
    async exportDocument(identity,probe){
      const doc=clone(this.doc);
      for(const asset of doc.assets){const metadata=await probe(asset.path);
        if(metadata.totalFrames!==asset.totalFrames||asset.fingerprint&&metadata.fingerprint!==asset.fingerprint)throw Error('素材已改变，请重新链接后导出：'+asset.name);
        Object.assign(asset,metadata,{id:asset.id,analysis:asset.analysis,assignments:asset.assignments,originalRanges:asset.originalRanges||[]});}
      if(doc.assets.length===1)doc.settings={fps:doc.assets[0].fps,width:doc.assets[0].width,height:doc.assets[0].height};
      const names=new Map(doc.people.map(p=>[p.id,p.name]));
      doc.identityScope=identity.identity_scope||(identity.default_model?'all':doc.identityScope||'selected');doc.defaultModel=identity.default_model||'';
      if(doc.peoplePolicyVersion){
        for(const p of doc.people)for(const ref of p.references){const prepared=identity.face_db?.[ref.key];if(prepared)ref.embedding=Array.isArray(prepared)?prepared:prepared.embedding;}
        return doc;
      }
      doc.people=[];
      for(const [key,ref] of Object.entries(identity.face_db||{})){
        const person=ref.person_id||key,model=identity.face_model_map[key]||'';
        let p=doc.people.find(p=>p.id===person);if(!p){p={id:person,name:names.get(person)||person,model,references:[]};doc.people.push(p);}
        if(p.model!==model)throw Error('同一人物存在冲突模型，请检查人物设置');
        p.references.push({embedding:Array.isArray(ref)?ref:ref.embedding});
      }
      return doc;
    }
  }
  return {Model};
});
