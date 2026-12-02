const test=require('node:test');
const assert=require('node:assert/strict');
const {Model}=require('../ui/js/cut-sequence.js');
function three(){const m=new Model('sample.mp4',300,30);m.split(100);m.split(200);m.selected=m.rows[1].id;return m;}
const sources=m=>Array.from({length:m.total},(_,f)=>m.sourceFrame(f));
test('current workspace uses ripple edits and preserves neighbours, source positions and undo',()=>{
  const m=three(),[left,middle,right]=m.doc.clips.map(c=>({...c}));
  m.trim(middle.id,'end',140);
  assert.equal(m.total,240);assert.deepEqual(m.rows.map(r=>[r.start,r.end]),[[0,99],[100,139],[140,239]]);
  assert.deepEqual(m.doc.clips[0],left);assert.deepEqual(m.doc.clips[2],right);assert.equal(m.sourceFrame(140),200);
  assert.equal(m.exportRanges().reduce((n,r)=>n+r.end-r.start+1,0),240);
  m.undo();assert.equal(m.total,300);m.redo();assert.equal(m.total,240);
});
test('repeated, reordered and deleted clips retain their actual sequence order',()=>{
  const m=three(),first=m.rows[0].id;m.move(m.rows[2].id,first);m.selected=m.rows[0].id;m.add();
  assert.deepEqual(m.exportRanges().map(r=>[r.start,r.end]),[[200,299],[200,299],[0,99],[100,199]]);
  assert.equal(m.sourceFrame(100),200);assert.equal(m.sequenceFrame(240),140);
  m.remove();assert.equal(m.total,300);assert.deepEqual(sources(m),[...Array.from({length:100},(_,i)=>i+200),...Array.from({length:200},(_,i)=>i)]);
});
test('no-face processing preserves clips and is independently undoable',()=>{
  const m=three(),before=JSON.stringify(m.doc.clips);
  m.protectRanges([{start:90,end:110}],2);assert.equal(JSON.stringify(m.doc.clips),before);assert.equal(m.total,300);assert(m.isOriginal(100));
  assert.deepEqual(m.exportRanges().map(r=>[r.start,r.end,r.mode]),[[0,89,undefined],[90,99,'original'],[100,110,'original'],[111,199,undefined],[200,299,undefined]]);
  m.undo();assert(!m.isOriginal(100));m.redo();assert(m.isOriginal(100));
  m.setMode('swap');assert(!m.isOriginal(100),'explicit swap wins over automatic original');m.undo();assert(m.isOriginal(100));
});
test('source annotations follow trim, repetition and reorder without changing the edit',()=>{
  const m=three();m.selected=m.rows[1].id;m.add();m.trim(m.selected,'start',120);m.move(m.selected,m.rows[0].id);
  const projected=m.projectRanges([{start:130,end:139,status:'issue'}]);assert.deepEqual(projected.map(r=>[r.start,r.end]),[[10,19],[210,219]]);
  assert.equal(m.total,380);assert.equal(m.sequenceFrame(135),15);
});
test('legacy migration reproduces the old actual export and never mutates its input',()=>{
  const old={total:300,rows:[{start:100,end:199},{start:20,end:49,mode:'original'},{start:40,end:120},{start:250,end:null}]};
  const text=JSON.stringify(old),m=new Model('sample.mp4',300,30,null,old);
  assert.equal(JSON.stringify(old),text);assert.equal(m.doc.migratedFrom.unfinishedMarkers,1);
  assert.deepEqual(m.exportRanges().map(r=>[r.start,r.end,r.mode]),[[20,49,'original'],[50,199,undefined]]);
  const saved=JSON.parse(m.snapshot()),loaded=new Model('sample.mp4',300,30,saved);assert.deepEqual(sources(loaded),sources(m));
  assert.throws(()=>new Model('other.mp4',300,30,saved),/不一致/);
});
test('empty sequence can restore a full source and retains analysis after undo',()=>{
  const m=new Model('sample.mp4',1,30);assert.equal(m.selected,null);m.select(0);m.protectRanges([{start:0,end:0}],4);m.remove();assert.equal(m.total,0);assert.equal(m.selected,null);assert.throws(()=>m.exportRanges());m.add();assert.equal(m.total,1);m.undo();assert.equal(m.total,0);m.redo();assert.equal(m.sourceFrame(0),0);assert.equal(m.asset.originalRanges.length,1);
});
test('export document uses the same clip order with explicit source metadata and identity',async()=>{
  const m=three();m.move(m.rows[2].id,m.rows[0].id);m.selected=m.rows[0].id;m.add();
  const doc=await m.exportDocument({default_model:'model',face_db:{},face_model_map:{}},async path=>({path,totalFrames:300,fps:'30',width:640,height:360,fingerprint:'f'}));
  assert.equal(doc.schemaVersion,3);assert.equal(doc.defaultModel,'model');assert.deepEqual(doc.clips.map(c=>c.sourceIn),[200,200,0,100]);assert.equal(m.asset.fingerprint,undefined,'export must not mutate live draft');
  const selected=await m.exportDocument({identity_scope:'selected',default_model:'single-only',face_db:{a:{person_id:'p',embedding:[1,0]}},face_model_map:{a:'p-model'}},async path=>({path,totalFrames:300,fps:'30',width:640,height:360,fingerprint:'f'}));
  assert.equal(selected.identityScope,'selected','a local single-person default cannot widen the project identity scope');
});

test('multi-source workspace keeps native source frames, project time and annotations distinct',()=>{
  const m=new Model('red.mp4',12,10),a=m.asset;Object.assign(a,{fingerprint:'red',width:160,height:90,originalRanges:[{start:0,end:1}]});
  m.append({id:'blue',name:'blue.mp4',path:'blue.mp4',fps:'24',totalFrames:24,fingerprint:'blue',width:96,height:64});
  assert.equal(m.total,22);assert.equal(m.at(12).asset.id,'blue');assert.equal(m.sourceFrame(13),2);
  assert.equal(m.isOriginal(0),true);assert.equal(m.isOriginal(12),false);
  assert.deepEqual(m.projectRanges([{start:0,end:1}],a.id).map(r=>[r.start,r.end]),[[0,1]]);
  assert.deepEqual(m.projectRanges([{start:0,end:1}],'blue').map(r=>[r.start,r.end]),[[12,12]]);
  m.activeAssetId='blue';assert.equal(m.sequenceFrame(0),12);m.add();m.move(m.selected,m.rows[0].id);
  assert.deepEqual(m.rows.map(r=>r.assetId),['blue',a.id,'blue']);assert.equal(m.total,32);
  const restored=Model.fromDocument(JSON.parse(m.snapshot()).document);assert.deepEqual(sources(restored),sources(m));assert.equal(restored.at(10).asset.path,'red.mp4');
});

test('export probes every source and never blesses a changed fingerprint with an unchanged frame count',async()=>{
  const m=new Model('red.mp4',12,10);Object.assign(m.asset,{fingerprint:'red',width:160,height:90});m.append({id:'blue',name:'blue.mp4',path:'blue.mp4',fps:'24',totalFrames:24,fingerprint:'blue',width:96,height:64});
  const before=m.snapshot(),visited=[];
  await assert.rejects(m.exportDocument({face_db:{},face_model_map:{}},async path=>{visited.push(path);const a=m.doc.assets.find(a=>a.path===path);return {...a,fingerprint:path==='blue.mp4'?'changed':a.fingerprint};}),/素材已改变/);
  assert.deepEqual(visited,['red.mp4','blue.mp4']);assert.equal(m.snapshot(),before);
});

test('repair frame mapping stays in the requested clip when its source occurs twice',()=>{
  const m=new Model('sample.mp4',300,30);
  m.select(0);
  const first=m.selected;
  m.add();
  const duplicate=m.selected;
  assert.equal(m.sequenceFrameInClip(50,first),50);
  assert.equal(m.sequenceFrameInClip(50,duplicate),350);
  m.trim(duplicate,'start',100);
  assert.equal(m.sequenceFrameInClip(50,duplicate),null);
  assert.equal(m.sequenceFrameInClip(50,first),50);
  assert.equal(m.sequenceFrameInClip(110,duplicate),310);
});

test('clip commands require an explicit selection before changing the sequence',()=>{
  const m=new Model('sample.mp4',300,30);
  const before=m.snapshot();
  for(const command of [()=>m.setMode('swap'),()=>m.setPeople('single'),
    ()=>m.setCombo('auto'),()=>m.setTargets([]),()=>m.moveBy(1)]){
    assert.throws(command,/请先在时间轴上点选一个片段/);
  }
  assert.equal(m.snapshot(),before);
  assert.equal(m.past.length,0);
  m.select(0);
  m.setMode('original');
  assert.equal(m.current().mode,'original');
});

test('deleting a clip clears selection even when another clip remains',()=>{
  const m=new Model('sample.mp4',300,30);
  m.split(100);
  assert.ok(m.selected);
  m.remove();
  assert.equal(m.rows.length,1);
  assert.equal(m.selected,null);
  m.undo();
  assert.equal(m.rows.length,2);
  assert.equal(m.selected,null);
});
