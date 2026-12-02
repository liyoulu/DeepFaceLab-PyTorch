const test=require('node:test'),assert=require('node:assert/strict');
const S=require('../ui/js/sequence-model.js'),{Model}=require('../ui/js/cut-sequence.js');
const Review=require('../ui/js/identity-review.js');
function fixture(){const m=new Model('A.mp4',90,30);m.doc.people=[{id:'A',name:'A',model:'model-A',references:[]},{id:'B',name:'B',model:'',references:[]}];return m;}

test('all explicitly selected source intervals form one undo transaction',()=>{
  const m=fixture(),a=m.asset.id,before=JSON.stringify(m.doc),clips=JSON.stringify(m.doc.clips);
  m.keepReviewOriginal([{assetId:a,start:1,end:3},{assetId:a,start:20,end:22}]);
  assert.equal(m.past.length,1);assert.equal(m.asset.identityOriginalRanges.length,2);
  assert.equal(JSON.stringify(m.doc.clips),clips);m.undo();assert.equal(JSON.stringify(m.doc),before);m.redo();assert.equal(m.asset.identityOriginalRanges.length,2);
});
test('invalid items abort the entire batch without a partial write',()=>{
  const m=fixture(),before=JSON.stringify(m.doc);
  assert.throws(()=>m.keepReviewOriginal([{start:1,end:3},{start:20,end:200}]),/范围/);
  assert.equal(JSON.stringify(m.doc),before);assert.equal(m.past.length,0);
});
test('ignoring only the explicitly selected box does not expand by status or person',()=>{
  const m=fixture(),box={assetId:m.asset.id,frame:5,rect:[0,0,20,20],status:'identity_unmatched'};
  m.decideReviewBoxes([box]);assert.deepEqual(m.asset.identityIgnored,[{frame:5,rect:[0,0,20,20]}]);assert.equal(m.past.length,1);
});
test('latest explicit box choice replaces opposite choice and remains undoable',()=>{
  const m=fixture(),box={frame:5,rect:[0,0,20,20]};m.decideReviewBoxes([box]);m.decideReviewBoxes([box],'A');
  assert.equal(m.asset.identityIgnored.length,0);assert.equal(m.asset.identityConfirms[0].model,'model-A');
  m.decideReviewBoxes([box]);assert.equal(m.asset.identityConfirms.length,0);assert.equal(m.asset.identityIgnored.length,1);
  m.undo();assert.equal(m.asset.identityConfirms[0].personId,'A');
});
test('batch decisions target their own assets, not the currently displayed source',()=>{
  const m=fixture(),a=m.asset.id;m.append({id:'B-source',name:'B.mp4',path:'B.mp4',fps:'24',totalFrames:48});
  m.decideReviewBoxes([{assetId:a,frame:5,rect:[0,0,20,20]},{assetId:'B-source',frame:5,rect:[10,10,30,30]}],'B');
  for(const asset of m.doc.assets){assert.equal(asset.identityConfirms.length,1);assert.equal(asset.identityConfirms[0].model,'');}
  const n=m.past.length;m.undo();assert.equal(m.past.length,n-1);assert(m.doc.assets.every(a=>!a.identityConfirms));
});
test('repeated source events locate the requested clip occurrence',()=>{
  const m=fixture(),first=m.doc.clips[0].id;m.add();const second=m.selected;
  const event={assetId:m.asset.id,clipId:second,start:20,end:25};
  assert.equal(Review.mapEvent(m.doc,event).sequenceStart,110);assert.equal(Review.locate(m.doc,event,23),113);
  assert.equal(Review.mapEvent(m.doc,{...event,clipId:first}).sequenceStart,20);
});
test('mixed frame rates and trim phase map exact sampled source frames',()=>{
  const m=fixture();m.doc.settings.fps='10';const c=m.doc.clips[0];Object.assign(c,{sourceIn:3,sourceOut:30,sourcePhase:'1/2',durationFrames:9});
  const event={assetId:m.asset.id,clipId:c.id,start:7,end:11};
  const mapped=Review.mapEvent(m.doc,event);assert.deepEqual([mapped.sequenceStart,mapped.sequenceEnd],[2,2]);
  assert.equal(S.at(m.doc,Review.locate(m.doc,event,8)).sourceFrame,9);
  assert.equal(Review.mapEvent(m.doc,{...event,start:7,end:8}),null,'frames not sampled by export are not review occurrences');
});
test('trimmed out and wrong-asset events cannot navigate to an unrelated clip',()=>{
  const m=fixture(),c=m.doc.clips[0];Object.assign(c,{sourceIn:10,sourceOut:20,durationFrames:10});
  assert.equal(Review.mapEvent(m.doc,{assetId:m.asset.id,clipId:c.id,start:0,end:9}),null);
  assert.equal(Review.mapEvent(m.doc,{assetId:'other',clipId:c.id,start:12,end:13}),null);
});

function controller(){
  const m=fixture(),a=m.asset,c=m.doc.clips[0];
  const previous={document:global.document,fetch:global.fetch};
  global.document={getElementById:()=>null,addEventListener(){}};
  const calls=[];global.fetch=(url,options)=>new Promise(resolve=>calls.push({body:JSON.parse(options.body),finish:data=>resolve({ok:true,json:async()=>data})}));
  const w={CutEditor:{document:()=>m.doc,renderTrack(){}},App:{state:{config:{},detector:'test',landmarker:'test',videoPath:a.path,angleSegments:[]},renderFaceSection(){}},MergeIdentity:{settings:()=>({threshold:.5})},AutoIdentity:{ready:()=>true,workingCuts:()=>[{}]}};
  Review.install(w);const r=w.IdentityReview;r.render=()=>{};
  function changed(){r.changed();clearTimeout(r.timer);}
  changed();
  return {m,a,c,r,w,calls,changed,event:(state='pending')=>({id:'event:'+c.id,sourceEventId:'event',assetId:a.id,clipId:c.id,start:5,end:6,state,personIds:['A']}),close(){clearTimeout(r.timer);global.document=previous.document;global.fetch=previous.fetch;}};
}
test('out-of-order review responses cannot overwrite an edit or undo',async()=>{
  const f=controller();try{
    const first=f.r.refresh(),key=f.r.key;f.m.decideReviewBoxes([{frame:5,rect:[0,0,20,20]}]);f.changed();assert.notEqual(f.r.key,key);
    const second=f.r.refresh();f.calls[1].finish({events:[f.event('partial')]});await second;
    f.calls[0].finish({events:[f.event('resolved')]});await first;
    assert.equal(f.r.events()[0].state,'partial');assert.equal(f.r.count('A'),1);
  }finally{f.close();}
});
test('counts distinguish source events from repeated timeline occurrences',async()=>{
  const f=controller();try{
    f.m.add();const repeat=f.m.selected;f.changed();const pending=f.r.refresh();
    f.calls[0].finish({events:[f.event(),{...f.event(),id:'event:'+repeat,clipId:repeat}]});await pending;
    assert.equal(f.r.pendingEvents().length,2);assert.equal(f.r.count('A'),1);assert.equal(f.r.count('B'),0);
  }finally{f.close();}
});
test('network failure reports unavailable counts instead of zero problems',async()=>{
  const f=controller();try{const pending=f.r.refresh();f.calls[0].finish({detail:'missing evidence'});await pending;
    // A malformed response must fail safely too: it cannot become an empty list.
    assert.equal(f.r.count(),null);
  }finally{f.close();}
});
test('candidate requests wait until the corresponding full-size frame is committed',async()=>{
  const f=controller();try{
    f.w.App.state.currentFrame=5;f.r.opened=true;f.r.activeId=f.event().id;f.r.data.set(f.a.id,[f.event()]);
    await f.r.frameCommitted();assert.equal(f.calls.length,0,'old preview must not get new boxes');
    const pending=f.r.frameCommitted({sequenceFrame:5,sourceFrame:5,path:f.a.path});
    assert.equal(f.calls[0].body.includeEvents,false);
    f.r.framePending();f.w.App.state.currentFrame=6;
    f.calls[0].finish({events:[],facesByClip:{[f.c.id]:[{frame:5,faceIdx:0,rect:[0,0,10,10]}]}});await pending;
    assert.equal(f.r.frameReady,false);assert.equal(f.r.frameFaces.length,0);
  }finally{f.close();}
});

