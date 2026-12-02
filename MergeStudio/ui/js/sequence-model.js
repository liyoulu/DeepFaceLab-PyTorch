(function(root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.SequenceModel = api;
})(typeof window === 'object' ? window : globalThis, function() {
  'use strict';
  const clone = value => JSON.parse(JSON.stringify(value));
  const id = () => typeof crypto !== 'undefined' && crypto.randomUUID ? crypto.randomUUID().replaceAll('-', '') : 'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx'.replace(/x/g, () => Math.floor(Math.random()*16).toString(16));
  const fps = value => typeof value === 'string' && value.includes('/') ? value.split('/').map(Number).reduce((a,b)=>a/b) : Number(value);
  const duration = (asset, start, end, settings,phase='0') => Math.max(1, Math.round((end-start-fps(phase))*fps(settings.fps)/fps(asset.fps)));
  function rational(value) {const text=String(value);if(text.includes('/'))return text.split('/').map(BigInt);if(text.includes('.')){const digits=text.split('.')[1].length;return [BigInt(text.replace('.','')),10n**BigInt(digits)];}return [BigInt(text),1n];}
  function sourcePosition(clip,offset,asset,settings){const [sn,sd]=rational(asset.fps),[pn,pd]=rational(settings.fps),[fn,fd]=rational(clip.sourcePhase||'0'),den=sd*pn*fd,num=BigInt(offset)*sn*pd*fd+fn*sd*pn;let n=num%den,d=den,a=n,b=d;while(b){const next=a%b;a=b;b=next;}n/=a;d/=a;return {frame:clip.sourceIn+Number(num/den),phase:n.toString()+'/'+d.toString()};}
  const empty = () => ({schemaVersion:3,id:id(),revision:0,name:'未命名项目',settings:{fps:'30',width:1920,height:1080},assets:[],clips:[],people:[],config:{},detector:'TinyMog',landmarker:'insightface-2d106det',resScale:.5,identityThreshold:.5});
  function layout(doc) { let cursor=0; return doc.clips.map(clip=>{const item={...clip,sequenceIn:cursor,sequenceOut:cursor+clip.durationFrames}; cursor=item.sequenceOut; return item;}); }
  function at(doc, frame) {const row=layout(doc).find(c=>frame>=c.sequenceIn&&frame<c.sequenceOut); if(!row)return null; const asset=doc.assets.find(a=>a.id===row.assetId),position=sourcePosition(row,frame-row.sequenceIn,asset,doc.settings); return {clip:row,asset,sourceFrame:Math.min(row.sourceOut-1,position.frame),sourcePhase:position.phase};}
  function annotations(doc, clip) {
    const asset=doc.assets.find(a=>a.id===clip.assetId);
    return (asset.analysis?.ranges||[{start:0,end:asset.totalFrames-1,status:'unanalysed'}]).filter(r=>r.start<clip.sourceOut&&r.end>=clip.sourceIn).map(r=>({...r,start:Math.max(r.start,clip.sourceIn),end:Math.min(r.end,clip.sourceOut-1)}));
  }
  function assignTrackIn(d,assetId,trackId,personId){
      const a=d.assets.find(a=>a.id===assetId),track=a?.analysis?.tracks.find(t=>t.id===trackId);
      if(!track)throw Error('外观已更新，请重新选择');
      a.assignments||={};
      a.singlePersonAutoTrackIds=(a.singlePersonAutoTrackIds||[]).filter(id=>id!==trackId);
      if(personId&&personId!=='ignore'){
        if(!d.people.some(p=>p.id===personId))throw Error('人物不存在');
        const conflict=a.analysis.ranges.some(r=>r.trackIds?.includes(trackId)&&r.trackIds.some(other=>other!==trackId&&a.assignments[other]===personId));
        if(conflict)throw Error('这些外观曾同时出现在同一画面，不能直接当作同一个人。请先检查另一条是否误检；误检可单独忽略。');
      }
      for(const person of d.people)person.references=person.references.filter(r=>r.assetId!==assetId||r.trackId!==trackId);
      if(personId)a.assignments[trackId]=personId;else delete a.assignments[trackId];
      if(personId&&personId!=='ignore'){
        const person=d.people.find(p=>p.id===personId);
        for(const ref of track.references)if(!person.references.some(r=>r.assetId===assetId&&r.trackId===trackId&&r.frame===ref.frame))person.references.push({...ref,assetId,trackId});
      }
  }
  class Model {
    constructor(doc=empty()) {this.doc=clone(doc);this.undoStack=[];this.redoStack=[];}
    command(label, action) {const before=clone(this.doc),next=clone(this.doc); action(next); if(JSON.stringify(before)===JSON.stringify(next))return false;this.doc=next; this.undoStack.push({label,doc:before}); if(this.undoStack.length>100)this.undoStack.shift(); this.redoStack=[]; return true;}
    restore(snapshot) {const current=this.doc;this.doc=snapshot;this.doc.revision=current.revision;for(const a of this.doc.assets){const latest=current.assets.find(item=>item.id===a.id&&item.fingerprint===a.fingerprint);if(latest?.analysis)a.analysis=clone(latest.analysis);}}
    undo() {const item=this.undoStack.pop(); if(!item)return false; this.redoStack.push({label:item.label,doc:clone(this.doc)});this.restore(item.doc);return true;}
    redo() {const item=this.redoStack.pop(); if(!item)return false; this.undoStack.push({label:item.label,doc:clone(this.doc)});this.restore(item.doc);return true;}
    add(assetId,index=this.doc.clips.length) {const asset=this.doc.assets.find(a=>a.id===assetId);if(!asset)throw Error('素材不存在');const clip={id:id(),assetId,name:asset.name,sourceIn:0,sourceOut:asset.totalFrames,durationFrames:duration(asset,0,asset.totalFrames,this.doc.settings),mode:'original',volume:1,muted:false,targetPersonIds:[],config:{}};this.command('添加片段',d=>d.clips.splice(index,0,clip));return clip.id;}
    trim(clipId,edge,sourceFrame) {if(!Number.isFinite(sourceFrame)||!['in','out'].includes(edge))throw Error('修剪范围无效');return this.command('涟漪修剪',d=>{const c=d.clips.find(c=>c.id===clipId),a=d.assets.find(a=>a.id===c.assetId);if(edge==='in'){const next=Math.max(0,Math.min(c.sourceOut-1,Math.round(sourceFrame)));if(next!==c.sourceIn){c.sourceIn=next;c.sourcePhase='0';}}else c.sourceOut=Math.max(c.sourceIn+1,Math.min(a.totalFrames,Math.round(sourceFrame)));const next=duration(a,c.sourceIn,c.sourceOut,d.settings,c.sourcePhase);if(c.sourceIn!==this.doc.clips.find(r=>r.id===clipId).sourceIn||c.sourceOut!==this.doc.clips.find(r=>r.id===clipId).sourceOut)c.durationFrames=next;});}
    split(frame) {const match=at(this.doc,frame);if(!match||frame===match.clip.sequenceIn)return false;const previous=at(this.doc,frame-1);return this.command('拆分片段',d=>{const i=d.clips.findIndex(c=>c.id===match.clip.id),left=d.clips[i],right={...clone(left),id:id(),sourceIn:match.sourceFrame,sourcePhase:match.sourcePhase,durationFrames:match.clip.sequenceOut-frame};left.sourceOut=previous.sourceFrame+1;left.durationFrames=frame-match.clip.sequenceIn;d.clips.splice(i+1,0,right);});}
    remove(clipId) {return this.command('删除片段',d=>{d.clips=d.clips.filter(c=>c.id!==clipId);});}
    duplicate(clipId) {let next;this.command('重复片段',d=>{const i=d.clips.findIndex(c=>c.id===clipId);if(i<0)return;next={...clone(d.clips[i]),id:id()};d.clips.splice(i+1,0,next);});return next?.id;}
    move(clipId,beforeId=null) {if(clipId===beforeId)return false;return this.command('移动片段',d=>{const i=d.clips.findIndex(c=>c.id===clipId);if(i<0)return;const [clip]=d.clips.splice(i,1);const j=beforeId?d.clips.findIndex(c=>c.id===beforeId):d.clips.length;d.clips.splice(j<0?d.clips.length:j,0,clip);});}
    assignTrack(assetId,trackId,personId) {return this.command('确认人物归属',d=>assignTrackIn(d,assetId,trackId,personId));}
    setSinglePerson(assetId,enabled,personId=null) {return this.command(enabled?'启用单人视频':'关闭单人视频',d=>{
      let a=d.assets.find(a=>a.id===assetId);if(!a)throw Error('素材不存在');

      if(!enabled){for(const id of a.singlePersonAutoTrackIds||[])assignTrackIn(d,assetId,id,null);a=d.assets.find(a=>a.id===assetId);a.singlePerson=false;a.singlePersonAutoTrackIds=[];return;}
      const assigned=[...new Set(Object.values(a.assignments||{}).filter(id=>id&&id!=='ignore'))];
      const pid=personId||a.singlePersonId||(assigned.length===1?assigned[0]:d.people.length===1?d.people[0].id:id());
      if(!d.people.some(p=>p.id===pid))d.people.push({id:pid,name:a.name+' · 主角',model:'',references:[]});
      const auto=new Set(a.singlePersonAutoTrackIds||[]);
      const tracks=[...(a.analysis?.tracks||[])].sort((x,y)=>(y.end-y.start)-(x.end-x.start));
      for(const track of tracks){if(a.assignments?.[track.id]||!track.references?.length)continue;try{assignTrackIn(d,assetId,track.id,pid);auto.add(track.id);}catch(error){if(!error.message.includes('同一画面'))throw error;}}
      a=d.assets.find(a=>a.id===assetId);a.singlePerson=true;a.singlePersonId=pid;a.singlePersonAutoTrackIds=[...auto];
    });}
    mergePeople(from,to) {return this.command('合并人物',d=>{const source=d.people.find(p=>p.id===from),target=d.people.find(p=>p.id===to);if(!source||!target||from===to)return;if(source.model&&target.model&&source.model!==target.model)throw Error('两个角色绑定不同模型，请先统一模型');for(const a of d.assets)for(const r of a.analysis?.ranges||[]){const ids=(r.trackIds||[]).map(t=>a.assignments?.[t]);if(ids.includes(from)&&ids.includes(to))throw Error('两个人物在同一画面同时出现，请先检查是否误检或镜像，再决定归属');}target.model ||= source.model;target.references.push(...source.references);d.people=d.people.filter(p=>p.id!==from);for(const a of d.assets){if(a.singlePersonId===from)a.singlePersonId=to;for(const key of Object.keys(a.assignments||{}))if(a.assignments[key]===from)a.assignments[key]=to;}for(const c of d.clips)c.targetPersonIds=[...new Set((c.targetPersonIds||[]).map(p=>p===from?to:p))];});}
  }
  return {Model,assignTrackIn,empty,layout,at,annotations,fps,duration,id,clone};
});
