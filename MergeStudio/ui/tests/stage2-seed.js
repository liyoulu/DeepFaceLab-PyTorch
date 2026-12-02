/* Isolated browser fixture. All project state and API responses are synthetic. */
(function(){
  const memory=new Map([['ms-first-use-guide-v1','dismissed']]);
  Object.defineProperty(window,'localStorage',{value:{getItem:k=>memory.get(k)||null,setItem:(k,v)=>memory.set(k,String(v)),removeItem:k=>memory.delete(k),clear:()=>memory.clear()}});
  window.Heat={playing:false,startPolling(){},_render(){},stopSlow(){}};
  window.AutoIdentity={ready:()=>true,changed(){},cancel(){},issueCount:()=>0,workingCuts:()=>[],render(){}};
  window.API={getExportFeatures:async()=>({people_policy:2,identity_plan:1}),getHeatData:async()=>({}),getFaceDatabase:async()=>({})};
  const respond=data=>new Response(JSON.stringify(data),{headers:{'Content-Type':'application/json'}});
  window.fetch=async function(url,options){
    if(String(url).includes('/sequence/review')){
      const body=JSON.parse(options.body),d=body.document,a=d.assets[0];
      const sources=[{id:'identity',start:140,end:159,reason:'identity_unmatched'},{id:'alignment',start:240,end:269,reason:'alignment_failed'}];
      const events=d.clips.flatMap(c=>sources.filter(e=>c.sourceIn<=e.end&&c.sourceOut>e.start).map(e=>({id:c.id+'-'+e.id,sourceEventId:e.id,assetId:a.id,clipId:c.id,start:Math.max(e.start,c.sourceIn),end:Math.min(e.end,c.sourceOut-1),reason:e.reason,personIds:['A'],previewFrames:[],state:(a.identityOriginalRanges||[]).some(r=>r.start<=e.start&&r.end>=e.end)?'resolved':'pending'})));
      const facesByClip=Object.fromEntries(d.clips.map(c=>[c.id,[{assetId:a.id,frame:body.frame??140,rect:[300,90,620,430],faceIdx:0,status:'identity_unmatched',personId:'',canConfirm:true}]]));
      return respond({events,facesByClip});
    }
    if(String(url).includes('/library/models'))return respond({models:[{id:'synthetic-model',name:'演示模型',format:'dfm'}]});
    if(String(url).includes('app-links'))return respond({});
    if(String(url).includes('/api/ui-status'))return respond({});
    return respond({});
  };
})();
